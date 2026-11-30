SELECT CAST(json_extract_string(row_json, '$.appointment_id') AS BIGINT) AS appointment_id, CAST(json_extract_string(row_json, '$.patient_id') AS BIGINT) AS patient_id,
       CAST(json_extract_string(row_json, '$.provider_id') AS BIGINT) AS provider_id, CAST(json_extract_string(row_json, '$.branch_id') AS BIGINT) AS branch_id,
       CAST(json_extract_string(row_json, '$.scheduled_at') AS TIMESTAMP) AS scheduled_at,
       CAST(CAST(json_extract_string(row_json, '$.scheduled_at') AS TIMESTAMP) AS DATE) AS scheduled_date,
       json_extract_string(row_json, '$.status') AS status_raw, json_extract_string(row_json, '$.triage_level') AS triage_raw, json_extract_string(row_json, '$.reason') AS reason,
       CAST(json_extract_string(row_json, '$.checked_in_at') AS TIMESTAMP) AS checked_in_at,
       CAST(json_extract_string(row_json, '$.created_at') AS TIMESTAMP) AS created_at, CAST(json_extract_string(row_json, '$.updated_at') AS TIMESTAMP) AS updated_at,
       change_id AS _cdc_change_id, op AS _cdc_op, changed_at AS _source_changed_at, is_deleted AS _is_deleted
FROM latest
