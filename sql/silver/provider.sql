SELECT CAST(json_extract_string(row_json, '$.provider_id') AS BIGINT) AS provider_id, CAST(json_extract_string(row_json, '$.branch_id') AS BIGINT) AS branch_id,
       json_extract_string(row_json, '$.full_name') AS full_name, json_extract_string(row_json, '$.medical_specialty') AS medical_specialty, json_extract_string(row_json, '$.license_code') AS license_code,
       CAST(json_extract_string(row_json, '$.hired_on') AS DATE) AS hired_on, json_extract_string(row_json, '$.status') AS status,
       CAST(json_extract_string(row_json, '$.created_at') AS TIMESTAMP) AS created_at, CAST(json_extract_string(row_json, '$.updated_at') AS TIMESTAMP) AS updated_at,
       change_id AS _cdc_change_id, op AS _cdc_op, changed_at AS _source_changed_at, is_deleted AS _is_deleted
FROM latest
