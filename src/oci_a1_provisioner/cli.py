"""CLI entrypoint for running the OCI A1.Flex provisioner locally or in GitHub Actions."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Callable, Mapping

import oci

from .config import ConfigError, ProvisionerConfig, build_oci_config, load_config_from_env
from .provisioner import OciProvisioner, ProvisionerError, ProvisionResult

logger = logging.getLogger(__name__)


def _default_provisioner_factory(cfg: ProvisionerConfig) -> OciProvisioner:
    sdk_cfg = build_oci_config(cfg)
    return OciProvisioner(
        cfg,
        identity_client=oci.identity.IdentityClient(sdk_cfg),
        compute_client=oci.core.ComputeClient(sdk_cfg),
        vnet_client=oci.core.VirtualNetworkClient(sdk_cfg),
    )


def _write_github_output(path_str: str | None, result: ProvisionResult) -> None:
    if not path_str:
        return
    fields = {
        "provisioned": "true" if result.provisioned else "false",
        "status": result.status,
        "instance_id": result.instance_id or "",
        "display_name": result.display_name or "",
        "lifecycle_state": result.lifecycle_state or "",
        "availability_domain": result.availability_domain or "",
        "shape": result.shape or "",
        "private_ip": result.private_ip or "",
        "public_ip": result.public_ip or "",
        "attempts": str(result.attempts),
    }
    lines = [f"{k}={str(v).replace(chr(10), ' ').strip()}\n" for k, v in fields.items()]
    with Path(path_str).open("a", encoding="utf-8") as fh:
        fh.writelines(lines)


def _annotation(level: str, title: str, message: str) -> None:
    """Emit a GitHub Actions annotation so "nothing happened" is never silently green."""
    escaped = (
        message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A").strip()
    )
    print(f"::{level} title={title}::{escaped}")


def _write_github_summary(path_str: str | None, result: ProvisionResult) -> None:
    if not path_str:
        return
    rows = [
        f"### OCI A1.Flex Provisioner — `{result.status}`",
        "",
        result.message,
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Status | `{result.status}` |",
        f"| Attempts | `{result.attempts}` |",
        f"| Instance OCID | `{result.instance_id or '-'}` |",
        f"| Display Name | `{result.display_name or '-'}` |",
        f"| Shape | `{result.shape or '-'}` |",
        f"| Availability Domain | `{result.availability_domain or '-'}` |",
        f"| Lifecycle State | `{result.lifecycle_state or '-'}` |",
        f"| Public IP | `{result.public_ip or '-'}` |",
        f"| Private IP | `{result.private_ip or '-'}` |",
        "",
    ]
    if result.provisioned:
        rows.append("The workflow will now open an issue with the details and disable itself.")
    else:
        rows.append(
            "**No instance was created in this run** (capacity unavailable). "
            "The next scheduled run retries automatically."
        )
    with Path(path_str).open("a", encoding="utf-8") as fh:
        fh.write("\n".join(rows))


def main(
    argv: list[str] | None = None,
    environ: Mapping[str, str] | None = None,
    provisioner_factory: Callable[[ProvisionerConfig], OciProvisioner] | None = None,
) -> int:
    """Run the provisioner from environment variables and emit GitHub Actions outputs."""
    del argv
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        stream=sys.stdout,
    )
    env = os.environ if environ is None else environ
    factory = provisioner_factory or _default_provisioner_factory

    try:
        cfg = load_config_from_env(env)
        provisioner = factory(cfg)
        result = provisioner.run()
    except (ConfigError, ProvisionerError, oci.exceptions.InvalidConfig) as err:
        logger.error("%s", err)
        _annotation("error", "OCI A1.Flex provisioner failed", str(err))
        return 1

    logger.info("%s", result.message)
    if result.public_ip:
        logger.info("Public IP: %s (SSH: ssh ubuntu@%s)", result.public_ip, result.public_ip)

    if result.provisioned:
        _annotation("notice", "OCI A1.Flex provisioned", result.message)
    else:
        _annotation("warning", f"OCI A1.Flex not provisioned ({result.status})", result.message)

    _write_github_output(env.get("GITHUB_OUTPUT"), result)
    _write_github_summary(env.get("GITHUB_STEP_SUMMARY"), result)
    return 0
