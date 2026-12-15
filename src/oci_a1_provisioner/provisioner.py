"""Core OCI VM.Standard.A1.Flex provisioning and retry logic."""

from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass
from typing import Any, Callable

from oci.core import models as core_models
from oci.exceptions import ServiceError

from .config import ConfigError, ProvisionerConfig

logger = logging.getLogger(__name__)

_TERMINATED_STATES = {"TERMINATED", "TERMINATING"}


class ProvisionerError(RuntimeError):
    """Raised on non-retryable OCI provisioning or configuration failures."""


@dataclass(frozen=True)
class ProvisionResult:
    """Outcome of a single provisioner invocation."""

    status: str  # "already_exists" | "created" | "capacity_exhausted"
    instance_id: str | None = None
    display_name: str | None = None
    lifecycle_state: str | None = None
    availability_domain: str | None = None
    shape: str | None = None
    private_ip: str | None = None
    public_ip: str | None = None
    attempts: int = 0
    message: str = ""

    @property
    def provisioned(self) -> bool:
        return self.status in {"already_exists", "created"}


def _is_rate_limit_error(err: ServiceError) -> bool:
    return err.status == 429 or (err.code or "").lower() == "toomanyrequests"


def _is_retryable_capacity_error(err: ServiceError) -> bool:
    if err.status in {500, 502, 503, 504}:
        msg = (err.message or "").lower()
        code = (err.code or "").lower()
        if err.status == 503 or "capacity" in msg or code in {"internalerror", "outofcapacity"}:
            return True
    return False


