from types import SimpleNamespace
import pytest
from oci.exceptions import ServiceError

from oci_a1_provisioner.config import ConfigError, ProvisionerConfig
from oci_a1_provisioner.provisioner import OciProvisioner, ProvisionerError


def _make_cfg(**overrides) -> ProvisionerConfig:
    defaults = dict(
        user_ocid="ocid1.user.oc1..user",
        fingerprint="aa:bb:cc:dd",
        tenancy_ocid="ocid1.tenancy.oc1..tenancy",
        region="ap-mumbai-1",
        key_content="-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----\n",
        key_file=None,
        pass_phrase=None,
        compartment_ocid=None,
        subnet_id="ocid1.subnet.oc1.ap-mumbai-1..subnet",
        source_instance_id=None,
        ssh_public_key="ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey user@host",
        display_name="oci-arm-mumbai",
        shape="VM.Standard.A1.Flex",
        ocpus=1.0,
        memory_in_gbs=6.0,
        boot_volume_size_in_gbs=50,
        assign_public_ip=True,
        operating_system="Canonical Ubuntu",
        operating_system_version="20.04",
        image_id=None,
        retry_interval_seconds=45,
        max_run_seconds=420,
        max_attempts=5,
    )
    defaults.update(overrides)
    return ProvisionerConfig(**defaults)


def _resp(data, next_page=None):
    headers = {"opc-next-page": next_page} if next_page else {}
    return SimpleNamespace(data=data, headers=headers)


class FakeIdentityClient:
    def __init__(self, ads=None):
        self.ads = ads or ["kWVD:AP-MUMBAI-1-AD-1"]

    def list_availability_domains(self, compartment_id):
        return _resp([SimpleNamespace(name=ad) for ad in self.ads])


class FakeVnetClient:
    def __init__(self, vnics=None):
        self.vnics = vnics or {}

    def get_vnic(self, vnic_id):
        return _resp(self.vnics[vnic_id])


class FakeComputeClient:
    def __init__(
        self,
        *,
        instances=None,
        images=None,
        fallback_images=None,
        vnic_attachments=None,
        source_instance=None,
        launch_outcomes=None,
    ):
        self.instances = instances or []
        self.images = images if images is not None else [SimpleNamespace(id="ocid1.image..ubuntu20")]
        self.fallback_images = fallback_images or []
        self.vnic_attachments = vnic_attachments or {}
        self.source_instance = source_instance
        self.launch_outcomes = list(launch_outcomes or [])
        self.launch_calls = []
        self.list_images_calls = []

    def get_instance(self, instance_id):
        if self.source_instance and self.source_instance.id == instance_id:
            return _resp(self.source_instance)
        for inst in self.instances:
            if inst.id == instance_id:
                return _resp(inst)
        raise AssertionError(f"Unexpected get_instance({instance_id})")

    def list_instances(self, compartment_id, page=None):
        return _resp(self.instances)

    def list_vnic_attachments(self, compartment_id, instance_id=None):
        return _resp(self.vnic_attachments.get(instance_id, []))

    def list_images(
        self,
        compartment_id,
        operating_system=None,
        operating_system_version=None,
        shape=None,
        sort_by=None,
        sort_order=None,
    ):
        self.list_images_calls.append((operating_system, operating_system_version, shape))
        if operating_system_version is not None:
            return _resp(self.images)
        return _resp(self.fallback_images)

    def launch_instance(self, launch_details):
        self.launch_calls.append(launch_details)
        if not self.launch_outcomes:
            raise AssertionError("No more launch_outcomes configured")
        outcome = self.launch_outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return _resp(outcome)


def _service_error(status: int, code: str, message: str) -> ServiceError:
    return ServiceError(status=status, code=code, headers={}, message=message)


