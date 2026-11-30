SELECT CAST(json_extract_string(row_json, '$.lab_result_id') AS BIGINT) AS lab_result_id, CAST(json_extract_string(row_json, '$.lab_order_id') AS BIGINT) AS lab_order_id,
       json_extract_string(row_json, '$.result_value') AS result_value, CAST(json_extract_string(row_json, '$.abnormal_flag') AS BOOLEAN) AS abnormal_flag,
       CAST(json_extract_string(row_json, '$.resulted_at') AS TIMESTAMP) AS resulted_at,
       CAST(json_extract_string(row_json, '$.created_at') AS TIMESTAMP) AS created_at, CAST(json_extract_string(row_json, '$.updated_at') AS TIMESTAMP) AS updated_at,
       change_id AS _cdc_change_id, op AS _cdc_op, changed_at AS _source_changed_at, is_deleted AS _is_deleted
FROM latest
