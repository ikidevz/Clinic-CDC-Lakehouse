SELECT CAST(json_extract_string(row_json, '$.lab_order_id') AS BIGINT) AS lab_order_id, CAST(json_extract_string(row_json, '$.encounter_id') AS BIGINT) AS encounter_id,
       json_extract_string(row_json, '$.lab_test') AS lab_test, json_extract_string(row_json, '$.lab_test_type') AS lab_test_type,
       CAST(json_extract_string(row_json, '$.ordered_at') AS TIMESTAMP) AS ordered_at, json_extract_string(row_json, '$.status') AS status,
       CAST(json_extract_string(row_json, '$.created_at') AS TIMESTAMP) AS created_at, CAST(json_extract_string(row_json, '$.updated_at') AS TIMESTAMP) AS updated_at,
       change_id AS _cdc_change_id, op AS _cdc_op, changed_at AS _source_changed_at, is_deleted AS _is_deleted
FROM latest
