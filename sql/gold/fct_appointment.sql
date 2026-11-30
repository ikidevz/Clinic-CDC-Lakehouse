-- Grain: one row per appointment. Patient attributes are the version valid at the scheduled time.
WITH base AS (
  SELECT a.*, e.encounter_id, e.started_at, e.ended_at, e.duration_minutes
  FROM silver_appointment a LEFT JOIN (SELECT * FROM silver_encounter WHERE NOT _is_deleted) e USING (appointment_id)
  WHERE NOT a._is_deleted
), keyed AS (
  SELECT b.*, COALESCE(p.patient_key, f.patient_key) AS patient_key
  FROM base b
  LEFT JOIN dim_patient p ON p.patient_id = b.patient_id AND b.scheduled_at >= p.valid_from
                          AND (p.valid_to IS NULL OR b.scheduled_at < p.valid_to)
  LEFT JOIN (SELECT patient_id, min_by(patient_key, valid_from) AS patient_key FROM dim_patient GROUP BY patient_id) f
         ON f.patient_id = b.patient_id
)
SELECT appointment_id, patient_key,
       CAST((hash('provider|' || provider_id) >> 1) AS BIGINT) AS provider_key,
       CAST((hash('branch|' || branch_id) >> 1) AS BIGINT) AS branch_key,
       CAST(strftime(scheduled_date, '%Y%m%d') AS INTEGER) AS scheduled_date_key,
       scheduled_at, created_at, checked_in_at, started_at, ended_at AS completed_at,
       CASE WHEN encounter_id IS NOT NULL THEN 'completed' WHEN status = 'no_show' THEN 'no_show' ELSE 'open' END AS outcome,
       CAST(round(date_diff('minute', created_at, scheduled_at) / 1440.0, 2) AS DECIMAL(6,2)) AS lead_time_days,
       CASE WHEN checked_in_at IS NOT NULL AND started_at IS NOT NULL THEN CAST(date_diff('minute', checked_in_at, started_at) AS INTEGER) END AS wait_minutes,
       duration_minutes, (encounter_id IS NULL AND status = 'no_show') AS is_no_show, scheduled_date
FROM keyed
