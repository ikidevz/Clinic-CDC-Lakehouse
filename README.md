# Clinic CDC Lakehouse

![Main Logo](./assets/image.png)

Change data capture from an operational PostgreSQL database into a bronze, silver, gold and semantic lakehouse, with PII masking, automated quality
gates and a workload simulator that injects realistic data defects so the pipeline can be proven rather than assumed to be correct.

![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-336791)
![Terraform](https://img.shields.io/badge/IaC-Terraform-7B42BC)
![License](https://img.shields.io/badge/license-MIT-green)

## Table of contents

1. [Overview](#1-overview)
2. [Architecture](#2-architecture)
3. [Technology stack](#3-technology-stack)
4. [Getting started](#4-getting-started)
5. [Command reference](#5-command-reference)
6. [Configuration](#6-configuration)
7. [Repository map](#7-repository-map)
8. [Data model](#8-data-model)
9. [Data quality and governance](#9-data-quality-and-governance)
10. [Design decisions](#10-design-decisions)
11. [Operations and recovery](#11-operations-and-recovery)
12. [Infrastructure (Terraform)](#12-infrastructure-terraform)
13. [Security](#13-security)
14. [Project status and limitations](#14-project-status-and-limitations)
15. [Troubleshooting](#15-troubleshooting)
16. [License and acknowledgements](#16-license-and-acknowledgements)

---

## 1. Overview

A fictional clinic network records appointments, encounters, prescriptions and lab work in PostgreSQL. Analysts need trustworthy figures (no-show rate,
waiting time, lab turnaround) without querying the live system and without seeing patient identities. The data in real systems is never clean: events
arrive twice, out of order or late, columns appear without notice, and phone numbers end up in free-text notes.

This project builds the whole path from source to answer and makes each of those problems a first-class, tested scenario.

**What it does**

- Captures every insert, update and delete of the source database with a trigger-based change log (before and after images, ordered by `change_id`).
- Lands the changes untouched in a **bronze** layer on S3, then builds **silver** (clean, conformed, masked current state) and **gold** (certified dimensional model).
- Publishes gold to an analytical PostgreSQL database, with **semantic views** that define each business metric exactly once.
- Simulates the clinic day by day and injects ten catalogued defects, recording each one in a ground-truth ledger the pipeline never reads.
- Stops, rather than guesses, when something needs a human decision (exit code `2`), and resumes cleanly once it is resolved.

**Features**

| Area                 | Capability                                                                                                                  |
| -------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| Ingestion            | CDC with a watermark that moves only after every file is written (conditional write); duplicate files and events collapsed  |
| Correctness          | Idempotent, incremental, replayable: re-running any stage or replaying a day yields identical results                       |
| Late and broken data | Orphans held then released or rejected after a grace period; late changes restated inside a window, reported outside it     |
| Schema evolution     | Unknown source columns block the build until reviewed and approved in settings                                              |
| Privacy              | HMAC hashing, partial masking, value-stable fake names, typed redaction of free text, canary-based verification             |
| Modelling            | Star schema with a slowly changing (type 2) patient dimension; 11 gold tables, 5 semantic views                             |
| Governance           | Table registry, metric dictionary, access model, and a lint (rules M1 to M10) that turns the standard into automated checks |
| Operability          | One CLI, a run ledger in DynamoDB, lineage and quality results stored in the warehouse                                      |
| Infrastructure       | Terraform for buckets, encryption, control tables, Glue catalog and IAM; Docker Compose for the supporting services         |

---

## 2. Architecture

```mermaid
flowchart LR
    SIM[Workload simulator<br/>stage 03] --> OLTP[(OLTP PostgreSQL<br/>clinic_ops + cdc.change_log)]
    OLTP -->|stage 04 extract| BRONZE[/Bronze<br/>S3 NDJSON change envelopes/]
    BRONZE -->|stage 05 build silver| SILVER[/Silver<br/>S3 Parquet, masked current state/]
    SILVER -->|stage 07 build gold| GOLD[/Gold<br/>S3 Parquet/]
    GOLD --> OLAP[(OLAP PostgreSQL<br/>gold, semantic views, ops)]
    SILVER -. rejects, drift, quality results .-> OLAP
    OLAP -->|stage 09 serve check| Q{{8 standing questions<br/>vs answers computed from silver}}
    CTRL[(DynamoDB<br/>run ledger, watermarks)] -.- BRONZE
```

| Layer        | Storage                                              | Contract                                                                                            |
| ------------ | ---------------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| **OLTP**     | PostgreSQL `clinic`                                  | The operational source. A trigger writes every change to `cdc.change_log`                           |
| **Bronze**   | S3 `clinic-bronze-<env>`, NDJSON                     | Raw change envelopes with lineage, organised by source system, never edited                         |
| **Silver**   | S3 `clinic-silver-<env>`, Parquet                    | Standardised, conformed, masked current state with soft deletes; survives a change of source system |
| **Gold**     | S3 `clinic-gold-<env>` and PostgreSQL `gold_<env>_*` | Certified dimensional model, restated over a lookback window                                        |
| **Semantic** | PostgreSQL views `semantic_<env>_*`                  | One definition per metric, reading certified gold only                                              |
| **Ops**      | PostgreSQL `ops_<env>`                               | Quality results, rejects (masked payloads), drift events, lineage, registry, lint results           |
| **Control**  | DynamoDB `pipeline_runs_<env>`, `watermarks_<env>`   | One entry per script run; one extract watermark per source table                                    |

Medallion layers organise and clean the data. The **OLAP** database is where the finished result (gold plus semantic views) is served. Only gold is copied
into it; bronze and silver stay in S3.

Cloud services are provided locally by [Floci](https://floci.io/aws), an AWS emulator, so the same code runs unchanged against real AWS
(leave `emulator_endpoint` empty and the default AWS credential chain is used).

---

## 3. Technology stack

| Concern                              | Choice                                                                         |
| ------------------------------------ | ------------------------------------------------------------------------------ |
| Language                             | Python 3.11 or newer                                                           |
| AWS emulation                        | Floci (S3, DynamoDB, Glue, IAM, KMS)                                           |
| Operational and analytical databases | PostgreSQL 16 (two containers)                                                 |
| Transformation                       | DuckDB SQL over Arrow tables; Parquet through PyArrow                          |
| Configuration                        | pydantic-settings (TOML, `.env`, `CLINIC_*` variables); secrets as `SecretStr` |
| Synthetic data                       | IkiDataGenerator, seeded per day and table                                     |
| PII masking                          | Iki_PII_Masker, Faker                                                          |
| Data contracts                       | pandera                                                                        |
| Infrastructure as code               | Terraform (AWS provider 5.x)                                                   |
| Supporting services                  | Docker Compose: Floci, PostgreSQL (two instances), pgAdmin                     |

---

## 4. Getting started

### Prerequisites

- Python 3.11 or newer and `pip`
- Docker with the Compose plugin (`docker compose`), used only for the supporting services (Floci, PostgreSQL, pgAdmin)
- Terraform 1.6 or newer (optional; only for `cdc.py tf ...`)

### Install

The Python code runs directly on your machine in a virtual environment; there is no container image for it.

```bash
git clone <repository-url> clinic-cdc-lakehouse
cd clinic-cdc-lakehouse

python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
python3 cdc.py install               # pip install -r requirements.txt

cp .env.example .env                 # local development values only
```

### Start the local stack and verify the environment

```bash
python3 cdc.py up                    # Floci :4566, OLTP :5433, OLAP :5434, pgAdmin :5050
python3 cdc.py check                 # Python, packages, configuration, Docker and the three service ports
```

### Run the pipeline

```bash
python3 cdc.py run                   # runs until the day-4 schema change blocks it (exit code 2)
```

The simulator adds a column to the source on simulated day 4. The pipeline does not guess what to do with it: it records a drift event and stops.

```text
BLOCKED: B-05 schema drift: new column(s) patients.language in the source. Review them, then add them to approve_drift
in config/settings.toml (for example approve_drift = ["patients.language"]) and re-run.
Stopped: 05_build_silver.py exited with code 2 (blocked by a quality gate).
If this is the schema-drift gate (B-05): review the new column, then approve it with
`python3 cdc.py run --approve patients.language` (or add it to approve_drift in config/settings.toml) and run again.
```

Review the change, approve it, and resume. The run picks up on day 4 and finishes:

```bash
python3 cdc.py run --approve patients.language
```

Abridged output of a finished run (tiny profile; counts vary with the seed and profile):

```text
Day 7 (2026-03-08): 4 new patients, 15 new appointments, 26 status updates, 3 cancellations, 2 late updates.
Silver checks: 7 passed, 0 failed.
Gold checks: 6 passed, 0 failed.
Serve check: 8 of 8 answers match.
10 rules checked, 0 violations. Catalog page written (data-catalog.md).
State saved as clinic-dev-day7 (oltp, olap).
Pipeline complete.
```

Without Terraform, `run` creates the buckets and DynamoDB tables itself. Terraform adds the Glue catalog, IAM roles and the full encryption setup.
A `dev`-profile run (2,000 patients, 6,000 appointments, 7 days) takes about two minutes.

### Terraform (optional infrastructure)

Run it through the project CLI from the repository root:

```bash
python3 cdc.py tf init
python3 cdc.py tf validate                 # fmt check + terraform validate
python3 cdc.py tf plan  --env dev          # Floci: emulator_endpoint = http://localhost:4566 (envs/dev.tfvars)
python3 cdc.py tf apply --env dev
python3 cdc.py tf output > .state/terraform_outputs.json
```

Or call Terraform directly:

```bash
terraform -chdir=terraform apply -var-file=envs/dev.tfvars
```

For real AWS use `envs/prod.tfvars` (empty `emulator_endpoint` = default credential chain) and pass your own principals:

```bash
terraform -chdir=terraform apply -var-file=envs/prod.tfvars -var 'trusted_principal_arns=["arn:aws:iam::123456789012:root"]'
```

Configure a remote `backend "s3"` for shared environments (see `versions.tf`) and commit `.terraform.lock.hcl`.

**Notes**

- `terraform/main.tf` reads `../config/access_model.json` (relative to this folder); the IAM module turns it into role policies. Run Terraform from the repository root through the CLI (or `terraform -chdir=terraform ...`).
- After changing a table spec in `src/schemas.py`, run `python3 cdc.py docs` so `modules/catalog/tables.json` stays in sync.
- A second `plan` straight after `apply` should report no changes.

### Look at the results

```bash
# warehouse: appointments by outcome
psql "postgresql://clinic:clinic@localhost:5434/clinic_dw" \
  -c "select outcome, count(*) from gold_dev_operations.fct_appointment group by 1 order by 1"

# a governed metric
psql "postgresql://clinic:clinic@localhost:5434/clinic_dw" \
  -c "select * from semantic_dev_operations.v_no_show_rate order by date_key desc limit 5"

# what the quality gates found
psql "postgresql://clinic:clinic@localhost:5434/clinic_dw" \
  -c "select check_id, status, observed from ops_dev.dq_results order by checked_at desc limit 10"
```

**pgAdmin** is available at <http://localhost:5050>. It runs in single-user mode (no login prompt) and is reachable only from your machine. Register the servers
with host `oltp` or `olap`, port `5432`, user `clinic` and the password from `.env` (default `clinic`).

Stop everything with `python3 cdc.py down` (add `-v` to delete the database volumes).

---

## 5. Command reference

Everything goes through one file: `python3 cdc.py <command> [options]`. Use `-h` after any command for its options.

| Command                       | Purpose                                                                                                      |
| ----------------------------- | ------------------------------------------------------------------------------------------------------------ |
| `install`                     | Install the Python dependencies from `requirements.txt`                                                      |
| `up [--no-wait]`              | Start Floci, both PostgreSQL databases and pgAdmin (runs `docker compose up -d --wait`)                      |
| `down [-v]`                   | Stop the containers; `-v` also deletes the volumes                                                           |
| `status`                      | Show container status                                                                                        |
| `logs [service]`              | Follow logs of `floci`, `oltp`, `olap` or `pgadmin`                                                          |
| `check`                       | Check Python version, packages, configuration, Docker and service ports                                      |
| `run [options]`               | Run the whole pipeline. Resumable: after a blocked stage is fixed, run it again                              |
| `stage <id> [options]`        | Run one stage, for example `05`, `build_silver` or `05_build_silver`                                         |
| `reset [--yes]`               | Delete all data of an environment (asks for confirmation; refuses `prod`)                                    |
| `vocab`                       | Spike S0: re-freeze generator vocabularies into `config/reference/` (overwrites those CSV files)             |
| `docs`                        | Regenerate `terraform/modules/catalog/tables.json` and `docs/data-model.md` from `src/schemas.py`            |
| `tf <action> [--env] [--yes]` | Terraform wrapper (`init`, `fmt`, `validate`, `plan`, `apply`, `destroy`, `output`) run inside `./terraform` |

**Options of `run`, `stage` and `reset`**

| Option                              | Effect                                                  | Same as                       |
| ----------------------------------- | ------------------------------------------------------- | ----------------------------- |
| `--env dev\|test\|prod`             | Target environment                                      | `CLINIC_ENVIRONMENT`          |
| `--profile tiny\|dev\|demo\|stress` | Data volume                                             | `CLINIC_SCALE_PROFILE`        |
| `--days N`                          | Simulated business days                                 | `CLINIC_DAYS_TO_SIMULATE`     |
| `--approve TABLE.COLUMN ...`        | Approve reviewed schema drift, e.g. `patients.language` | `CLINIC_APPROVE_DRIFT`        |
| `--no-defects`                      | Do not inject the test defects                          | `CLINIC_INJECT_DEFECTS=false` |
| `--replay YYYY-MM-DD`               | Rebuild silver and gold as of this simulated date       | `CLINIC_RUN_DATE`             |

**Examples**

```bash
python3 cdc.py run --profile tiny --days 3          # small, fast run
python3 cdc.py run --env test --profile dev         # separate environment, separate buckets and schemas
python3 cdc.py stage 06                             # re-run the silver quality checks only
python3 cdc.py stage 05 --replay 2026-03-05 --approve patients.language   # rebuild as of day 4
python3 cdc.py stage 05 --approve patients.language # then catch up to the latest day
python3 cdc.py reset --env test --yes
python3 cdc.py tf plan --env dev
```

### The stages

Each stage reads `config/settings.toml`, writes an entry to the run ledger, and prints one plain sentence. Exit codes: `0` success, `1` failure,
`2` blocked by a quality gate (a person must decide; do not retry blindly).

| Stage | Script                   | What it does                                                                                  |
| ----- | ------------------------ | --------------------------------------------------------------------------------------------- |
| 01    | `01_provision_source.py` | Create the source schemas and initial data (triggers off, parents first); create OLAP schemas |
| 02    | `02_extract_snapshot.py` | One-time snapshot of every source table into bronze (check B-01)                              |
| 03    | `03_simulate_day.py`     | Apply the next simulated business day: workload, defects, day-4 schema change                 |
| 04    | `04_extract_changes.py`  | Change log to bronze files; watermark moves after the write (checks B-01 to B-04)             |
| 05    | `05_build_silver.py`     | De-duplicate, drift gate, rules, masking, parent check, history, identity resolution          |
| 06    | `06_check_silver.py`     | Checks S-01 to S-07                                                                           |
| 07    | `07_build_gold.py`       | Build gold; write Parquet and warehouse tables; refresh the semantic views                    |
| 08    | `08_check_gold.py`       | Checks G-01 to G-05 and M-01                                                                  |
| 09    | `09_serve_check.py`      | Eight standing questions compared with answers computed independently from silver             |
| 10    | `10_save_state.py`       | `floci snapshot save` and `pg_dump` of both databases into `.state/snapshots/`                |
| 11    | `11_check_standard.py`   | Lint rules M1 to M10; regenerate the catalog page                                             |

`run` executes 01, 02 once, then for each simulated day 03 to 09, then 11 and 10.

---

## 6. Configuration

All options are in [`config/settings.toml`](config/settings.toml). Any key can be overridden by an environment variable named `CLINIC_<KEY>` (or the matching CLI
option); lists use JSON, for example `CLINIC_APPROVE_DRIFT='["patients.language"]'`. Precedence: CLI option, environment, `.env`, `settings.toml`.

| Key                                                        | Default                     | Meaning                                                                                     |
| ---------------------------------------------------------- | --------------------------- | ------------------------------------------------------------------------------------------- |
| `environment`                                              | `dev`                       | `dev`, `test` or `prod`; part of every bucket, schema and table name                        |
| `scale_profile`                                            | `dev`                       | Data volume (table below)                                                                   |
| `seed`                                                     | `20260302`                  | Master seed; the same seed always yields the same clinic                                    |
| `start_date`                                               | `2026-03-02`                | First simulated business day                                                                |
| `days_to_simulate`                                         | `7`                         | Number of simulated days                                                                    |
| `run_date`                                                 | `auto`                      | A date triggers a replay of silver and gold as of that day                                  |
| `lookback_days`                                            | `14`                        | Gold restatement window; older late changes are reported, not restated                      |
| `grace_days`                                               | `2`                         | How long an orphaned child waits for its parent                                             |
| `slots_per_provider_day`                                   | `16`                        | Capacity used by the utilization metric                                                     |
| `bronze_retention_days`                                    | `30`                        | Processed bronze files older than this move to `_archive/` (never below `lookback_days`)    |
| `unresolved_alert_days`                                    | `3`                         | Unprocessed bronze files older than this raise a lint violation                             |
| `extractor_batch_max_rows`                                 | `20000`                     | Rows per bronze file                                                                        |
| `emulator_endpoint`                                        | `http://localhost:4566`     | Floci URL; empty string means real AWS                                                      |
| `aws_region`, `aws_access_key_id`, `aws_secret_access_key` | `us-east-1`, `test`, `test` | Used only with an emulator endpoint                                                         |
| `oltp_dsn`, `olap_dsn`                                     | local dev DSNs              | Connection strings (secrets)                                                                |
| `masking_salt`                                             | `dev-only-salt`             | Key for the HMAC hashes (secret); `prod` refuses the dummy value                            |
| `approve_drift`                                            | `[]`                        | Reviewed new source columns, written as `table.column`                                      |
| `inject_defects`                                           | `auto`                      | On in dev and test, off in prod                                                             |
| `defect_min_one`                                           | `true`                      | Every defect fires at least once per day, even at small volumes                             |
| `serving_engine`                                           | `postgres`                  | `postgres` or `athena` (what stage 09 queries)                                              |
| `sandbox_ttl_days`                                         | `30`                        | Lifetime of objects in the sandbox bucket (mirrors the Terraform variable of the same name) |
| `source_db_name`                                           | `clinic`                    | Informational; the `oltp_dsn` decides which database is used                                |
| `log_level`                                                | `INFO`                      | Python log level                                                                            |

**Scale profiles**

| Profile  | Branches | Providers | Patients | Appointments (initial) | Use                                   |
| -------- | -------- | --------- | -------- | ---------------------- | ------------------------------------- |
| `tiny`   | 2        | 6         | 200      | 600                    | quick runs, experiments               |
| `dev`    | 4        | 25        | 2,000    | 6,000                  | default; about two minutes for 7 days |
| `demo`   | 12       | 150       | 20,000   | 60,000                 | demonstrations                        |
| `stress` | 40       | 600       | 200,000  | 600,000                | load and scaling checks               |

**Docker Compose variables** (read from `.env`): `OLTP_PASSWORD`, `OLAP_PASSWORD` (default `clinic`), `PGADMIN_EMAIL`, `PGADMIN_PASSWORD`. If you change a
database password, set `CLINIC_OLTP_DSN` / `CLINIC_OLAP_DSN` to match.

---

## 7. Repository map

Every file in the repository and its purpose (directories first, then root files):

```text
.
├── config/                                         # settings, standards, access model, masking profile, registry, frozen vocabularies
│   ├── reference/                                  # frozen generator vocabularies and mapping tables
│   │   ├── appointment_status.csv                  # frozen generator values: appointment status (raw)
│   │   ├── blood_type.csv                          # frozen generator values: blood type
│   │   ├── branches.csv                            # the 12 clinic branches: city, region, postal code, traffic weight
│   │   ├── drug_name_generic.csv                   # frozen generator values: generic drug names
│   │   ├── first_name.csv                          # frozen generator values: first names
│   │   ├── gender_binary.csv                       # frozen generator values: sex (raw)
│   │   ├── health_insurance_plan.csv               # frozen generator values: insurance plans
│   │   ├── icd10_diagnosis_code.csv                # frozen generator values: ICD-10 diagnosis codes
│   │   ├── lab_test.csv                            # frozen generator values: lab tests
│   │   ├── lab_test_type.csv                       # frozen generator values: lab test types
│   │   ├── last_name.csv                           # frozen generator values: last names
│   │   ├── medical_specialty.csv                   # frozen generator values: medical specialties
│   │   ├── medication_dosage.csv                   # frozen generator values: medication dosages
│   │   ├── pharmacy_name.csv                       # frozen generator values: pharmacy names
│   │   ├── sex_map.csv                             # mapping: raw sex value -> Male / Female
│   │   ├── status_map.csv                          # mapping: raw appointment status -> scheduled / checked_in / completed / no_show
│   │   ├── symptom.csv                             # frozen generator values: symptoms (appointment reason)
│   │   ├── triage_level.csv                        # frozen generator values: triage level (raw)
│   │   └── triage_map.csv                          # mapping: raw triage level -> 1 (most urgent) .. 5
│   ├── registry/                                   # table registry and metric dictionary (version-controlled catalog)
│   │   ├── metric_dictionary.toml                  # the 5 governed metrics, with the SQL that check M-01 compares
│   │   └── table_registry.toml                     # catalog of all 43 tables: layer, kind, owner, steward, grain, PII, certification
│   ├── access_model.json                           # declared role-by-layer access; source of the IAM roles and of lint rule M6
│   ├── masking_profile.yaml                        # PII masking profile: strategy per column, table scoping, free-text columns
│   ├── settings.toml                               # every runtime option: environment, scale profile, seed, endpoints, retention, engine
│   └── standard.toml                               # naming standard: environments, layers, bucket/database patterns, declared sources
├── scripts/                                        # numbered stage entry points and maintenance scripts (run them through cdc.py)
│   ├── 01_provision_source.py                      # stage 01: create the source database and initial data; create OLAP schemas
│   ├── 02_extract_snapshot.py                      # stage 02: one-time snapshot of every source table into bronze
│   ├── 03_simulate_day.py                          # stage 03: apply the next simulated business day to the source
│   ├── 04_extract_changes.py                       # stage 04: extract new changes into bronze, move the watermark
│   ├── 05_build_silver.py                          # stage 05: build silver (dedupe, rules, masking, parent check, identity)
│   ├── 06_check_silver.py                          # stage 06: silver quality checks S-01..S-07
│   ├── 07_build_gold.py                            # stage 07: build gold, load Parquet and the warehouse, refresh views
│   ├── 08_check_gold.py                            # stage 08: gold and semantic checks G-01..G-05, M-01
│   ├── 09_serve_check.py                           # stage 09: eight standing questions checked against silver
│   ├── 10_save_state.py                            # stage 10: save emulator state and dumps of both databases
│   ├── 11_check_standard.py                        # stage 11: standard lint M1..M10 and catalog page
│   ├── gen_catalog.py                              # write terraform/modules/catalog/tables.json from src/schemas.py
│   ├── gen_docs.py                                 # write docs/data-model.md from src/schemas.py
│   ├── reset_everything.py                         # clean slate for one environment (refuses prod)
│   ├── run_all.py                                  # whole pipeline, resumable
│   └── s0_freeze_vocab.py                          # spike S0: freeze generator vocabularies into config/reference/
├── sql/                                            # all SQL, grouped by where it runs
│   ├── gold/                                       # dimensional model (DuckDB)
│   │   ├── agg_branch_daily.sql                    # per branch per day: scheduled, completed, no-shows, wait, utilization
│   │   ├── agg_diagnosis_monthly.sql               # encounters per branch, month and diagnosis
│   │   ├── agg_lab_turnaround_weekly.sql           # lab turnaround per test type and week
│   │   ├── dim_branch.sql                          # branch dimension
│   │   ├── dim_date.sql                            # calendar dimension
│   │   ├── dim_patient.sql                         # patient dimension, SCD type 2 over city and insurance plan
│   │   ├── dim_provider.sql                        # provider dimension
│   │   ├── fct_appointment.sql                     # appointment fact: outcome, lead time, wait, duration
│   │   ├── fct_encounter.sql                       # encounter fact: diagnosis, vitals, blood-pressure band
│   │   ├── fct_lab_result.sql                      # lab result fact: turnaround hours, abnormal flag
│   │   └── fct_prescription.sql                    # prescription fact
│   ├── olap/                                       # warehouse objects (PostgreSQL)
│   │   ├── 00_ops.sql                              # ops tables: DQ results, rejects, drift, lineage, registry, lint, bronze files
│   │   └── 20_semantic.sql                         # the 5 semantic views over certified gold
│   ├── oltp/                                       # source database objects (PostgreSQL)
│   │   ├── 01_schema.sql                           # source schemas: clinic_ops (8 tables), cdc, qa
│   │   └── 02_cdc.sql                              # change_log table, generic trigger function, one trigger per table
│   └── silver/                                     # typed extraction per table (DuckDB)
│       ├── appointment.sql                         # typed extraction of appointments from change events
│       ├── appointment_status_history.sql          # one row per appointment status change
│       ├── branch.sql                              # typed extraction of branches
│       ├── encounter.sql                           # typed extraction of encounters; parses vitals, derives duration
│       ├── lab_order.sql                           # typed extraction of lab orders
│       ├── lab_result.sql                          # typed extraction of lab results
│       ├── patient.sql                             # typed extraction of patients (pre-masking)
│       ├── patient_version.sql                     # one row per patient change (city, insurance plan)
│       ├── prescription.sql                        # typed extraction of prescriptions
│       └── provider.sql                            # typed extraction of providers (pre-masking)
├── src/                                            # application code (Python package)
│   ├── extract/                                    # OLTP -> bronze
│   │   ├── __init__.py
│   │   ├── changes.py                              # change log -> bronze files; watermark; defects A-D01, A-D02, A-D06
│   │   └── snapshot.py                             # initial snapshot into bronze; file registration
│   ├── fixtures/                                   # drills and fixtures
│   │   ├── __init__.py
│   │   └── source_swap.py                          # source-swap drill: same data through a DMS-style envelope
│   ├── generate/                                   # synthetic clinic data
│   │   ├── __init__.py
│   │   ├── defects.py                              # defect helpers: counts, duplicate variants, PII notes, canaries
│   │   ├── factory.py                              # IkiDataGenerator schemas per table, seeded and reproducible
│   │   ├── integrity.py                            # initial dataset: parents first, time order, state machine
│   │   ├── rng.py                                  # seeded random streams per (seed, day, table)
│   │   └── vocab.py                                # frozen vocabularies and mapping loaders
│   ├── quality/                                    # quality gates
│   │   ├── __init__.py
│   │   └── checks.py                               # quality check catalog B / S / G / M and gate logic
│   ├── serve/                                      # serve check
│   │   ├── __init__.py
│   │   └── questions.py                            # eight standing questions and their independent expected answers
│   ├── source/                                     # source system and workload
│   │   ├── __init__.py
│   │   ├── provision.py                            # create the source database and load initial data
│   │   ├── qa.py                                   # writers for the defect ledger and canary registry
│   │   └── simulator.py                            # daily workload simulator and defect injection
│   ├── stages/                                     # stage logic, one module per script
│   │   ├── __init__.py                             # one module per pipeline stage
│   │   ├── build_gold.py                           # stage 07 logic
│   │   ├── build_image.py                          # script 00: build and push the pipeline Docker image to ECR
│   │   ├── build_silver.py                         # stage 05 logic
│   │   ├── check_gold.py                           # stage 08 logic
│   │   ├── check_silver.py                         # stage 06 logic
│   │   ├── check_standard.py                       # stage 11 logic
│   │   ├── extract_changes.py                      # stage 04 logic
│   │   ├── extract_snapshot.py                     # stage 02 logic
│   │   ├── provision_source.py                     # stage 01 logic
│   │   ├── save_state.py                           # stage 10 logic
│   │   ├── serve_check.py                          # stage 09 logic
│   │   └── simulate_day.py                         # stage 03 logic
│   ├── standard/                                   # standard lint and catalog
│   │   ├── __init__.py
│   │   ├── catalog.py                              # live catalog: Postgres + S3 prefixes + Glue
│   │   ├── catalog_page.py                         # writes docs/data-catalog.md
│   │   └── rules.py                                # lint rules M1..M10
│   ├── transform/                                  # bronze -> silver -> gold
│   │   ├── __init__.py
│   │   ├── gold.py                                 # gold build: DuckDB SQL, window restatement, Parquet and warehouse load
│   │   ├── masking.py                              # PII masking and verification
│   │   ├── rules.py                                # type and vocabulary rules, reject reason codes
│   │   ├── silver.py                               # silver build: dedupe, drift gate, rules, masking, hold/release, history, identity
│   │   └── sources.py                              # bronze source adapters (native and DMS-style envelope)
│   ├── __init__.py                                 # makes src a package
│   ├── aws.py                                      # boto3 clients: emulator or real AWS (default credential chain), retries, timeouts
│   ├── bootstrap.py                                # create buckets, control tables and OLAP schemas without Terraform
│   ├── db.py                                       # PostgreSQL access: typed rows, retrying connect, SQL file rendering
│   ├── errors.py                                   # exception hierarchy
│   ├── lake.py                                     # S3 helpers: NDJSON, Parquet, paginated listing, event checksum
│   ├── ledger.py                                   # DynamoDB run ledger and watermarks; lineage and DQ result writers
│   ├── log.py                                      # logging setup
│   ├── profiles.py                                 # scale profiles (tiny, dev, demo, stress) and daily workload volumes
│   ├── runner.py                                   # stage harness: ledger entry, exit codes 0 / 1 / 2, one-sentence result
│   ├── runtime.py                                  # how `cdc.py run` launches a stage: a local Python process
│   ├── schemas.py                                  # table specs: single source for Arrow, PostgreSQL DDL and Glue definitions
│   └── settings.py                                 # typed settings, secrets as SecretStr, naming function for every bucket/database
├── terraform/                                      # AWS infrastructure as code
│   ├── envs/                                       # per-environment variables
│   │   ├── dev.tfvars                              # variables for the Floci (emulator) environment
│   │   ├── prod.tfvars                             # variables for real AWS (empty emulator endpoint)
│   │   └── test.tfvars                             # variables for the test environment
│   ├── modules/                                    # reusable modules
│   │   ├── catalog/                                # Glue catalog
│   │   │   ├── main.tf                             # Glue databases and tables from tables.json
│   │   │   └── tables.json                         # generated table definitions (python3 cdc.py docs)
│   │   ├── control/                                # DynamoDB control tables
│   │   │   └── main.tf                             # DynamoDB run ledger and watermark tables
│   │   ├── iam/                                    # roles and policies
│   │   │   └── main.tf                             # IAM roles and policies from access_model.json
│   │   └── storage/                                # buckets and encryption
│   │       └── main.tf                             # S3 buckets per layer: KMS, versioning, TLS-only, lifecycle
│   ├── .tflint.hcl                                 # tflint configuration
│   ├── main.tf                                     # wires the modules; also an ECR repository, ECS cluster and log group (container runs only)
│   ├── outputs.tf                                  # bucket names, Glue databases, ECR URL, role ARNs
│   ├── providers.tf                                # AWS provider: Floci endpoints or real AWS, default tags
│   ├── README.md                                   # how to run the Terraform code
│   ├── variables.tf                                # input variables with validation
│   └── versions.tf                                 # Terraform and provider versions; remote state example
├── .dockerignore                                   # Docker build context exclusions
├── .env.example                                    # template for your local .env (dummy values; .env itself is git-ignored)
├── .gitignore                                      # files git must not track
├── cdc.py                                          # single command-line entry point: setup, run, stage, reset, terraform, docs
├── docker-compose.yml                              # local stack: Floci (AWS emulator), OLTP and OLAP PostgreSQL, pgAdmin
├── LICENSE                                         # MIT license
├── README.md                                       # this document
└── requirements.txt                                # Python dependencies
```

Created at runtime and not tracked by git: `.state/` (emulator data, database dumps, image info), `docs/` (`data-model.md` and `data-catalog.md`, written by
`python3 cdc.py docs` and stage 11), `.env`, `.venv/`, caches and notebooks. See `.gitignore` for the full list of ignored paths (`.venv/`, `__pycache__/`, `*.pyc`, `.env`, `.state/*`, `.mypy_cache/`, `.ruff_cache/`, `.pytest_cache/`, `.coverage`, `htmlcov/`, `dist/`, `build/`, `*.egg-info/`, `.DS_Store`, `.idea/`, `.vscode/`, `bin/`, `*.ipynb`).

### How the code is organised

| Package                                    | Responsibility                                                                                                       | Start with                                             |
| ------------------------------------------ | -------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------ |
| `settings`, `profiles`, `errors`, `log`    | Typed configuration, the single naming function, scale profiles, exceptions, logging                                 | `src/settings.py`                                      |
| `aws`, `lake`, `db`, `ledger`, `bootstrap` | Access to S3, DynamoDB and PostgreSQL; nothing else calls boto3 or psycopg                                           | `src/lake.py`, `src/ledger.py`                         |
| `runner`, `runtime`, `cli`, `stages/`      | Stage harness (exit codes, ledger), how stages are launched, orchestration                                           | `src/runner.py`, `src/cli.py`                          |
| `schemas`                                  | One spec for silver and gold tables; generates Arrow schemas, PostgreSQL DDL, Glue definitions, `docs/data-model.md` | `src/schemas.py`                                       |
| `generate/`, `source/`                     | Reproducible synthetic clinic, workload simulator, defect injection and the ground-truth ledger                      | `src/generate/integrity.py`, `src/source/simulator.py` |
| `extract/`                                 | OLTP to bronze: snapshot, change extraction, watermark, extractor-side defects                                       | `src/extract/changes.py`                               |
| `transform/`                               | Bronze to silver to gold: rules, masking, hold/release, history, identity, window restatement                        | `src/transform/silver.py`, `src/transform/gold.py`     |
| `quality/`, `serve/`                       | Quality gates and the standing-question check                                                                        | `src/quality/checks.py`                                |
| `standard/`                                | The medallion standard as code: live catalog, lint rules M1 to M10, catalog page                                     | `src/standard/rules.py`                                |
| `fixtures/`                                | Source-swap drill: same data through a DMS-style envelope into a second environment                                  | `src/fixtures/source_swap.py`                          |

Suggested reading order: `src/settings.py`, `src/runner.py`, `sql/oltp/02_cdc.sql`, `src/source/simulator.py`, `src/extract/changes.py`, `src/transform/silver.py`,
`sql/gold/dim_patient.sql`, `src/transform/gold.py`, `src/quality/checks.py`, `src/standard/rules.py`.

---

## 8. Data model

### Source (PostgreSQL schema `clinic_ops`)

```mermaid
erDiagram
    BRANCHES ||--o{ PROVIDERS : employs
    BRANCHES ||--o{ APPOINTMENTS : hosts
    PATIENTS ||--o{ APPOINTMENTS : books
    PROVIDERS ||--o{ APPOINTMENTS : serves
    APPOINTMENTS ||--o| ENCOUNTERS : "completes into"
    ENCOUNTERS ||--o{ PRESCRIPTIONS : issues
    ENCOUNTERS ||--o{ LAB_ORDERS : orders
    LAB_ORDERS ||--o| LAB_RESULTS : produces
```

Eight tables with real foreign keys. `patients` gains a `language` column on simulated day 4 (the schema-drift scenario).

### Analytical layers

| Layer                | Tables                                                                                                                                                                                            |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Silver (12)          | `patient`, `patient_identity_map`, `patient_version`, `appointment`, `appointment_status_history`, `provider`, `branch`, `encounter`, `prescription`, `lab_order`, `lab_result`, `diagnosis_code` |
| Gold, operations (6) | `dim_date`, `dim_branch`, `dim_provider`, `dim_patient` (SCD2), `fct_appointment`, `agg_branch_daily`                                                                                             |
| Gold, clinical (5)   | `fct_encounter`, `fct_prescription`, `fct_lab_result`, `agg_diagnosis_monthly`, `agg_lab_turnaround_weekly`                                                                                       |
| Semantic (5 views)   | `v_no_show_rate`, `v_avg_wait_minutes`, `v_utilization`, `v_lab_turnaround_hours`, `v_diagnosis_mix`                                                                                              |
| Ops (7)              | `dq_results`, `silver_reject`, `schema_drift_events`, `lineage`, `table_registry`, `standard_lint_results`, `bronze_files`                                                                        |

Every silver row carries lineage columns: `_cdc_change_id`, `_cdc_op`, `_source_changed_at`, `_is_deleted`, `_row_hash`, `_batch_id`. Column-level detail
is generated into `docs/data-model.md` by `python3 cdc.py docs`.

### Naming

One function builds every name from layer, environment and source, domain or subject (`config/standard.toml`):

| Object                   | Pattern                                            | Example                 |
| ------------------------ | -------------------------------------------------- | ----------------------- |
| Bucket                   | `clinic-<layer>-<env>`                             | `clinic-silver-dev`     |
| Bronze database          | `bronze_<env>_<source system>`                     | `bronze_dev_clinic_ops` |
| Silver database          | `silver_<env>_<domain>`                            | `silver_dev_clinical`   |
| Gold / semantic database | `gold_<env>_<subject>`, `semantic_<env>_<subject>` | `gold_dev_operations`   |
| Ops database             | `ops_<env>`                                        | `ops_dev`               |

---

## 9. Data quality and governance

### Quality gates

Results are written to `ops_<env>.dq_results`. A failed _block_ check stops the stage with exit code `2`; a _warn_ check is recorded and the run continues.

| ID           | Layer    | Check                                                                            | Severity |
| ------------ | -------- | -------------------------------------------------------------------------------- | -------- |
| B-01         | Bronze   | Rows extracted equal change-log rows in the window (deferred rows accounted for) | block    |
| B-02         | Bronze   | Event envelope is correctly typed (pandera)                                      | block    |
| B-03         | Bronze   | The same file content landed twice                                               | warn     |
| B-04         | Bronze   | More than one simulated day since the previous extract                           | warn     |
| B-05         | Bronze   | Unapproved new source column (schema drift)                                      | block    |
| S-01         | Silver   | Keys are unique                                                                  | block    |
| S-02         | Silver   | No row is behind its newest event (events applied in `change_id` order)          | block    |
| S-03         | Silver   | Every permanent reject is explained by the ledger (dev and test only)            | block    |
| S-04         | Silver   | No value outside accepted vocabularies or ranges                                 | block    |
| S-05         | Silver   | No held row is older than `grace_days`                                           | block    |
| S-06         | Silver   | Masked columns and notes contain no PII; canary values never appear              | block    |
| S-07         | Silver   | Registry entries are complete                                                    | block    |
| G-01         | Gold     | Gold appointment count equals silver                                             | block    |
| G-02         | Gold     | Rates, waits and utilization are within bounds                                   | block    |
| G-03         | Gold     | Latest finished date equals the latest simulated date                            | block    |
| G-04         | Gold     | Patient dimension has no overlapping versions and exactly one current row        | block    |
| G-05         | Gold     | Certification fields are complete                                                | block    |
| G-W01        | Gold     | A late change older than the restatement window was reported, not restated       | warn     |
| M-01         | Semantic | Each metric view equals its dictionary definition on a fixed sample              | block    |
| Q-01 to Q-08 | Serve    | Eight standing questions match answers computed from silver                      | block    |

### Standard lint (rules M1 to M10)

Stage 11 checks the ten repeatable mistakes of a medallion architecture against the registry, the live catalog, the access model, lineage and settings.

| Rule | Checks that                                                                                          |
| ---- | ---------------------------------------------------------------------------------------------------- |
| M1   | Bronze has a retention and disposition; nothing is left unprocessed past the alert threshold         |
| M2   | Bronze is organised by a declared source system                                                      |
| M3   | No source-system name appears in silver or gold; gold never reads bronze                             |
| M4   | Silver stays silver (no aggregates, facts or dimensions)                                             |
| M5   | Gold tables are certified                                                                            |
| M6   | Consumers cannot read bronze; analysts and business users cannot read silver                         |
| M7   | Every database name follows `layer_environment_name`                                                 |
| M8   | Every table has an owner and steward; the registry and the live catalog list exactly the same tables |
| M9   | Every PII column has a masking entry; lineage exists; contract changes reference a decision record   |
| M10  | Semantic views read only certified gold                                                              |

### Injected defects

The simulator injects these on purpose and records each in `qa.defect_ledger` (the pipeline never reads it; S-03 and S-06 use it in dev and test only).

| ID    | Defect                                                        | Handling                                                        | Detected by                  |
| ----- | ------------------------------------------------------------- | --------------------------------------------------------------- | ---------------------------- |
| A-D01 | Duplicate events and whole duplicate files                    | Collapsed on `(table, change_id, primary_key)`                  | silver duplicate count, B-03 |
| A-D02 | A batch lands in two files, second half first                 | Ordered by `change_id`                                          | S-02                         |
| A-D03 | Late updates to rows 10 to 14 days old                        | Restated inside the window; older ones reported                 | G-W01                        |
| A-D04 | Hard-deleted appointments                                     | Soft-deleted in silver, absent from gold                        | G-01                         |
| A-D05 | Day 4: a column is added to `patients`                        | Build blocks until approved                                     | B-05                         |
| A-D06 | A parent arrives a day after its children                     | Children held (R002), released on arrival                       | S-05                         |
| A-D07 | Impossible vitals (0 or over 300 bpm, pain 11)                | Rejected (R001), never reaches silver                           | S-03, S-04                   |
| A-D08 | Duplicate patient registrations                               | One `person_key` for both (typo-level variants are not matched) | identity map                 |
| A-D09 | `updated_at` clock skew                                       | Ordering uses `change_id`, never timestamps                     | S-02                         |
| A-D10 | Phone and e-mail hidden in clinical notes, plus canary values | Typed placeholders (`[PHONE]`, `[EMAIL]`, `[ID]`, `[CARD]`)     | S-06                         |

Reject reason codes: `R001` impossible value, `R002` orphan parent, `R003` time order, `R004` null required column, `R005` unknown code.

---

## 10. Design decisions

- **Order by `change_id`, never by timestamp.** Clocks skew; sequence numbers do not. Silver never applies an event that is not newer than the row it would replace.
- **Idempotence by three rules.** De-duplicate on `(table, change_id, primary_key)`; skip events not newer than the stored row; key history rows by `(key, change_id)`. Any stage can be re-run.
- **Silver is driven by unprocessed files, not by a change-id high-water mark.** A late parent carries old change ids; file tracking in `ops.bronze_files` handles it (defect A-D06).
- **Hold, release, reject.** A child whose parent is missing is held with a masked payload, released when the parent arrives, superseded by a newer event, or rejected after `grace_days`.
- **Masking at one boundary.** Raw PII exists only in bronze and the source. Silver and everything after it hold hashes, partial values, fake names and redacted notes. Hashes are deterministic, so joins still work.
- **Identity links are sticky.** Records are matched on a keyed hash of normalised name, birth date and phone; every observed version counts and links are never removed automatically.
- **Gold restates a window.** Facts are rebuilt for dates inside `lookback_days`; older partitions stay as stored and a late change there is reported (G-W01).
- **The patient dimension is rebuilt from events**, not from run-to-run snapshots, so it is replayable.
- **One table specification** (`src/schemas.py`) generates the Arrow schemas, PostgreSQL DDL, Glue definitions and the data-model page, so they cannot drift.
- **Fail closed.** `prod` refuses the dummy masking salt and a local endpoint; SQL identifiers are validated and values are always bound parameters.

---

## 11. Operations and recovery

| Situation                          | What to do                                                                                                                                                                               |
| ---------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| A stage printed `BLOCKED` (exit 2) | Read the message, fix the cause, run `python3 cdc.py run` again. It resumes the interrupted day                                                                                          |
| Schema drift (B-05)                | Review the new column, then `python3 cdc.py run --approve table.column`                                                                                                                  |
| Replay a day                       | `python3 cdc.py stage 05 --replay YYYY-MM-DD [--approve ...]`, then stages 06 to 08 for that day. Later days stay pending                                                                |
| Catch up after a replay            | `python3 cdc.py stage 05`, then `07`, `08`                                                                                                                                               |
| Start over                         | `python3 cdc.py reset` (or `reset --env test --yes`)                                                                                                                                     |
| Reset an extract watermark         | Overwrite the `extract#<table>` items in `watermarks_<env>` with an earlier `last_change_id` and `deferred_ids = []`, then run stage 04. Duplicates are collapsed; results are unchanged |
| Late data older than the window    | It is reported (G-W01), not restated. To restate deliberately, replay that day                                                                                                           |
| Save and restore                   | Stage 10 writes `.state/snapshots/<name>/`. Restore with `floci snapshot load <name>`, then `psql <dsn> -f .state/snapshots/<name>/oltp.sql` (and `olap.sql` for the warehouse)          |

Note: a replay clears silver before the drift gate runs, so when replaying a date at or after day 4 always pass `--approve patients.language`; otherwise silver stays empty
until you run it again with the approval.

---

## 12. Infrastructure (Terraform)

The `terraform/` folder defines one environment: S3 lake buckets (KMS, versioning, TLS-only policy, lifecycle), DynamoDB control tables
(point-in-time recovery, encryption), the Glue catalog (generated from `src/schemas.py`), IAM roles generated from `config/access_model.json`,
an ECR repository, an ECS cluster and a log group.

| Module    | Resources                                                                                                                                                            |
| --------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `storage` | One KMS key and one S3 bucket per layer (bronze, silver, gold, sandbox): versioning, public access blocked, TLS-only policy, lifecycle (archive expiry, sandbox TTL) |
| `control` | DynamoDB `pipeline_runs_<env>` and `watermarks_<env>` with point-in-time recovery and encryption                                                                     |
| `catalog` | Glue databases and tables, generated from `modules/catalog/tables.json`                                                                                              |
| `iam`     | Roles and policies generated from `config/access_model.json`; trust limited to named principals (wildcards are rejected)                                             |
| root      | Provider default tags, plus an ECR repository, an ECS cluster and a CloudWatch log group for container-based runs (the local workflow does not use them)             |

### Running Terraform

Run it through the project CLI from the repository root:

```bash
python3 cdc.py tf init
python3 cdc.py tf validate                 # fmt check + terraform validate
python3 cdc.py tf plan  --env dev          # Floci: emulator_endpoint = http://localhost:4566 (envs/dev.tfvars)
python3 cdc.py tf apply --env dev
python3 cdc.py tf output > .state/terraform_outputs.json
```

Or call Terraform directly:

```bash
terraform -chdir=terraform apply -var-file=envs/dev.tfvars
```

For real AWS use `envs/prod.tfvars` (empty `emulator_endpoint` = default credential chain) and pass your own principals:

```bash
terraform -chdir=terraform apply -var-file=envs/prod.tfvars -var 'trusted_principal_arns=["arn:aws:iam::123456789012:root"]'
```

Configure a remote `backend "s3"` for shared environments (see `versions.tf`) and commit `.terraform.lock.hcl`.

**Notes**

- `terraform/main.tf` reads `../config/access_model.json` (relative to this folder); the IAM module turns it into role policies. Run Terraform from the repository root through the CLI (or `terraform -chdir=terraform ...`).
- After changing a table spec in `src/schemas.py`, run `python3 cdc.py docs` so `modules/catalog/tables.json` stays in sync.
- A second `plan` straight after `apply` should report no changes.

| Local (Floci)                                        | Real AWS                                                                                                                                                     |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Trigger-based CDC and an extractor                   | A DMS task or Debezium delivering the same bronze envelope                                                                                                   |
| Stages as local Python processes started by `cdc.py` | The same stages as ECS/Fargate tasks or Glue Python shell behind Step Functions or Airflow (needs a container image, which this repository does not include) |
| PostgreSQL OLAP as serving engine                    | Athena or Redshift over the same gold (`serving_engine = "athena"`)                                                                                          |
| Dummy credentials and salt                           | Task or SSO credentials; masking salt from a secret manager                                                                                                  |

## To orchestrate, run one task per stage in the order of `cdc.py run` (03, 04, 05, 06, 07, 08, 09, then 11). Treat exit code `2` as "blocked, needs a person" and `1` as retryable.

## 13. Security

- No secrets in the repository: `.env.example` holds dummy values and `.env` is git-ignored. Secrets are `SecretStr` and never appear in logs or `repr`.
- `environment = "prod"` fails closed on the dummy masking salt and on a local emulator endpoint.
- SQL identifiers pass one validator; data values always travel as bound parameters.
- PII is masked at the bronze to silver boundary and verified with value-based detection and planted canary values; rejects store masked payloads only.
- Buckets are KMS-encrypted, versioned, TLS-only and public-access-blocked; IAM roles are generated from the declared access model with no wildcard trust.
- Compose binds every published port to `127.0.0.1`, and pgAdmin runs in single-user mode, so nothing is exposed beyond your machine. Treat the stack as development-only.

The bundled data is synthetic. Review the masking profile against your own regulations before using real data.

---

## 14. Project status and limitations

The pipeline has been run end to end for seven simulated days: all quality gates pass, the eight standing questions match, the lint reports zero violations, and replay and
catch-up leave the gates green. The Terraform code, Athena serving and Floci snapshots are provided but were not exercised in that run.

Known limitations

- There is no automated test suite in this repository; correctness is enforced at run time by the gates above and by the ground-truth ledger.
- Stages run as local processes. Running them on ECS or Fargate would need a Dockerfile and an image build step, which are not part of this repository.
- CDC assumes a single writer (trigger and a `change_id` watermark); with concurrent writers use WAL-based capture such as DMS or Debezium.
- Silver merges whole tables and S-02 re-reads processed bronze: comfortable up to the `demo` profile; use partition pruning and sampling beyond it.
- Identity matching is exact on normalised name, birth date and phone; typo-level duplicates are not matched.

Roadmap

- Automated test suite (unit tests for pure logic, integration tests comparing the pipeline with the defect ledger)
- Orchestrator example (Airflow DAG: one task per stage, retries on exit code 1, alert on exit code 2)
- Iceberg tables for gold; WAL-based CDC adapter; fuzzy identity matching with a review queue

---

## 15. Troubleshooting

| Symptom                                          | Likely cause                                                                | Fix                                                                                    |
| ------------------------------------------------ | --------------------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| `connection refused` on 4566, 5433 or 5434       | Containers are not running                                                  | `python3 cdc.py up`, then `python3 cdc.py check`                                       |
| `ModuleNotFoundError: No module named 'src'`     | A script was run directly                                                   | Run stages through `python3 cdc.py stage <id>`                                         |
| `externally-managed-environment` when installing | System Python protects its packages                                         | Create and activate a virtual environment first                                        |
| Run stops with `B-05 schema drift`               | The source added a column (by design on day 4)                              | `python3 cdc.py run --approve patients.language`                                       |
| After a replay, S-02 or G-03 fails               | The replay stopped at the drift gate, or later days have not been caught up | Replay with `--approve`, then `stage 05`, `07`, `08`                                   |
| `terraform plan` cannot find `access_model.json` | `terraform/main.tf` still points two levels up                              | Use `${path.module}/../config/access_model.json`                                       |
| `docs/` is missing                               | It is generated                                                             | `python3 cdc.py docs`, or run stage 11                                                 |
| Port already in use                              | Another service uses 4566, 5433, 5434 or 5050                               | Stop it, or change the published port in `docker-compose.yml` and the matching setting |

---

## 16. License and acknowledgements

Released under the [MIT License](LICENSE).

Built with [Floci](https://floci.io/aws), [IkiDataGenerator](https://github.com/ikidevz/IkiDataGenerator),
[Iki_PII_Masker](https://pypi.org/project/iki-pii-masker/), DuckDB, PyArrow, pandera, pydantic, Faker and Terraform.
