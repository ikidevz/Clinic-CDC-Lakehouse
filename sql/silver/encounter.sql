-- Vitals arrive as text ('72 bpm', '120/80') and are parsed here; range rules run afterwards (R001).
SELECT CAST(json_extract_string(row_json, '$.encounter_id') AS BIGINT) AS encounter_id, CAST(json_extract_string(row_json, '$.appointment_id') AS BIGINT) AS appointment_id,
       CAST(json_extract_string(row_json, '$.patient_id') AS BIGINT) AS patient_id, CAST(json_extract_string(row_json, '$.provider_id') AS BIGINT) AS provider_id,
       CAST(json_extract_string(row_json, '$.started_at') AS TIMESTAMP) AS started_at, CAST(json_extract_string(row_json, '$.ended_at') AS TIMESTAMP) AS ended_at,
       CAST(CAST(json_extract_string(row_json, '$.started_at') AS TIMESTAMP) AS DATE) AS started_date,
       CAST(date_diff('minute', CAST(json_extract_string(row_json, '$.started_at') AS TIMESTAMP), CAST(json_extract_string(row_json, '$.ended_at') AS TIMESTAMP)) AS INTEGER) AS duration_minutes,
       json_extract_string(row_json, '$.diagnosis_code') AS diagnosis_code, json_extract_string(row_json, '$.diagnosis_desc') AS diagnosis_desc,
       upper(left(json_extract_string(row_json, '$.diagnosis_code'), 1)) AS diagnosis_chapter,
       CAST(json_extract_string(row_json, '$.pain_level') AS INTEGER) AS pain_level,
       json_extract_string(row_json, '$.heart_rate') AS heart_rate_raw, json_extract_string(row_json, '$.blood_pressure') AS blood_pressure_raw,
       TRY_CAST(regexp_extract(json_extract_string(row_json, '$.heart_rate'), '^\s*(-?[0-9]+)', 1) AS INTEGER) AS heart_rate_bpm,
       TRY_CAST(regexp_extract(json_extract_string(row_json, '$.blood_pressure'), '^\s*([0-9]+)\s*/\s*[0-9]+', 1) AS INTEGER) AS systolic_mmhg,
       TRY_CAST(regexp_extract(json_extract_string(row_json, '$.blood_pressure'), '^\s*[0-9]+\s*/\s*([0-9]+)', 1) AS INTEGER) AS diastolic_mmhg,
       json_extract_string(row_json, '$.clinical_note') AS clinical_note,
       CAST(json_extract_string(row_json, '$.created_at') AS TIMESTAMP) AS created_at, CAST(json_extract_string(row_json, '$.updated_at') AS TIMESTAMP) AS updated_at,
       change_id AS _cdc_change_id, op AS _cdc_op, changed_at AS _source_changed_at, is_deleted AS _is_deleted
FROM latest
