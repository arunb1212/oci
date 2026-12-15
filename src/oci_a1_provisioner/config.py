"""Environment configuration loading and validation for the OCI provisioner."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Mapping


class ConfigError(ValueError):
    """Raised when required configuration is missing or invalid."""


@dataclass(frozen=True)
class ProvisionerConfig:
    """Validated configuration for provisioning an OCI compute instance."""

    user_ocid: str
    fingerprint: str
    tenancy_ocid: str
    region: str
    key_content: str | None
    key_file: str | None
    pass_phrase: str | None
    compartment_ocid: str | None
    subnet_id: str | None
    source_instance_id: str | None
    ssh_public_key: str
    display_name: str = "oci-arm-mumbai"
    shape: str = "VM.Standard.A1.Flex"
    ocpus: float = 1.0
    memory_in_gbs: float = 6.0
    boot_volume_size_in_gbs: int = 50
    assign_public_ip: bool = True
    operating_system: str = "Canonical Ubuntu"
    operating_system_version: str = "20.04"
    image_id: str | None = None
    retry_interval_seconds: int = 45
    max_run_seconds: int = 420
    max_attempts: int | None = None
    size_ladder: tuple[tuple[float, float], ...] | None = None


def _get_str(env: Mapping[str, str], key: str, default: str | None = None) -> str | None:
    raw = env.get(key)
    if raw is None:
        return default
    stripped = raw.strip()
    return stripped if stripped else default


def _require_str(env: Mapping[str, str], key: str) -> str:
    val = _get_str(env, key)
    if not val:
        raise ConfigError(f"Missing required environment variable: {key}")
    return val


def _parse_bool(env: Mapping[str, str], key: str, default: bool) -> bool:
    raw = _get_str(env, key)
    if raw is None:
        return default
    lowered = raw.lower()
    if lowered in {"1", "true", "yes", "y"}:
        return True
    if lowered in {"0", "false", "no", "n"}:
        return False
    raise ConfigError(f"Invalid boolean for {key}: expected true/false")


def _parse_number(
    env: Mapping[str, str],
    key: str,
    default: float | int | None,
    *,
    as_int: bool,
    minimum: float,
) -> Any:
    raw = _get_str(env, key)
    if raw is None:
        return default
    try:
        value: float | int = int(raw) if as_int else float(raw)
    except ValueError as exc:
        kind = "integer" if as_int else "number"
        raise ConfigError(f"Invalid {kind} for {key}") from exc
    if value < minimum:
        raise ConfigError(f"{key} must be >= {minimum}")
    return value


_SIZE_SPEC_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*[xX:/]\s*(\d+(?:\.\d+)?)$")


def _parse_size_ladder(env: Mapping[str, str]) -> tuple[tuple[float, float], ...] | None:
    """Parse `OCI_SIZE_LADDER` (e.g. '1x6,1x4') into an ordered (ocpus, memory_gb) ladder."""
    raw = _get_str(env, "OCI_SIZE_LADDER")
    if raw is None:
        return None

    specs: list[tuple[float, float]] = []
    for chunk in raw.split(","):
        entry = chunk.strip()
        if not entry:
            continue
        match = _SIZE_SPEC_RE.match(entry)
        if match is None:
            raise ConfigError(
                f"Invalid OCI_SIZE_LADDER entry '{entry}': expected '<ocpus>x<memory_gb>' (e.g. '1x6,1x4')"
            )
        ocpus = float(match.group(1))
        memory_in_gbs = float(match.group(2))
        if ocpus < 0.1:
            raise ConfigError(f"OCI_SIZE_LADDER entry '{entry}': OCPUs must be >= 0.1")
        if memory_in_gbs < 1:
            raise ConfigError(f"OCI_SIZE_LADDER entry '{entry}': memory must be >= 1 GB")
        if (ocpus, memory_in_gbs) not in specs:
            specs.append((ocpus, memory_in_gbs))

    if not specs:
        raise ConfigError("OCI_SIZE_LADDER must contain at least one '<ocpus>x<memory_gb>' entry")
    return tuple(specs)


def _normalize_key_content(raw: str) -> str:
    normalized = raw.strip()
    if "\\n" in normalized and "\n" not in normalized:
        normalized = normalized.replace("\\n", "\n")
    return normalized + "\n"


def load_config_from_env(environ: Mapping[str, str] | None = None) -> ProvisionerConfig:
    """Load and validate provisioner settings from environment variables."""
    env = os.environ if environ is None else environ

    user_ocid = _require_str(env, "OCI_USER_OCID")
    fingerprint = _require_str(env, "OCI_FINGERPRINT")
    tenancy_ocid = _require_str(env, "OCI_TENANCY_OCID")
    region = _get_str(env, "OCI_REGION", "ap-mumbai-1") or "ap-mumbai-1"

    raw_key_content = _get_str(env, "OCI_KEY_CONTENT")
    key_content = _normalize_key_content(raw_key_content) if raw_key_content else None
    key_file = _get_str(env, "OCI_KEY_FILE")
    if not key_content and not key_file:
        raise ConfigError("Provide either OCI_KEY_CONTENT or OCI_KEY_FILE")

    subnet_id = _get_str(env, "OCI_SUBNET_ID")
    if subnet_id and subnet_id.startswith("ocid1.instance."):
        raise ConfigError(
            "OCI_SUBNET_ID starts with 'ocid1.instance.' (an instance OCID). "
            "Move it to OCI_SOURCE_INSTANCE_ID or set OCI_SUBNET_ID to your 'ocid1.subnet...' OCID."
        )
    source_instance_id = _get_str(env, "OCI_SOURCE_INSTANCE_ID")
    if not subnet_id and not source_instance_id:
        raise ConfigError("Provide either OCI_SUBNET_ID or OCI_SOURCE_INSTANCE_ID")

    ssh_public_key = _require_str(env, "OCI_SSH_PUBLIC_KEY")
    if ssh_public_key.startswith("SHA256:") or ssh_public_key.startswith("MD5:"):
        raise ConfigError(
            "OCI_SSH_PUBLIC_KEY must be the full SSH public key (e.g. 'ssh-ed25519 AAAA...'), not a fingerprint"
        )

    max_attempts = _parse_number(env, "MAX_ATTEMPTS", None, as_int=True, minimum=1)
    ocpus = _parse_number(env, "OCI_OCPUS", 1.0, as_int=False, minimum=0.1)
    memory_in_gbs = _parse_number(env, "OCI_MEMORY_GB", 6.0, as_int=False, minimum=1.0)

    size_ladder = _parse_size_ladder(env)
    if size_ladder is not None:
        # The ladder takes precedence; the first entry is the preferred size.
        ocpus, memory_in_gbs = size_ladder[0]

    return ProvisionerConfig(
        user_ocid=user_ocid,
        fingerprint=fingerprint,
        tenancy_ocid=tenancy_ocid,
        region=region,
        key_content=key_content,
        key_file=key_file,
        pass_phrase=_get_str(env, "OCI_KEY_PASSPHRASE"),
        compartment_ocid=_get_str(env, "OCI_COMPARTMENT_OCID"),
        subnet_id=subnet_id,
        source_instance_id=source_instance_id,
        ssh_public_key=ssh_public_key,
        display_name=_get_str(env, "OCI_DISPLAY_NAME", "oci-arm-mumbai") or "oci-arm-mumbai",
        shape=_get_str(env, "OCI_SHAPE", "VM.Standard.A1.Flex") or "VM.Standard.A1.Flex",
        ocpus=ocpus,
        memory_in_gbs=memory_in_gbs,
        boot_volume_size_in_gbs=_parse_number(env, "OCI_BOOT_VOLUME_GB", 50, as_int=True, minimum=50),
        assign_public_ip=_parse_bool(env, "OCI_ASSIGN_PUBLIC_IP", True),
        operating_system=_get_str(env, "OCI_OS", "Canonical Ubuntu") or "Canonical Ubuntu",
        operating_system_version=_get_str(env, "OCI_OS_VERSION", "20.04") or "20.04",
        image_id=_get_str(env, "OCI_IMAGE_ID"),
        retry_interval_seconds=_parse_number(env, "RETRY_INTERVAL_SECONDS", 45, as_int=True, minimum=5),
        max_run_seconds=_parse_number(env, "MAX_RUN_SECONDS", 420, as_int=True, minimum=0),
        max_attempts=max_attempts,
        size_ladder=size_ladder,
    )


def build_oci_config(cfg: ProvisionerConfig) -> dict[str, str]:
    """Build an OCI Python SDK config dictionary without writing secrets to disk."""
    sdk_cfg: dict[str, str] = {
        "user": cfg.user_ocid,
        "fingerprint": cfg.fingerprint,
        "tenancy": cfg.tenancy_ocid,
        "region": cfg.region,
    }
    if cfg.key_content:
        sdk_cfg["key_content"] = cfg.key_content
    elif cfg.key_file:
        sdk_cfg["key_file"] = cfg.key_file
    if cfg.pass_phrase:
        sdk_cfg["pass_phrase"] = cfg.pass_phrase
    return sdk_cfg
