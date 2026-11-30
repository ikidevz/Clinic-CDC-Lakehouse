-- Trigger-based change data capture. In real AWS a DMS task (or Debezium) replaces this; the bronze envelope is unchanged.
CREATE TABLE cdc.change_log (
  change_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  table_name text NOT NULL,
  op char(1) NOT NULL CHECK (op IN ('I','U','D')),
  pk_value text NOT NULL,
  before_image jsonb,
  after_image jsonb,
  changed_at timestamp NOT NULL
);

-- changed_at is the database transaction time. The workload simulator pins it to the simulated business clock
-- with set_config('clinic.sim_now', ..., true); without it the real transaction time is used.
CREATE FUNCTION cdc.log_change() RETURNS trigger LANGUAGE plpgsql AS $fn$
DECLARE
  pk text := TG_ARGV[0];
  ts timestamp := COALESCE(NULLIF(current_setting('clinic.sim_now', true), '')::timestamp, now() AT TIME ZONE 'utc');
BEGIN
  IF TG_OP = 'INSERT' THEN
    INSERT INTO cdc.change_log (table_name, op, pk_value, before_image, after_image, changed_at)
    VALUES (TG_TABLE_NAME, 'I', to_jsonb(NEW) ->> pk, NULL, to_jsonb(NEW), ts);
    RETURN NEW;
  ELSIF TG_OP = 'UPDATE' THEN
    IF to_jsonb(OLD) = to_jsonb(NEW) THEN RETURN NEW; END IF;
    INSERT INTO cdc.change_log (table_name, op, pk_value, before_image, after_image, changed_at)
    VALUES (TG_TABLE_NAME, 'U', to_jsonb(NEW) ->> pk, to_jsonb(OLD), to_jsonb(NEW), ts);
    RETURN NEW;
  ELSE
    INSERT INTO cdc.change_log (table_name, op, pk_value, before_image, after_image, changed_at)
    VALUES (TG_TABLE_NAME, 'D', to_jsonb(OLD) ->> pk, to_jsonb(OLD), NULL, ts);
    RETURN OLD;
  END IF;
END;
$fn$;

DO $do$
DECLARE r record;
BEGIN
  FOR r IN SELECT * FROM (VALUES
      ('branches','branch_id'), ('providers','provider_id'), ('patients','patient_id'),
      ('appointments','appointment_id'), ('encounters','encounter_id'), ('prescriptions','prescription_id'),
      ('lab_orders','lab_order_id'), ('lab_results','lab_result_id')) AS v(t, pk)
  LOOP
    EXECUTE format('CREATE TRIGGER trg_cdc_%1$s AFTER INSERT OR UPDATE OR DELETE ON clinic_ops.%1$I '
                   'FOR EACH ROW EXECUTE FUNCTION cdc.log_change(%2$L)', r.t, r.pk);
  END LOOP;
END
$do$;
