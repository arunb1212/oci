# OCI `VM.Standard.A1.Flex` Auto-Provisioner Design

**Date:** 2026-12-15  
**Target Region:** `ap-mumbai-1` (India West - Mumbai)

## Goal

Automatically provision a `VM.Standard.A1.Flex` (`1 OCPU`, `6 GB` RAM, `50 GB` boot volume, `Canonical Ubuntu 20.04` ARM64) instance in OCI Mumbai via scheduled GitHub Actions runs, reusing the user's existing VCN/subnet, opening a GitHub Issue on success, and disabling the scheduled workflow once provisioned.

## Architecture

1. **Python Package (`src/oci_a1_provisioner/`)**
   - `config.py`: Loads and validates configuration from environment variables (`OCI_*`, `RETRY_INTERVAL_SECONDS`, `MAX_RUN_SECONDS`) and builds the OCI SDK configuration dictionary. Never logs secrets.
   - `provisioner.py`: Pure, dependency-injected orchestration around OCI Identity, Compute, and VirtualNetwork clients:
     - **Network & Compartment Resolution**: Uses explicit `OCI_SUBNET_ID` when provided, or resolves the subnet and compartment automatically from an existing instance (`OCI_SOURCE_INSTANCE_ID`, e.g., the user's `VM.Standard.E2.1.Micro`) via `get_instance` -> `list_vnic_attachments` -> `get_vnic`.
     - **Idempotency Guard**: Before launching, lists non-terminated instances in the compartment and stops immediately if an instance matches `OCI_DISPLAY_NAME` or already uses shape `VM.Standard.A1.Flex` (ignoring unrelated shapes like `VM.Standard.E2.1.Micro`).
     - **Image Resolution**: Uses `OCI_IMAGE_ID` if given; otherwise queries `list_images` for `Canonical Ubuntu` `20.04` compatible with `VM.Standard.A1.Flex`. Fails fast with available Ubuntu versions in the region if no matching image is found.
     - **Retry / Backoff Loop**: Cycles through Availability Domains up to `MAX_RUN_SECONDS` with jittered `RETRY_INTERVAL_SECONDS`. Retries on capacity/transient errors (`500`/`503`), backs off on `429 TooManyRequests`, and fails fast on auth/config/quota (`400`/`401`/`403`/`404`/`LimitExceeded`) errors.
   - `cli.py` / `__main__.py`: CLI entrypoint writing human-readable logs, `$GITHUB_OUTPUT` variables (`provisioned`, `status`, `instance_id`, `public_ip`, `private_ip`, `availability_domain`, `shape`, `display_name`), and `$GITHUB_STEP_SUMMARY`.

2. **GitHub Actions Workflow (`.github/workflows/provision-a1.yml`)**
   - Runs every 10 minutes (`*/10 * * * *`) and on `workflow_dispatch`, with `concurrency` preventing overlapping runs.
   - Exits `0` when capacity is exhausted during a run so GitHub Actions does not spam error notifications on normal retries; exits non-zero on configuration/auth failures.
   - On `provisioned == 'true'` (`created` or `already_exists`), creates a GitHub Issue with instance details and disables the workflow via `gh workflow disable`.

3. **Security & Secrets**
   - `.gitignore` excludes `secrets.md`, `.env`, `*.pem`, `*.key`, and `.venv/`.
   - All credentials pass via GitHub Actions Secrets (`OCI_USER_OCID`, `OCI_FINGERPRINT`, `OCI_TENANCY_OCID`, `OCI_KEY_CONTENT`, `OCI_SSH_PUBLIC_KEY`, and `OCI_SUBNET_ID` or `OCI_SOURCE_INSTANCE_ID`).

## Testing Strategy

Unit tests (`tests/`) use lightweight fake OCI client doubles to verify:
- Config validation and defaults (including `source_instance_id` fallback vs `subnet_id`).
- Idempotency (ignores `VM.Standard.E2.1.Micro`, catches existing `VM.Standard.A1.Flex` or matching `display_name`).
- Image lookup & fast-fail diagnostic when an OS version is absent.
- Capacity retry (`500 Out of host capacity`), `429` exponential backoff, and fast-fail on `401`/`404`/`LimitExceeded`.
- End-to-end CLI output formatting for `$GITHUB_OUTPUT` and `$GITHUB_STEP_SUMMARY`.
