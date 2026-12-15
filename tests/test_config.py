from pathlib import Path
import pytest

from oci_a1_provisioner.config import (
    ConfigError,
    build_oci_config,
    load_config_from_env,
)


def _base_env() -> dict[str, str]:
    return {
        "OCI_USER_OCID": "ocid1.user.oc1..exampleuser",
        "OCI_FINGERPRINT": "aa:bb:cc:dd",
        "OCI_TENANCY_OCID": "ocid1.tenancy.oc1..exampletenancy",
        "OCI_KEY_CONTENT": "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----\n",
        "OCI_SUBNET_ID": "ocid1.subnet.oc1.ap-mumbai-1..examplesubnet",
        "OCI_SSH_PUBLIC_KEY": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey user@host",
    }


def test_load_config_defaults_match_mumbai_a1_spec():
    cfg = load_config_from_env(_base_env())

    assert cfg.region == "ap-mumbai-1"
    assert cfg.display_name == "oci-arm-mumbai"
    assert cfg.shape == "VM.Standard.A1.Flex"
    assert cfg.ocpus == 1.0
    assert cfg.memory_in_gbs == 6.0
    assert cfg.boot_volume_size_in_gbs == 50
    assert cfg.assign_public_ip is True
    assert cfg.operating_system == "Canonical Ubuntu"
    assert cfg.operating_system_version == "20.04"
    assert cfg.retry_interval_seconds == 45
    assert cfg.max_run_seconds == 420
    assert cfg.max_attempts is None
    assert cfg.compartment_ocid is None


def test_load_config_accepts_source_instance_without_subnet():
    env = _base_env()
    del env["OCI_SUBNET_ID"]
    env["OCI_SOURCE_INSTANCE_ID"] = "ocid1.instance.oc1.ap-mumbai-1..existing"

    cfg = load_config_from_env(env)
    assert cfg.subnet_id is None
    assert cfg.source_instance_id == "ocid1.instance.oc1.ap-mumbai-1..existing"


def test_load_config_rejects_missing_subnet_and_source_instance():
    env = _base_env()
    del env["OCI_SUBNET_ID"]

    with pytest.raises(ConfigError, match="OCI_SUBNET_ID"):
        load_config_from_env(env)


def test_load_config_rejects_instance_ocid_in_subnet_id():
    env = _base_env()
    env["OCI_SUBNET_ID"] = "ocid1.instance.oc1.ap-mumbai-1.example"

    with pytest.raises(ConfigError, match="OCI_SOURCE_INSTANCE_ID"):
        load_config_from_env(env)


def test_load_config_rejects_ssh_fingerprint_instead_of_public_key():
    env = _base_env()
    env["OCI_SSH_PUBLIC_KEY"] = "SHA256:bw1VPwvmJMDiI0CDs8kXJ8laDRCVYTS5fLrUSWgfm3s"

    with pytest.raises(ConfigError, match="public key"):
        load_config_from_env(env)


def test_load_config_rejects_missing_key_material():
    env = _base_env()
    del env["OCI_KEY_CONTENT"]

    with pytest.raises(ConfigError, match="OCI_KEY_CONTENT"):
        load_config_from_env(env)


def test_load_config_normalizes_escaped_newlines_in_key_content():
    env = _base_env()
    env["OCI_KEY_CONTENT"] = "-----BEGIN PRIVATE KEY-----\\nabc\\n-----END PRIVATE KEY-----"

    cfg = load_config_from_env(env)
    assert "\n" in (cfg.key_content or "")
    assert "\\n" not in (cfg.key_content or "")


def test_load_config_rejects_invalid_numeric_bounds():
    env = _base_env()
    env["OCI_BOOT_VOLUME_GB"] = "30"

    with pytest.raises(ConfigError, match="OCI_BOOT_VOLUME_GB"):
        load_config_from_env(env)


def test_build_oci_config_uses_key_content_or_key_file(tmp_path: Path):
    cfg = load_config_from_env(_base_env())
    sdk_cfg = build_oci_config(cfg)

    assert sdk_cfg["user"] == cfg.user_ocid
    assert sdk_cfg["fingerprint"] == cfg.fingerprint
    assert sdk_cfg["tenancy"] == cfg.tenancy_ocid
    assert sdk_cfg["region"] == "ap-mumbai-1"
    assert sdk_cfg["key_content"] == cfg.key_content
    assert "key_file" not in sdk_cfg

    key_path = tmp_path / "oci.pem"
    key_path.write_text("dummy")
    env = _base_env()
    del env["OCI_KEY_CONTENT"]
    env["OCI_KEY_FILE"] = str(key_path)
    cfg_file = load_config_from_env(env)
    sdk_cfg_file = build_oci_config(cfg_file)
    assert sdk_cfg_file["key_file"] == str(key_path)
    assert "key_content" not in sdk_cfg_file


def test_load_config_size_ladder_defaults_to_none():
    cfg = load_config_from_env(_base_env())
    assert cfg.size_ladder is None
    assert cfg.ocpus == 1.0 and cfg.memory_in_gbs == 6.0


def test_load_config_parses_size_ladder_and_prefers_first_entry():
    env = _base_env()
    env["OCI_SIZE_LADDER"] = "2x12, 1x6,1x4"
    env["OCI_OCPUS"] = "4"
    env["OCI_MEMORY_GB"] = "24"

    cfg = load_config_from_env(env)
    assert cfg.size_ladder == ((2.0, 12.0), (1.0, 6.0), (1.0, 4.0))
    # The ladder's first entry wins over OCI_OCPUS / OCI_MEMORY_GB.
    assert cfg.ocpus == 2.0
    assert cfg.memory_in_gbs == 12.0


def test_load_config_rejects_malformed_size_ladder():
    env = _base_env()
    env["OCI_SIZE_LADDER"] = "1x6,banana"

    with pytest.raises(ConfigError, match="OCI_SIZE_LADDER"):
        load_config_from_env(env)
