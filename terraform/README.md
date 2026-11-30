# Terraform — Learning Guide

Welcome! This README is written as **learning material**, not just a reference. Each section explains:

1. **What** the code creates
2. **Why** it exists (the problem it solves)
3. **How** the configuration works
4. **What happens if you change it**

---

## Part 1: The Big Picture

### What is this Terraform code?

This Terraform code provisions the **AWS-side infrastructure** for one environment of the Clinic CDC (Change Data Capture) Lakehouse. Think of it as building the foundation of a house before you move furniture in: you need walls, plumbing, electricity, and security before anyone can live there.

In this project, the "furniture" is the data pipeline that copies patient records from a source database into an S3 data lake. The Terraform code builds:

| Infrastructure Piece | Real-World Analogy |
|---------------------|-------------------|
| S3 Buckets | Warehouses where data is stored, organized by room |
| DynamoDB Tables | A logbook tracking who entered what and when |
| Glue Catalog | A library card index telling you what's in each warehouse |
| IAM Roles & Policies | ID badges controlling who can enter which room |
| ECR Repository | A secure vault for the pipeline's Docker image |
| ECS Cluster | The factory floor where the pipeline runs |
| CloudWatch Log Group | Security cameras recording what happened |

---

### Why Terraform instead of clicking in the AWS Console?

| Manual Console Clicking | Terraform (Infrastructure as Code) |
|------------------------|------------------------------------|
| Easy to forget a step | Every step is written in code |
| Hard to repeat exactly | Run the same code in dev, test, prod |
| No history of changes | Git tracks every infrastructure change |
| Easy to make typos | Code is validated before applying |
| "It works on my machine" | Same code, same result everywhere |

---

### The Two Deployment Modes

This Terraform can run against two different targets:

| Mode | `emulator_endpoint` | Use Case | Cost |
|------|--------------------|----------|------|
| **Local Emulator** | `http://localhost:4566` | Development & testing (Floci/LocalStack) | Free |
| **Real AWS** | `""` (empty) | Production & staging | You pay AWS |

**Why have both?** You don't want to pay real AWS money while you're learning or debugging. The emulator pretends to be AWS on your laptop. When you're confident the code works, you switch to real AWS for production.

---

## Part 2: The Medallion Architecture — Why Bronze / Silver / Gold / Sandbox?

The S3 buckets are organized into four layers. This is called the **Medallion Architecture**, a common pattern in data engineering.

### Why separate layers?

Imagine a hospital's patient records:
- **Bronze** = Raw, unedited admission forms exactly as they arrived
- **Silver** = Cleaned, deduplicated patient master records
- **Gold** = Aggregated reports (e.g., "average wait time per clinic")
- **Sandbox** = A safe place for analysts to experiment without breaking anything

### What each layer does:

| Layer | What it stores | Who uses it | Why it exists |
|-------|---------------|-------------|---------------|
| **Bronze** | Raw CDC events from source systems (JSON) | Pipeline itself | Immutable source of truth. If something goes wrong in Silver or Gold, you can replay from Bronze. |
| **Silver** | Cleaned, typed, deduplicated entities (Parquet) | Analytics, reporting | Data is easier to query and trust. PII is masked, types are correct. |
| **Gold** | Aggregated fact and dimension tables (Parquet) | Dashboards, executives | Pre-computed answers to common business questions. Fast to query. |
| **Sandbox** | Experimental, ad-hoc data | Data scientists, analysts | A playground. Data here can be deleted anytime without consequences. |

**Learning point:** Notice that Bronze uses JSON format (raw, flexible) while Silver/Gold use Parquet (compressed, typed, efficient for analytics). This is intentional — raw data stays flexible, processed data is optimized.



---

## Part 3: Why Each Resource Exists

This is the heart of the learning material. For every Terraform resource, we explain **why** it's configured the way it is.

---

### 3.1 S3 Buckets — `modules/storage/main.tf`

Four buckets are created: `clinic-bronze-<env>`, `clinic-silver-<env>`, `clinic-gold-<env>`, `clinic-sandbox-<env>`.

#### Why one bucket per layer?

If all layers shared one bucket, a mistake in a lifecycle policy could delete Gold data while trying to clean Bronze. Separate buckets = separate safety boundaries.

#### Resource-by-resource "why":

