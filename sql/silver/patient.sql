SELECT CAST(json_extract_string(row_json, '$.patient_id') AS BIGINT) AS patient_id, json_extract_string(row_json, '$.first_name') AS first_name, json_extract_string(row_json, '$.last_name') AS last_name,
       CAST(json_extract_string(row_json, '$.birth_date') AS DATE) AS birth_date, json_extract_string(row_json, '$.sex') AS sex_raw, json_extract_string(row_json, '$.phone') AS phone,
       json_extract_string(row_json, '$.email_address') AS email_address, json_extract_string(row_json, '$.street_address') AS street_address, json_extract_string(row_json, '$.city') AS city,
       json_extract_string(row_json, '$.postal_code') AS postal_code, json_extract_string(row_json, '$.national_id') AS national_id, json_extract_string(row_json, '$.blood_type') AS blood_type,
       json_extract_string(row_json, '$.insurance_plan') AS insurance_plan, CAST(json_extract_string(row_json, '$.registered_on') AS DATE) AS registered_on,
       json_extract_string(row_json, '$.language') AS language,
       CAST(json_extract_string(row_json, '$.created_at') AS TIMESTAMP) AS created_at, CAST(json_extract_string(row_json, '$.updated_at') AS TIMESTAMP) AS updated_at,
       change_id AS _cdc_change_id, op AS _cdc_op, changed_at AS _source_changed_at, is_deleted AS _is_deleted
FROM latest
