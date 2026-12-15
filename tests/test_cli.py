from pathlib import Path
import pytest

from oci_a1_provisioner.cli import main
from oci_a1_provisioner.provisioner import ProvisionerError, ProvisionResult


def _base_env(github_output: Path, github_summary: Path) -> dict[str, str]:
    return {
        "OCI_USER_OCID": "ocid1.user.oc1..user",
        "OCI_FINGERPRINT": "aa:bb:cc:dd",
        "OCI_TENANCY_OCID": "ocid1.tenancy.oc1..tenancy",
        "OCI_KEY_CONTENT": "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----\n",
        "OCI_SUBNET_ID": "ocid1.subnet.oc1.ap-mumbai-1..subnet",
        "OCI_SSH_PUBLIC_KEY": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey user@host",
        "GITHUB_OUTPUT": str(github_output),
        "GITHUB_STEP_SUMMARY": str(github_summary),
    }


def test_cli_writes_github_outputs_and_summary_on_created(tmp_path: Path):
    gh_out = tmp_path / "github_output.txt"
    gh_sum = tmp_path / "github_summary.md"

    class FakeProvisioner:
        def run(self):
            return ProvisionResult(
                status="created",
                instance_id="ocid1.instance..new",
                display_name="oci-arm-mumbai",
                lifecycle_state="PROVISIONING",
                availability_domain="kWVD:AP-MUMBAI-1-AD-1",
                shape="VM.Standard.A1.Flex",
                private_ip="10.0.0.10",
                public_ip="140.238.1.2",
                attempts=3,
                message="Provisioned!",
            )

    exit_code = main(
        environ=_base_env(gh_out, gh_sum),
        provisioner_factory=lambda cfg: FakeProvisioner(),
    )

    assert exit_code == 0
    out_text = gh_out.read_text()
    assert "provisioned=true\n" in out_text
    assert "status=created\n" in out_text
    assert "instance_id=ocid1.instance..new\n" in out_text
    assert "public_ip=140.238.1.2\n" in out_text
    assert "140.238.1.2" in gh_sum.read_text()


def test_cli_returns_zero_on_capacity_exhausted(tmp_path: Path):
    gh_out = tmp_path / "github_output.txt"
    gh_sum = tmp_path / "github_summary.md"

    class FakeProvisioner:
        def run(self):
            return ProvisionResult(
                status="capacity_exhausted",
                attempts=9,
                message="No capacity",
            )

    exit_code = main(
        environ=_base_env(gh_out, gh_sum),
        provisioner_factory=lambda cfg: FakeProvisioner(),
    )

    assert exit_code == 0
    out_text = gh_out.read_text()
    assert "provisioned=false\n" in out_text
    assert "status=capacity_exhausted\n" in out_text


def test_cli_returns_nonzero_on_config_or_provisioner_error(tmp_path: Path):
    gh_out = tmp_path / "github_output.txt"
    gh_sum = tmp_path / "github_summary.md"

    # Missing config -> exit 1
    assert main(environ={"GITHUB_OUTPUT": str(gh_out)}) == 1

    class FailingProvisioner:
        def run(self):
            raise ProvisionerError("401 NotAuthenticated")

    exit_code = main(
        environ=_base_env(gh_out, gh_sum),
        provisioner_factory=lambda cfg: FailingProvisioner(),
    )
    assert exit_code == 1


def test_cli_emits_warning_annotation_when_capacity_exhausted(tmp_path: Path, capsys):
    gh_out = tmp_path / "github_output.txt"
    gh_sum = tmp_path / "github_summary.md"

    class FakeProvisioner:
        def run(self):
            return ProvisionResult(status="capacity_exhausted", attempts=73, message="No capacity")

    assert main(
        environ=_base_env(gh_out, gh_sum),
        provisioner_factory=lambda cfg: FakeProvisioner(),
    ) == 0

    stdout = capsys.readouterr().out
    assert "::warning title=OCI A1.Flex not provisioned (capacity_exhausted)::No capacity" in stdout
    assert "No instance was created in this run" in gh_sum.read_text()


def test_cli_emits_error_annotation_on_provisioner_error(tmp_path: Path, capsys):
    gh_out = tmp_path / "github_output.txt"
    gh_sum = tmp_path / "github_summary.md"

    class FailingProvisioner:
        def run(self):
            raise ProvisionerError("401 NotAuthenticated")

    assert main(
        environ=_base_env(gh_out, gh_sum),
        provisioner_factory=lambda cfg: FailingProvisioner(),
    ) == 1

    assert "::error title=OCI A1.Flex provisioner failed::401 NotAuthenticated" in capsys.readouterr().out