| Resource | Why it's configured this way |
|----------|------------------------------|
| **`aws_kms_key.layer`** (one per layer) | **Data encryption at rest.** Each layer has its own KMS key so you can rotate or revoke access to one layer without affecting others. Key rotation is enabled so old keys are periodically replaced (security best practice). |
| **`aws_s3_bucket.layer`** | The actual storage container. Named `clinic-<layer>-<env>` so the application code (`src/clinic/settings.py`) can find it using the same naming convention. |
| **`aws_s3_bucket_ownership_controls.layer`** | **`BucketOwnerEnforced`** disables ACLs (Access Control Lists). ACLs are an old, confusing way to share S3 objects. Modern AWS uses bucket policies and IAM instead. This eliminates a whole class of "accidentally made public" bugs. |
| **`aws_s3_bucket_public_access_block.layer`** | **Blocks ALL public access.** Even if someone later writes a bucket policy that says "public read," this block overrides it. Defense in depth: if you misconfigure one thing, another layer protects you. |
| **`aws_s3_bucket_versioning.layer`** | **Versioning enabled.** Every time you upload a file, S3 keeps the previous version. **Bronze is the system of record** — if you accidentally overwrite a file, you can restore the previous version. |
| **`aws_s3_bucket_server_side_encryption_configuration.layer`** | **SSE-KMS with bucket key.** Data is encrypted before it hits disk. The bucket key reduces KMS costs (fewer calls to the KMS service) while keeping encryption. |
| **`aws_s3_bucket_policy.tls_only`** | **Deny non-TLS.** This policy says: "If the request isn't using HTTPS (secure transport), deny it." Prevents data from being sent over unencrypted HTTP where it could be intercepted. |
| **`aws_s3_bucket_lifecycle_configuration.bronze`** | **Automatic cleanup.** Files older than `bronze_retention_days` (30 days) that have been moved to `_archive/` are automatically deleted. Noncurrent versions (old copies of files) are also cleaned up. This prevents infinite storage growth and controls costs. |
| **`aws_s3_bucket_lifecycle_configuration.sandbox`** | **Sandbox TTL.** All sandbox objects expire after `sandbox_ttl_days` (30 days). Sandbox is meant to be temporary — this rule enforces that automatically. |

**⚠️ Learning Exercise:** Try removing `aws_s3_bucket_public_access_block.layer` from the code and run `terraform plan`. You'll see Terraform warn that the bucket could become public. This is why defense-in-depth matters.

---


---

## Part 3 (continued): DynamoDB, Glue, IAM, Top-Level Resources

---

### 3.2 DynamoDB Control Tables — `modules/control/main.tf`

Two tables: `pipeline_runs_<env>` and `watermarks_<env>`.

#### Why DynamoDB for control tables?

The pipeline needs to track state:
- **Which pipeline runs happened?** (`pipeline_runs`) — for auditing and debugging
- **Where did we stop last time?** (`watermarks`) — so the pipeline doesn't reprocess everything from scratch

DynamoDB is chosen because:
- It's **serverless** (no servers to manage)
- **Pay-per-request** billing (you only pay when you read/write)
- **Point-in-time recovery** (can restore to any point in the last 35 days if data is corrupted)
- **Fast and scalable** for high-volume tracking

| Table | Hash Key | Why this key? |
|-------|----------|---------------|
| `pipeline_runs` | `run_id` | Each pipeline execution gets a unique ID. You look up a run by its ID. |
| `watermarks` | `source_table` | The pipeline tracks "last processed position" per source table (e.g., "patients table processed up to change_id 5000"). |

**Encryption & PITR:** Both tables have encryption at rest and point-in-time recovery. If someone accidentally deletes a watermark, you can recover it.

**Learning point:** Notice these are NOT used for storing patient data — they're control/metadata tables. Patient data lives in S3; DynamoDB tracks the pipeline's progress.

---

### 3.3 Glue Data Catalog — `modules/catalog/main.tf`

Creates Glue databases and external tables from `modules/catalog/tables.json`.

#### Why a Glue Catalog?

S3 is just a pile of files. Without a catalog, you'd need to know:
- Which bucket contains what
- What format each file is in
- What columns exist

The Glue Catalog is like a **library card index**: it tells Athena, Spark, and other tools "this data is at this S3 location, in Parquet format, with these columns."

#### Why external tables?

Glue tables here are `EXTERNAL_TABLE`, meaning:
- Glue only stores the **metadata** (schema, location, format)
- The actual data stays in S3
- If you delete the Glue table, the S3 data is safe
- If you delete the S3 data, Glue still knows the schema (but queries fail)

#### Why generated from `src/schemas.py`?

The file `modules/catalog/tables.json` is generated from `src/schemas.py` by running `python3 cli.py docs`. **This is a single source of truth.**

