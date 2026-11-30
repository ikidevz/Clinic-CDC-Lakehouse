SELECT CAST(json_extract_string(row_json, '$.prescription_id') AS BIGINT) AS prescription_id, CAST(json_extract_string(row_json, '$.encounter_id') AS BIGINT) AS encounter_id,
       json_extract_string(row_json, '$.drug_name_generic') AS drug_name_generic, json_extract_string(row_json, '$.drug_name_brand') AS drug_name_brand,
       json_extract_string(row_json, '$.dosage') AS dosage_text, json_extract_string(row_json, '$.pharmacy_name') AS pharmacy_name, json_extract_string(row_json, '$.ndc_code') AS ndc_code,
       CAST(json_extract_string(row_json, '$.issued_at') AS TIMESTAMP) AS issued_at, json_extract_string(row_json, '$.status') AS status,
       CAST(json_extract_string(row_json, '$.created_at') AS TIMESTAMP) AS created_at, CAST(json_extract_string(row_json, '$.updated_at') AS TIMESTAMP) AS updated_at,
       change_id AS _cdc_change_id, op AS _cdc_op, changed_at AS _source_changed_at, is_deleted AS _is_deleted
FROM latest
