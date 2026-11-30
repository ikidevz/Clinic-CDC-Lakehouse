-- ops_<env>: data-quality results, rejects, drift events, lineage, registry, lint results, bronze file ledger.
-- Lives in the OLAP PostgreSQL (ADR-005). All objects are created idempotently.
CREATE SCHEMA IF NOT EXISTS $ops;

CREATE TABLE IF NOT EXISTS $ops.dq_results (
  run_id text NOT NULL, check_id text NOT NULL, layer text NOT NULL, table_name text NOT NULL,
  severity text NOT NULL, status text NOT NULL, observed text, threshold text,
  checked_at timestamp NOT NULL DEFAULT (now() AT TIME ZONE 'utc'), sim_day integer
);

CREATE TABLE IF NOT EXISTS $ops.silver_reject (
  reject_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source_table text NOT NULL, primary_key text NOT NULL, change_id bigint NOT NULL,
  reason_code text NOT NULL,
  status text NOT NULL CHECK (status IN ('held','released','rejected','superseded')),
  first_seen_batch text NOT NULL, last_seen_batch text NOT NULL, payload jsonb,
  UNIQUE (source_table, primary_key, change_id, reason_code)
);

CREATE TABLE IF NOT EXISTS $ops.schema_drift_events (
  event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  table_name text NOT NULL, column_name text NOT NULL, kind text NOT NULL,
  first_seen_change_id bigint, decision text NOT NULL, approved_by text, decided_at timestamp,
  UNIQUE (table_name, column_name)
);

CREATE TABLE IF NOT EXISTS $ops.lineage (
  run_id text NOT NULL, script text NOT NULL, output_table text NOT NULL, input_tables jsonb NOT NULL,
  rows_out bigint, finished_at timestamp NOT NULL DEFAULT (now() AT TIME ZONE 'utc')
);

CREATE TABLE IF NOT EXISTS $ops.table_registry (
  layer text NOT NULL, schema_name text NOT NULL, table_name text NOT NULL, kind text NOT NULL,
  owner_role text, steward text, grain text, description text, contains_pii boolean,
  certification text, caveats text, freshness_sla_hours integer, consumers text, retention_days integer,
  contract_version integer, PRIMARY KEY (schema_name, table_name)
);

CREATE TABLE IF NOT EXISTS $ops.standard_lint_results (
  run_id text NOT NULL, rule_id text NOT NULL, status text NOT NULL, violation_count integer NOT NULL,
  details jsonb, checked_at timestamp NOT NULL DEFAULT (now() AT TIME ZONE 'utc')
);

-- Not in the blueprint's table list: needed for B-03 (same file twice), unprocessed-file alerts (M1) and
-- incremental silver (files, not change_ids, drive what is new; see ADR-007).
CREATE TABLE IF NOT EXISTS $ops.bronze_files (
  file_key text NOT NULL, bucket text NOT NULL, source_system text NOT NULL, source_table text NOT NULL,
  batch_id text NOT NULL, batch_day integer NOT NULL, rows integer NOT NULL, checksum text NOT NULL,
  is_snapshot boolean NOT NULL DEFAULT false, landed_at timestamp NOT NULL,
  status text NOT NULL DEFAULT 'landed' CHECK (status IN ('landed','processed','archived')),
  processed_batch text, processed_at timestamp,
  PRIMARY KEY (bucket, file_key)
);