**Why this matters:** If you change a table schema in Python code, you regenerate `tables.json`, then run Terraform, and the Glue catalog updates automatically. The schema can't drift between your Python code and your data catalog.

| Resource | Why |
|----------|-----|
| `aws_glue_catalog_database.db` | Groups related tables. Named `<layer>_<env>_<scope>` (e.g., `bronze_dev_clinic_ops`). |
| `aws_glue_catalog_table.table` | Defines columns, partition keys, SerDe (how to read the file), and S3 location. |

**Governance parameters** (stored on each table): `owner_role`, `steward`, `contains_pii`, `grain`. These aren't used by Glue itself — they're metadata for data governance tools and auditors.

**Learning point:** The SerDe (Serializer/Deserializer) tells Glue how to read the file. Parquet uses `ParquetHiveSerDe`; JSON uses `JsonSerDe`. Using the wrong SerDe means queries return garbled data.

---

### 3.4 IAM Roles & Policies — `modules/iam/main.tf`

Creates IAM roles and policies from `config/access_model.json`.

#### Why IAM roles instead of users?

In AWS, you should rarely give permanent credentials to people. Instead:
- A person assumes a **role** (gets temporary credentials)
- The role has specific permissions
- Credentials expire after 1 hour

This follows the principle of **least privilege** and **short-lived credentials**.

#### Why `config/access_model.json`?

This JSON file is read by BOTH Terraform AND a lint rule (M6). **Same file, two purposes.**

| Purpose | How it's used |
|---------|---------------|
| Terraform | Creates IAM roles with the permissions declared in the JSON |
| Lint rule M6 | Checks that your Python code doesn't access buckets it shouldn't |

**This prevents drift:** If you declare in JSON that `analyst` can only read Gold, Terraform creates that role, and the lint rule catches any Python code that tries to let analysts write to Bronze.

#### Access levels explained:

| Level | What it means | S3 Actions |
|-------|--------------|------------|
| `none` | No access | None |
| `read` | Can look, not touch | `GetObject`, `ListBucket` |
| `read_write` | Can read and modify | `GetObject`, `ListBucket`, `PutObject`, `DeleteObject` |
| `admin` | Full control | `s3:*` (everything) |
| `own` | Like read_write, but implies ownership | Same as read_write |
| `approved_tools` | Can only access via specific tools | No direct S3 statements (tool-mediated) |

**Why `approved_tools` exists:** A business user shouldn't have direct S3 access (they might accidentally delete files). Instead, they access data through approved tools (like a BI dashboard) that manage access safely.

**Wildcard protection:** The variable `trusted_principal_arns` rejects `*`. You can't accidentally allow "anyone in the world" to assume your roles.

---

### 3.5 Top-Level Resources — `main.tf`

These resources aren't in modules because they're singleton (one per environment):

| Resource | Why it exists |
|----------|---------------|
| **`aws_ecr_repository.pipeline`** | Stores the Docker image for the pipeline. Immutable tags mean each image is tagged with a Git commit ID and can never be overwritten (audit trail). Scan-on-push checks for security vulnerabilities. |
| **`aws_cloudwatch_log_group.pipeline`** | Centralized logs for the pipeline. 14-day retention keeps logs long enough to debug issues but not forever (cost control). |
| **`aws_ecs_cluster.pipeline`** | The cluster where pipeline containers run. Container Insights gives you monitoring (CPU, memory, network) so you can see if the pipeline is overloaded. |

---

## Part 4: Configuration Deep Dive

### `versions.tf` — Provider & Version Lock

- **Requires Terraform `>= 1.6`** — Sets a minimum version so everyone uses the same language features.
- **AWS provider `~> 5.60`** — The `~>` means "compatible with" — it allows 5.60.x but not 6.0.0. This prevents breaking changes from surprise upgrades.
- **Remote S3 backend** — Commented out template for shared/prod environments. Stores state in S3 with DynamoDB locking so two people can't apply at the same time.

**Why version locking matters:** If a teammate upgrades Terraform and the AWS provider changes behavior, your infrastructure could change unexpectedly. Pinning versions prevents this.

---

### `variables.tf` — Why each variable exists