def test_skips_launch_when_a1_instance_already_exists_but_ignores_e2_micro():
    e2_micro = SimpleNamespace(
        id="ocid1.instance..e2micro",
        display_name="my-micro-box",
        shape="VM.Standard.E2.1.Micro",
        lifecycle_state="RUNNING",
        availability_domain="kWVD:AP-MUMBAI-1-AD-1",
    )
    a1_existing = SimpleNamespace(
        id="ocid1.instance..a1",
        display_name="oci-arm-mumbai",
        shape="VM.Standard.A1.Flex",
        lifecycle_state="RUNNING",
        availability_domain="kWVD:AP-MUMBAI-1-AD-1",
    )
    compute = FakeComputeClient(
        instances=[e2_micro, a1_existing],
        vnic_attachments={
            "ocid1.instance..a1": [
                SimpleNamespace(vnic_id="ocid1.vnic..a1", lifecycle_state="ATTACHED")
            ]
        },
    )
    vnet = FakeVnetClient(
        vnics={
            "ocid1.vnic..a1": SimpleNamespace(
                id="ocid1.vnic..a1",
                subnet_id="ocid1.subnet..1",
                private_ip="10.0.0.12",
                public_ip="140.238.10.20",
            )
        }
    )

    prov = OciProvisioner(
        _make_cfg(),
        identity_client=FakeIdentityClient(),
        compute_client=compute,
        vnet_client=vnet,
        sleep_fn=lambda _: None,
    )
    result = prov.run()

    assert result.status == "already_exists"
    assert result.instance_id == "ocid1.instance..a1"
    assert result.public_ip == "140.238.10.20"
    assert result.private_ip == "10.0.0.12"
    assert compute.launch_calls == []


def test_ignores_existing_e2_micro_and_terminated_a1_then_provisions_new_instance():
    e2_micro = SimpleNamespace(
        id="ocid1.instance..e2micro",
        display_name="my-micro-box",
        shape="VM.Standard.E2.1.Micro",
        lifecycle_state="RUNNING",
        availability_domain="kWVD:AP-MUMBAI-1-AD-1",
    )
    terminated_a1 = SimpleNamespace(
        id="ocid1.instance..old",
        display_name="oci-arm-mumbai",
        shape="VM.Standard.A1.Flex",
        lifecycle_state="TERMINATED",
        availability_domain="kWVD:AP-MUMBAI-1-AD-1",
    )
    created_a1 = SimpleNamespace(
        id="ocid1.instance..newa1",
        display_name="oci-arm-mumbai",
        shape="VM.Standard.A1.Flex",
        lifecycle_state="PROVISIONING",
        availability_domain="kWVD:AP-MUMBAI-1-AD-1",
    )
    compute = FakeComputeClient(
        instances=[e2_micro, terminated_a1],
        vnic_attachments={
            "ocid1.instance..newa1": [
                SimpleNamespace(vnic_id="ocid1.vnic..new", lifecycle_state="ATTACHED")
            ]
        },
        launch_outcomes=[
            _service_error(500, "InternalError", "Out of host capacity."),
            created_a1,
        ],
    )
    vnet = FakeVnetClient(
        vnics={
            "ocid1.vnic..new": SimpleNamespace(
                id="ocid1.vnic..new",
                subnet_id="ocid1.subnet..1",
                private_ip="10.0.0.25",
                public_ip="152.67.1.2",
            )
        }
    )

    sleeps = []
    clock = iter([0.0, 0.0, 1.0, 46.0, 47.0])
    prov = OciProvisioner(
        _make_cfg(max_attempts=5),
        identity_client=FakeIdentityClient(),
        compute_client=compute,
        vnet_client=vnet,
        sleep_fn=sleeps.append,
        monotonic_fn=lambda: next(clock, 100.0),
        rand_uniform_fn=lambda a, b: 1.0,
    )
    result = prov.run()

    assert result.status == "created"
    assert result.instance_id == "ocid1.instance..newa1"
    assert result.public_ip == "152.67.1.2"
    assert result.attempts == 2
    assert len(compute.launch_calls) == 2
    assert sleeps == [45.0]
    launch_req = compute.launch_calls[0]
    assert launch_req.shape == "VM.Standard.A1.Flex"
    assert launch_req.shape_config.ocpus == 1.0
    assert launch_req.shape_config.memory_in_gbs == 6.0
    assert launch_req.source_details.boot_volume_size_in_gbs == 50