class OciProvisioner:
    """Provisions an OCI Flex instance across availability domains with capacity retries."""

    def __init__(
        self,
        cfg: ProvisionerConfig,
        *,
        identity_client: Any,
        compute_client: Any,
        vnet_client: Any,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
        rand_uniform_fn: Callable[[float, float], float] = random.uniform,
        ip_poll_attempts: int = 3,
        ip_poll_interval: float = 5.0,
    ) -> None:
        self.cfg = cfg
        self.identity = identity_client
        self.compute = compute_client
        self.vnet = vnet_client
        self._sleep = sleep_fn
        self._monotonic = monotonic_fn
        self._uniform = rand_uniform_fn
        self._ip_poll_attempts = ip_poll_attempts
        self._ip_poll_interval = ip_poll_interval

    def resolve_network_context(self) -> tuple[str, str]:
        """Return (compartment_id, subnet_id), resolving from source_instance_id if needed."""
        if self.cfg.subnet_id:
            compartment_id = self.cfg.compartment_ocid or self.cfg.tenancy_ocid
            return compartment_id, self.cfg.subnet_id

        source_id = self.cfg.source_instance_id
        if not source_id:
            raise ConfigError("Either subnet_id or source_instance_id must be configured")

        try:
            inst = self.compute.get_instance(source_id).data
            inst_compartment = inst.compartment_id
            attachments = self.compute.list_vnic_attachments(
                compartment_id=inst_compartment,
                instance_id=source_id,
            ).data
            attached = [
                att for att in attachments if getattr(att, "lifecycle_state", "ATTACHED") == "ATTACHED"
            ] or attachments
            if not attached:
                raise ProvisionerError(f"No VNIC attachments found on source instance {source_id}")
            vnic = self.vnet.get_vnic(attached[0].vnic_id).data
        except ServiceError as err:
            raise ProvisionerError(
                f"Failed to resolve subnet from source instance {source_id}: "
                f"{err.status} {err.code} - {err.message}"
            ) from err

        compartment_id = self.cfg.compartment_ocid or inst_compartment
        return compartment_id, vnic.subnet_id

    def find_existing_instance(self, compartment_id: str) -> Any | None:
        """Return an active instance matching display_name or target shape, else None."""
        page: str | None = None
        while True:
            kwargs: dict[str, Any] = {}
            if page:
                kwargs["page"] = page
            resp = self.compute.list_instances(compartment_id, **kwargs)
            for inst in resp.data:
                state = (getattr(inst, "lifecycle_state", "") or "").upper()
                if state in _TERMINATED_STATES:
                    continue
                if inst.display_name == self.cfg.display_name or inst.shape == self.cfg.shape:
                    return inst
            next_page = (getattr(resp, "headers", None) or {}).get("opc-next-page")
            if not next_page:
                return None
            page = next_page

    def resolve_image_id(self, compartment_id: str) -> str:
        """Return explicit image_id or look up the newest matching platform image."""
        if self.cfg.image_id:
            return self.cfg.image_id

        images = self.compute.list_images(
            compartment_id,
            operating_system=self.cfg.operating_system,
            operating_system_version=self.cfg.operating_system_version,
            shape=self.cfg.shape,
            sort_by="TIMECREATED",
            sort_order="DESC",
        ).data
        if images:
            return images[0].id

        available = self.compute.list_images(
            compartment_id,
            operating_system=self.cfg.operating_system,
            shape=self.cfg.shape,
            sort_by="TIMECREATED",
            sort_order="DESC",
        ).data
        versions = sorted(
            {
                getattr(img, "operating_system_version", "")
                for img in available
                if getattr(img, "operating_system_version", "")
            }
        )
        hint = (
            f" Available versions for {self.cfg.operating_system} on {self.cfg.shape}: {', '.join(versions)}."
            if versions
            else ""
        )
        raise ConfigError(
            f"No OCI image found for '{self.cfg.operating_system}' '{self.cfg.operating_system_version}' "
            f"compatible with {self.cfg.shape} in {self.cfg.region}.{hint} "
            "Set OCI_OS_VERSION or OCI_IMAGE_ID."
        )

    def list_availability_domains(self) -> list[str]:
        """Return all availability domain names in the configured tenancy/region."""
        ads = self.identity.list_availability_domains(self.cfg.tenancy_ocid).data
        names = [ad.name for ad in ads if getattr(ad, "name", None)]
        if not names:
            raise ProvisionerError(f"No availability domains found in region {self.cfg.region}")
        return names

    def fetch_instance_ips(self, compartment_id: str, instance_id: str) -> tuple[str | None, str | None]:
        """Best-effort lookup of (private_ip, public_ip) for an instance."""
        for attempt in range(self._ip_poll_attempts):
            try:
                attachments = self.compute.list_vnic_attachments(
                    compartment_id=compartment_id,
                    instance_id=instance_id,
                ).data
                attached = [
                    att
                    for att in attachments
                    if getattr(att, "lifecycle_state", "ATTACHED") == "ATTACHED"
                ]
                if attached:
                    vnic = self.vnet.get_vnic(attached[0].vnic_id).data
                    private_ip = getattr(vnic, "private_ip", None)
                    public_ip = getattr(vnic, "public_ip", None)
                    if public_ip or not self.cfg.assign_public_ip or attempt == self._ip_poll_attempts - 1:
                        return private_ip, public_ip
            except ServiceError as err:
                logger.warning("Failed to fetch VNIC IPs for %s: %s", instance_id, err.message)
                return None, None

            if attempt < self._ip_poll_attempts - 1:
                self._sleep(self._ip_poll_interval)
        return None, None

    def _size_ladder(self) -> tuple[tuple[float, float], ...]:
        """Return the ordered (ocpus, memory_gb) sizes to try, falling back to a single size."""
        if self.cfg.size_ladder:
            return tuple(self.cfg.size_ladder)
        return ((self.cfg.ocpus, self.cfg.memory_in_gbs),)

    def _build_launch_details(
        self,
        *,
        compartment_id: str,
        subnet_id: str,
        availability_domain: str,
        image_id: str,
        ocpus: float | None = None,
        memory_in_gbs: float | None = None,
    ) -> core_models.LaunchInstanceDetails:
        return core_models.LaunchInstanceDetails(
            compartment_id=compartment_id,
            availability_domain=availability_domain,
            display_name=self.cfg.display_name,
            shape=self.cfg.shape,
            shape_config=core_models.LaunchInstanceShapeConfigDetails(
                ocpus=self.cfg.ocpus if ocpus is None else ocpus,
                memory_in_gbs=self.cfg.memory_in_gbs if memory_in_gbs is None else memory_in_gbs,
            ),
            create_vnic_details=core_models.CreateVnicDetails(
                subnet_id=subnet_id,
                assign_public_ip=self.cfg.assign_public_ip,
            ),
            source_details=core_models.InstanceSourceViaImageDetails(
                image_id=image_id,
                boot_volume_size_in_gbs=self.cfg.boot_volume_size_in_gbs,
            ),
            metadata={"ssh_authorized_keys": self.cfg.ssh_public_key},
        )

    def run(self) -> ProvisionResult:
        """Check idempotency, then try launching the instance within the time/attempt budget."""
        compartment_id, subnet_id = self.resolve_network_context()

        existing = self.find_existing_instance(compartment_id)
        if existing is not None:
            private_ip, public_ip = self.fetch_instance_ips(compartment_id, existing.id)
            logger.info(
                "Target instance already exists (%s, state=%s).",
                existing.id,
                existing.lifecycle_state,
            )
            return ProvisionResult(
                status="already_exists",
                instance_id=existing.id,
                display_name=existing.display_name,
                lifecycle_state=existing.lifecycle_state,
                availability_domain=getattr(existing, "availability_domain", None),
                shape=existing.shape,
                private_ip=private_ip,
                public_ip=public_ip,
                attempts=0,
                message="Existing matching instance found; skipping launch.",
            )

        availability_domains = self.list_availability_domains()
        image_id = self.resolve_image_id(compartment_id)

        sizes = self._size_ladder()
        # Rotate across every (availability domain, size) pair so small requests are not
        # starved by a size that never has capacity.
        targets = [(ad, ocpus, memory) for ocpus, memory in sizes for ad in availability_domains]
        if len(sizes) > 1:
            logger.info(
                "Size ladder: %s",
                ", ".join(f"{ocpus:g} OCPU/{memory:g} GB" for ocpus, memory in sizes),
            )

        start = self._monotonic()
        attempts = 0
        rate_limit_streak = 0

        while True:
            if self.cfg.max_attempts is not None and attempts >= self.cfg.max_attempts:
                break
            elapsed = self._monotonic() - start
            if attempts > 0 and elapsed >= self.cfg.max_run_seconds:
                break

            ad, target_ocpus, target_memory = targets[attempts % len(targets)]
            attempts += 1
            details = self._build_launch_details(
                compartment_id=compartment_id,
                subnet_id=subnet_id,
                availability_domain=ad,
                image_id=image_id,
                ocpus=target_ocpus,
                memory_in_gbs=target_memory,
            )
            logger.info(
                "Attempt %d: launching %s (%g OCPU, %g GB) in %s...",
                attempts,
                self.cfg.shape,
                target_ocpus,
                target_memory,
                ad,
            )

            try:
                created = self.compute.launch_instance(details).data
            except ServiceError as err:
                if _is_rate_limit_error(err):
                    rate_limit_streak += 1
                    delay = min(180.0, max(float(self.cfg.retry_interval_seconds), 60.0) * (2 ** (rate_limit_streak - 1)))
                    logger.warning("Rate limited (429): %s. Backing off %.1fs.", err.message, delay)
                elif _is_retryable_capacity_error(err):
                    rate_limit_streak = 0
                    delay = float(self.cfg.retry_interval_seconds) * self._uniform(0.85, 1.15)
                    logger.info("Out of capacity / transient (%s): %s. Sleeping %.1fs.", err.status, err.message, delay)
                else:
                    raise ProvisionerError(
                        f"OCI launch failed with non-retryable error ({err.status} {err.code}): {err.message}"
                    ) from err

                if self.cfg.max_attempts is not None and attempts >= self.cfg.max_attempts:
                    break
                remaining = self.cfg.max_run_seconds - (self._monotonic() - start)
                if remaining <= 0:
                    break
                self._sleep(min(delay, remaining))
                continue

            private_ip, public_ip = self.fetch_instance_ips(compartment_id, created.id)
            logger.info("Successfully launched instance %s in %s.", created.id, ad)
            return ProvisionResult(
                status="created",
                instance_id=created.id,
                display_name=created.display_name,
                lifecycle_state=created.lifecycle_state,
                availability_domain=getattr(created, "availability_domain", ad),
                shape=created.shape,
                private_ip=private_ip,
                public_ip=public_ip,
                attempts=attempts,
                message=f"Provisioned {self.cfg.shape} in {ad} after {attempts} attempt(s).",
            )

        size_desc = ", ".join(f"{ocpus:g} OCPU/{memory:g} GB" for ocpus, memory in sizes)
        return ProvisionResult(
            status="capacity_exhausted",
            attempts=attempts,
            message=(
                f"No {self.cfg.shape} capacity in {self.cfg.region} for [{size_desc}] "
                f"after {attempts} attempt(s)."
            ),
        )