| Variable | Why you need it | What happens if you change it |
|----------|----------------|------------------------------|
| `environment` | Suffix on every resource name. Lets you run dev, test, prod in the same AWS account without name collisions. | Changing it creates entirely new resources (e.g., `clinic-bronze-dev` → `clinic-bronze-test`). Old resources are not deleted automatically. |
| `aws_region` | Which AWS region to deploy to. | Changing it moves infrastructure to a different geographic region. |
| `emulator_endpoint` | Points Terraform at the local emulator or real AWS. | Empty string = real AWS. Any other value = emulator. |
| `trusted_principal_arns` | Who is allowed to assume the IAM roles. | Determines which users/roles can access the pipeline. |
| `bronze_retention_days` | How long to keep noncurrent versions in Bronze. | Must be ≥ 14 days because the pipeline needs 14 days to restate (reprocess) data if needed. |
| `archive_expiry_days` | How long before archived Bronze files are deleted. | Longer = more storage cost. Shorter = less ability to recover old data. |
| `sandbox_ttl_days` | How long before Sandbox objects auto-delete. | Sandbox is temporary; this enforces cleanup automatically. |

**Why validations matter:** Terraform validates variables BEFORE creating resources. For example, if you try `bronze_retention_days = 7`, Terraform rejects it immediately because 7 < 14 (the restatement window). This prevents misconfiguration before it happens.

---

### `envs/dev.tfvars` vs `envs/prod.tfvars`

```hcl
# dev.tfvars
environment       = "dev"
emulator_endpoint = "http://localhost:4566"

# prod.tfvars
environment       = "prod"
emulator_endpoint = ""
```

**Why separate files?** Different environments have different needs:
- Dev: Fast, free, uses emulator, no real credentials needed
- Prod: Real AWS, real credentials, real money, needs tighter security

**Why pass `trusted_principal_arns` on the command line for prod?** Because it contains your real AWS account ARN. You don't want to hardcode that in a file that gets committed to Git.











---

## Part 5: How to Run (and why each step)

```bash
python3 cli.py tf init        # Downloads providers, sets up working directory
python3 cli.py tf validate    # Checks code is syntactically valid (no resources created)
python3 cli.py tf plan --env dev   # Shows what WILL change (dry run, safe)
python3 cli.py tf apply --env dev  # Actually creates/changes resources
python3 cli.py tf output > .state/terraform_outputs.json  # Saves outputs for other scripts
```

#### Why `validate` before `plan`?

`validate` checks that your code makes sense (e.g., variable types match). `plan` actually talks to AWS (or the emulator) to see what exists. `validate` is faster and doesn't need credentials.

#### Why `plan` before `apply`?

`plan` is a **dry run**. It tells you:
- What will be created (+)
- What will be changed (~)
- What will be destroyed (-)

If `plan` shows something you didn't expect, you can cancel before `apply` makes changes.

#### Why `terraform output`?

Other scripts (like `scripts/00_build_image.py`) need to know the ECR repository URL and bucket names. `terraform output` gives them that information in a machine-readable format.




     






---

## Part 6: Security Guardrails — Why Each One Exists

This project takes security seriously. Here's every guardrail and why:

| Guardrail | Where | Why |
|-----------|-------|-----|
| Wildcard `*` rejected in `trusted_principal_arns` | `variables.tf` | Prevents allowing "anyone" to assume your roles |
| `BucketOwnerEnforced` | `storage/main.tf` | Disables old ACL system; prevents "public read" ACL mistakes |
| `PublicAccessBlock` (all 4 flags) | `storage/main.tf` | Overrides any bucket policy that tries to make data public |
| TLS-only bucket policy | `storage/main.tf` | Blocks unencrypted HTTP; forces HTTPS |
| SSE-KMS encryption | `storage/main.tf` | Encrypts data at rest |
| Versioning | `storage/main.tf` | Protects against accidental overwrites/deletions |
| Point-in-time recovery | `control/main.tf` | Can recover DynamoDB data from accidental deletion |
| 1-hour max session on IAM roles | `iam/main.tf` | Credentials expire quickly; stolen credentials are less useful |
| No wildcard S3 actions in generated policies | `iam/main.tf` | Only specific actions granted (`GetObject`, not `s3:*`) |

**Learning point:** Security is layered. If you forget one guardrail, another catches the mistake. This is called **defense in depth**.


---

## Part 7: Outputs — Why They Matter

`outputs.tf` exports values that other parts of the system need:

| Output | Used by | Why |
|--------|---------|-----|
| `bucket_names` | Pipeline code | Needs to know which S3 bucket to write to for each layer |
| `glue_databases` | Query tools | Athena/Spark need to know which databases exist |
| `ecr_repository_url` | `scripts/00_build_image.py` | Needs to know where to push the Docker image |
| `role_arns` | Other AWS services | Other services may need to assume these roles |