def test_resolves_subnet_and_compartment_from_source_instance():
    source_inst = SimpleNamespace(
        id="ocid1.instance..e2micro",
        compartment_id="ocid1.compartment..prod",
        display_name="micro",
        shape="VM.Standard.E2.1.Micro",
        lifecycle_state="RUNNING",
        availability_domain="kWVD:AP-MUMBAI-1-AD-1",
    )
    created_a1 = SimpleNamespace(
        id="ocid1.instance..newa1",
        display_name="oci-arm-mumbai",
        shape="VM.Standard.A1.Flex",
        lifecycle_state="PROVISIONING",
        availability_domain="kWVD:AP-MUMBAI-1-AD-1",
    )
    compute = FakeComputeClient(
        instances=[source_inst],
        source_instance=source_inst,
        vnic_attachments={
            "ocid1.instance..e2micro": [
                SimpleNamespace(vnic_id="ocid1.vnic..e2", lifecycle_state="ATTACHED")
            ],
            "ocid1.instance..newa1": [],
        },
        launch_outcomes=[created_a1],
    )
    vnet = FakeVnetClient(
        vnics={
            "ocid1.vnic..e2": SimpleNamespace(
                id="ocid1.vnic..e2",
                subnet_id="ocid1.subnet..resolved",
                private_ip="10.0.0.5",
                public_ip="1.2.3.4",
            )
        }
    )

    cfg = _make_cfg(subnet_id=None, source_instance_id="ocid1.instance..e2micro")
    prov = OciProvisioner(
        cfg,
        identity_client=FakeIdentityClient(),
        compute_client=compute,
        vnet_client=vnet,
        sleep_fn=lambda _: None,
    )
    result = prov.run()

    assert result.status == "created"
    launch_req = compute.launch_calls[0]
    assert launch_req.compartment_id == "ocid1.compartment..prod"
    assert launch_req.create_vnic_details.subnet_id == "ocid1.subnet..resolved"


def test_fails_fast_with_available_versions_when_os_version_not_found():
    compute = FakeComputeClient(
        images=[],
        fallback_images=[
            SimpleNamespace(
                id="ocid1.image..u22",
                operating_system="Canonical Ubuntu",
                operating_system_version="22.04",
            ),
            SimpleNamespace(
                id="ocid1.image..u24",
                operating_system="Canonical Ubuntu",
                operating_system_version="24.04",
            ),
        ],
    )
    prov = OciProvisioner(
        _make_cfg(),
        identity_client=FakeIdentityClient(),
        compute_client=compute,
        vnet_client=FakeVnetClient(),
        sleep_fn=lambda _: None,
    )

    with pytest.raises(ConfigError, match="22.04, 24.04"):
        prov.run()


def test_rate_limit_429_triggers_backoff_and_exhausts_budget_cleanly():
    compute = FakeComputeClient(
        launch_outcomes=[
            _service_error(429, "TooManyRequests", "Rate limit exceeded"),
            _service_error(500, "InternalError", "Out of host capacity."),
        ]
    )
    sleeps = []
    clock = iter([0.0, 0.0, 1.0, 61.0, 62.0])
    prov = OciProvisioner(
        _make_cfg(retry_interval_seconds=45, max_run_seconds=120, max_attempts=2),
        identity_client=FakeIdentityClient(),
        compute_client=compute,
        vnet_client=FakeVnetClient(),
        sleep_fn=sleeps.append,
        monotonic_fn=lambda: next(clock, 200.0),
        rand_uniform_fn=lambda a, b: 1.0,
    )
    result = prov.run()

    assert result.status == "capacity_exhausted"
    assert result.attempts == 2
    assert sleeps[0] >= 60.0


def test_fails_fast_on_limit_exceeded_or_auth_error():
    compute = FakeComputeClient(
        launch_outcomes=[_service_error(400, "LimitExceeded", "Service limit reached")]
    )
    prov = OciProvisioner(
        _make_cfg(),
        identity_client=FakeIdentityClient(),
        compute_client=compute,
        vnet_client=FakeVnetClient(),
        sleep_fn=lambda _: None,
    )

    with pytest.raises(ProvisionerError, match="LimitExceeded"):
        prov.run()
    assert len(compute.launch_calls) == 1


def test_size_ladder_rotates_across_domains_and_fallback_sizes():
    capacity_error = _service_error(500, "InternalError", "Out of host capacity.")
    compute = FakeComputeClient(launch_outcomes=[capacity_error] * 4)
    prov = OciProvisioner(
        _make_cfg(max_attempts=4, size_ladder=((1.0, 6.0), (1.0, 4.0))),
        identity_client=FakeIdentityClient(ads=["AD-1", "AD-2"]),
        compute_client=compute,
        vnet_client=FakeVnetClient(),
        sleep_fn=lambda _: None,
        monotonic_fn=lambda: 0.0,
        rand_uniform_fn=lambda a, b: 1.0,
    )

    result = prov.run()

    assert result.status == "capacity_exhausted"
    assert result.attempts == 4
    assert [
        (c.availability_domain, c.shape_config.ocpus, c.shape_config.memory_in_gbs)
        for c in compute.launch_calls
    ] == [
        ("AD-1", 1.0, 6.0),
        ("AD-2", 1.0, 6.0),
        ("AD-1", 1.0, 4.0),
        ("AD-2", 1.0, 4.0),
    ]
    assert "1 OCPU/6 GB" in result.message
    assert "1 OCPU/4 GB" in result.message
