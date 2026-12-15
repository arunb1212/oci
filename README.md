# OCI `VM.Standard.A1.Flex` Auto-Provisioner (Mumbai)

Automated Python + GitHub Actions provisioner for Oracle Cloud Infrastructure `VM.Standard.A1.Flex` in `ap-mumbai-1` (Mumbai).

## What It Does

- Reuses your existing VCN/subnet (either via `OCI_SUBNET_ID`, or resolved automatically from your existing instance via `OCI_SOURCE_INSTANCE_ID`).
- Checks for an already-running or provisioning `VM.Standard.A1.Flex` (or matching `OCI_DISPLAY_NAME`) before launching so it stays idempotent and ignores your existing `VM.Standard.E2.1.Micro`.
- Retries every ~45s (with jitter) for up to 5.5 hours per run (roughly 440 attempts), backing off on `429 TooManyRequests` and failing fast on bad credentials/config.
- When a run's time budget is spent it **dispatches its own successor**, so hunting continues without gaps. The `schedule` trigger is kept only as a backup — it has never fired for this repository, so nothing depends on it.
- Rotates through a size ladder (`OCI_SIZE_LADDER`, default `1x6,1x4`) across every availability domain, because OCI grants capacity per request size.
- Always reports the outcome: a green run that did not provision emits an explicit `::warning::` annotation and a step-summary line, so "no capacity yet" is never indistinguishable from a dead workflow.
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
- `OCI_SIZE_LADDER` (`1x6,1x4`) — ordered `<ocpus>x<memory_gb>` fallbacks tried in rotation over every availability domain; the first entry wins over `OCI_OCPUS`/`OCI_MEMORY_GB`
- `OCI_OS` (`Canonical Ubuntu`), `OCI_OS_VERSION` (`20.04`), or `OCI_IMAGE_ID` (explicit OCID)
- `RETRY_INTERVAL_SECONDS` (`45`), `MAX_RUN_SECONDS` (`19800` = 5.5h, must stay below the job's `timeout-minutes: 355`), `MAX_ATTEMPTS` (unset = retry until `MAX_RUN_SECONDS` is spent)
- `MAX_CHAIN` (`500`) — safety cap on how many runs the auto-dispatch chain may create before it stops itself

> **Note on Ubuntu 20.04:** Ubuntu 20.04 reached standard EOL in May 2025. If OCI no longer lists `20.04` in `ap-mumbai-1` platform images, the first run will fail fast and print the available Ubuntu versions in your region so you can set `OCI_OS_VERSION` (e.g. `22.04` or `24.04`) or `OCI_IMAGE_ID`.

## Troubleshooting: "the workflow is green but nothing happens"

The provisioner exits `0` when OCI still has no capacity (so scheduled runs don't spam
failure emails), which means a green run does **not** prove anything was created. Check:

1. The **run's step summary** (Actions → run → summary) shows `status=capacity_exhausted`.
2. The run has a yellow **warning annotation**: `OCI A1.Flex not provisioned (capacity_exhausted)`.
3. An issue only exists if something was actually provisioned.

If no runs exist at all for the `schedule` event, GitHub is not firing the cron (delays and
drops happen; schedules are also disabled after 60 days of repository inactivity).

## Troubleshooting: "the run just stops after a while"

That is the retry budget ending, not a crash. `MAX_RUN_SECONDS` (`19800`) expires, the CLI
exits `0`, and the final step dispatches the next run. The chain only stops when:

- an instance was provisioned (the notify step creates an issue and disables the workflow),
- the provision step *failed* (bad config/credentials) — it will not loop on an error, or
- `MAX_CHAIN` auto-dispatched runs have been created.

Raise `MAX_RUN_SECONDS` only together with `timeout-minutes` in the workflow; GitHub caps a
job at 360 minutes, so `19800` / `355` is about the practical maximum per run.

If the final step logs `Could not auto-dispatch the next run`, the workflow token could not
trigger workflows: add a fine-grained PAT with *Actions: write* as the `GH_PAT` repository
secret (it is preferred over `GITHUB_TOKEN` automatically when present).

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