**Without outputs,** you'd have to hardcode these values everywhere, which breaks when you change environment names or recreate resources.

---

## Part 8: End-to-End Data Flow

Here's how data moves through the infrastructure Terraform creates:

```
┌─────────────────┐
│ Source Database │ (e.g., PostgreSQL with patient records)
└────────┬────────┘
         │ CDC (Change Data Capture)
         ▼
┌─────────────────┐      ┌──────────────────┐
│   S3 Bronze     │◀─────┤   Pipeline       │
│  (raw JSON)     │      │  (ECS Container) │
└────────┬────────┘      └──────────────────┘
         │ transformed
         ▼
┌─────────────────┐      ┌──────────────────┐
│   S3 Silver     │◀─────┤   Glue Catalog   │
│ (clean Parquet) │      │ (table schemas)  │
└────────┬────────┘      └──────────────────┘
         │ aggregated     └──────────────────┘
         ▼
┌─────────────────┐      ┌──────────────────┐
│   S3 Gold       │◀─────┤   Athena / BI    │
│  (reports)      │      │   queries Gold   │
└─────────────────┘      └──────────────────┘
```

**Where Terraform fits:** It creates ALL the boxes above except the Source Database and the BI tool. It creates the buckets, the catalog, the cluster, the IAM roles, the ECR repo, and the log group.

---

## Part 9: Common Scenarios & What to Change

### Scenario: Add a new layer (e.g., "platinum")

1. Add `"platinum"` to `local.layers` in `main.tf`
2. Add `"platinum"` to the layers list in `config/access_model.json`
3. Run `python3 cli.py tf plan` to see what changes

**Why:** Terraform uses `for_each` over the layers list, so adding one entry automatically creates a new bucket, KMS key, and lifecycle rules.

### Scenario: Change who can access Gold

1. Edit `config/access_model.json`
2. Run `python3 cli.py docs` (if table specs changed)
3. Run `python3 cli.py tf apply`

**Why:** The IAM module reads the JSON directly. No Terraform code changes needed — just update the access model.

### Scenario: Switch from emulator to real AWS

1. Use `envs/prod.tfvars`
2. Pass your real `trusted_principal_arns`
3. Make sure your AWS credentials are configured (`~/.aws/credentials`)

**Why:** The `emulator_endpoint` variable controls where Terraform sends API calls. Empty string = real AWS default credential chain.

---

## Part 10: Suggested Learning Exercises

If you're new to Terraform, try these in order:

1. **Read `terraform plan` output:** Run `python3 cli.py tf plan --env dev` and try to match each `+`, `~`, `-` to a resource in the code.

2. **Change a variable:** Edit `variables.tf` to change `bronze_retention_days` from 30 to 45. Run `terraform plan` and see what changes (lifecycle rules will update).

3. **Add a role:** Add a new role to `config/access_model.json`, run `terraform plan`, and see a new IAM role appear in the plan.

4. **Destroy and recreate:** Run `terraform destroy` (in dev only!) then `terraform apply` to see everything recreated from scratch.

5. **Break something on purpose:** Remove `aws_s3_bucket_public_access_block.layer` from `storage/main.tf` and run `terraform plan`. Notice the warning.

---

## Part 11: File Quick Reference

| File | What it does | Edit when you want to... |
|------|-------------|--------------------------|
| `main.tf` | Entry point; calls all modules | Add/remove modules or change local values |
| `versions.tf` | Terraform & AWS provider versions | Upgrade provider version or configure remote backend |
| `variables.tf` | Input variables with validation | Add a new configurable setting |
| `outputs.tf` | Exported values | Share a new value with other scripts |
| `envs/dev.tfvars` | Dev environment values | Change dev-specific settings |
| `envs/prod.tfvars` | Prod environment values | Change prod-specific settings |
| `modules/storage/main.tf` | S3 buckets + security | Change bucket encryption, versioning, lifecycle |
| `modules/control/main.tf` | DynamoDB tables | Change table names or billing mode |
| `modules/catalog/main.tf` | Glue databases & tables | Change SerDe formats or table parameters |
| `modules/catalog/tables.json` | Table definitions (generated) | Regenerate via `python3 cli.py docs` after schema changes |
| `modules/iam/main.tf` | IAM roles & policies | Change role naming or session duration |
| `config/access_model.json` | Access model (single source of truth) | Change who can access what |

---

**Remember:** Infrastructure as Code means your infrastructure is versioned, tested, and repeatable. Treat this Terraform code with the same care as your application code — review changes, run `plan` before `apply`, and keep the access model in sync.