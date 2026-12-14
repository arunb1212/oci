# OCI A1.Flex Auto-Provisioner Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a tested Python OCI `VM.Standard.A1.Flex` auto-provisioner and GitHub Actions workflow targeting `ap-mumbai-1` with idempotency, capacity retries, GitHub Issue notification, and workflow auto-disable.

**Architecture:** A modular Python package (`src/oci_a1_provisioner/`) separates environment configuration (`config.py`), OCI API provisioning with injected client dependencies (`provisioner.py`), and GitHub Actions CLI integration (`cli.py`, `__main__.py`). A scheduled GitHub Actions workflow runs every 10 minutes, outputs provisioning metadata, opens an Issue on success, and disables itself.

**Tech Stack:** Python 3.13, `oci` Python SDK, `pytest`, GitHub Actions (`gh` CLI).

## Global Constraints

- Default region: `ap-mumbai-1`; shape: `VM.Standard.A1.Flex`; `1` OCPU; `6` GB RAM; `50` GB boot volume; OS `Canonical Ubuntu` `20.04` (overridable via `OCI_IMAGE_ID` or env vars).
- Never commit secrets (`secrets.md`, `.env`, `*.pem`, `*.key` remain gitignored) and never log secret values.
- Capacity exhaustion returns exit code `0` (`capacity_exhausted`); configuration/auth/quota errors fail fast with non-zero exit code.

---

### Task 1: Configuration Loader & OCI Config Builder (`config.py`)

**Files:**
- Create: `src/oci_a1_provisioner/__init__.py`
- Create: `src/oci_a1_provisioner/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces: `ConfigError(ValueError)`, `ProvisionerConfig` dataclass, `load_config_from_env(environ: Mapping[str, str] | None = None) -> ProvisionerConfig`, `build_oci_config(cfg: ProvisionerConfig) -> dict[str, str]`

- [ ] **Step 1: Write failing tests for config validation, defaults, and OCI dict construction**
- [ ] **Step 2: Run `.venv/bin/pytest tests/test_config.py -v` and confirm RED**
- [ ] **Step 3: Implement `config.py` and `__init__.py`**
- [ ] **Step 4: Run `.venv/bin/pytest tests/test_config.py -v` and confirm GREEN**

---

### Task 2: Provisioner Core (`provisioner.py`)

**Files:**
- Create: `src/oci_a1_provisioner/provisioner.py`
- Test: `tests/test_provisioner.py`

**Interfaces:**
- Consumes: `ProvisionerConfig`, `ConfigError` from `oci_a1_provisioner.config`
- Produces: `ProvisionerError(RuntimeError)`, `ProvisionResult` dataclass, `OciProvisioner` class with `run() -> ProvisionResult`

- [ ] **Step 1: Write failing tests for network resolution (`OCI_SUBNET_ID` and `OCI_SOURCE_INSTANCE_ID`), idempotency (ignoring `VM.Standard.E2.1.Micro`), image lookup & missing-image diagnostic, capacity retry loop, 429 backoff, and fast-fail on auth/limit errors**
- [ ] **Step 2: Run `.venv/bin/pytest tests/test_provisioner.py -v` and confirm RED**
- [ ] **Step 3: Implement `provisioner.py`**
- [ ] **Step 4: Run `.venv/bin/pytest tests/test_provisioner.py -v` and confirm GREEN**

---

### Task 3: CLI Entrypoint & GitHub Actions Integration (`cli.py`, `__main__.py`)

**Files:**
- Create: `src/oci_a1_provisioner/cli.py`
- Create: `src/oci_a1_provisioner/__main__.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `load_config_from_env`, `build_oci_config`, `ConfigError`, `OciProvisioner`, `ProvisionerError`, `ProvisionResult`
- Produces: `main(argv: list[str] | None = None, environ: Mapping[str, str] | None = None) -> int`

- [ ] **Step 1: Write failing tests for CLI exit codes (`0` on created/already_exists/capacity_exhausted, `1` on config/provisioner error) and `$GITHUB_OUTPUT` / `$GITHUB_STEP_SUMMARY` formatting**
- [ ] **Step 2: Run `.venv/bin/pytest tests/test_cli.py -v` and confirm RED**
- [ ] **Step 3: Implement `cli.py` and `__main__.py`**
- [ ] **Step 4: Run `.venv/bin/pytest tests/test_cli.py -v` and confirm GREEN**

---

### Task 4: GitHub Actions Workflow, `.env.example`, and `README.md`

**Files:**
- Create: `.github/workflows/provision-a1.yml`
- Create: `.env.example`
- Create: `README.md`

- [ ] **Step 1: Write `.github/workflows/provision-a1.yml` with cron `*/10 * * * *`, `workflow_dispatch`, `concurrency`, `gh issue create`, and `gh workflow disable`**
- [ ] **Step 2: Write `.env.example` and `README.md` documenting secrets, variables, local test runs, and OCI setup**
- [ ] **Step 3: Run full test suite `.venv/bin/pytest -v` and validate YAML syntax**
