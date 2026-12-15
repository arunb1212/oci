# OCI `VM.Standard.A1.Flex` Auto-Provisioner (Mumbai)

Automated Python + GitHub Actions provisioner for Oracle Cloud Infrastructure `VM.Standard.A1.Flex` in `ap-mumbai-1` (Mumbai).

## What It Does

- Reuses your existing VCN/subnet (either via `OCI_SUBNET_ID`, or resolved automatically from your existing instance via `OCI_SOURCE_INSTANCE_ID`).
- Checks for an already-running or provisioning `VM.Standard.A1.Flex` (or matching `OCI_DISPLAY_NAME`) before launching so it stays idempotent and ignores your existing `VM.Standard.E2.1.Micro`.
- Retries every ~45s (with jitter) for up to 7 minutes per scheduled GitHub Actions run (`3,13,23,33,43,53 * * * *`), backing off on `429 TooManyRequests` and failing fast on bad credentials/config.
- Exits `0` when capacity is still unavailable so scheduled runs don't spam workflow failure emails.
- Opens a GitHub Issue with the instance OCID and IP addresses once provisioned, then automatically disables the workflow.

## GitHub Actions Setup

Create a **private** GitHub repository and push this code (keep `secrets.md`, `.env`, and `*.pem` untracked—they are already in `.gitignore`).

In your repository, go to **Settings → Secrets and variables → Actions → Secrets** and add:

| Secret | Where to get it |
|---|---|
| `OCI_USER_OCID` | OCI Console → Profile → My profile → OCID |
| `OCI_FINGERPRINT` | OCI Console → My profile → API keys → Fingerprint |
| `OCI_TENANCY_OCID` | OCI Console → Profile → Tenancy → OCID |
| `OCI_KEY_CONTENT` | Full text of your downloaded API private key `.pem` file |
| `OCI_SSH_PUBLIC_KEY` | Single-line `.pub` key (e.g. `cat ~/.ssh/oci_arm.pub`) |
| `OCI_SUBNET_ID` *or* `OCI_SOURCE_INSTANCE_ID` | Subnet OCID (`ocid1.subnet...`) or your existing `E2.1.Micro` instance OCID (`ocid1.instance...`) |

Optional **Secrets**:
- `OCI_COMPARTMENT_OCID` (only needed if using `OCI_SUBNET_ID` in a non-root compartment; auto-detected when using `OCI_SOURCE_INSTANCE_ID`).
- `OCI_KEY_PASSPHRASE` (if your `.pem` key is encrypted).

Optional **Variables** (defaults match `1 OCPU`, `6 GB RAM`, `50 GB boot volume`, `Canonical Ubuntu 20.04` in `ap-mumbai-1`):
- `OCI_REGION` (`ap-mumbai-1`)
- `OCI_DISPLAY_NAME` (`oci-arm-mumbai`)
- `OCI_OCPUS` (`1`), `OCI_MEMORY_GB` (`6`), `OCI_BOOT_VOLUME_GB` (`50`)
- `OCI_OS` (`Canonical Ubuntu`), `OCI_OS_VERSION` (`20.04`), or `OCI_IMAGE_ID` (explicit OCID)
- `RETRY_INTERVAL_SECONDS` (`45`), `MAX_RUN_SECONDS` (`420`)

> **Note on Ubuntu 20.04:** Ubuntu 20.04 reached standard EOL in May 2025. If OCI no longer lists `20.04` in `ap-mumbai-1` platform images, the first run will fail fast and print the available Ubuntu versions in your region so you can set `OCI_OS_VERSION` (e.g. `22.04` or `24.04`) or `OCI_IMAGE_ID`.

## Local Usage & Tests

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest -v
```

To test a single run locally:

```bash
set -a; source .env; set +a
PYTHONPATH=src .venv/bin/python -m oci_a1_provisioner
```
