-- Input view: latest (one row per primary key: the last event by change_id; deletes carry the before-image).
SELECT CAST(json_extract_string(row_json, '$.branch_id') AS BIGINT) AS branch_id, json_extract_string(row_json, '$.branch_name') AS branch_name, json_extract_string(row_json, '$.city') AS city,
       json_extract_string(row_json, '$.region') AS region, json_extract_string(row_json, '$.facility_type') AS facility_type, CAST(json_extract_string(row_json, '$.opened_on') AS DATE) AS opened_on,
       CAST(json_extract_string(row_json, '$.is_active') AS BOOLEAN) AS is_active, CAST(json_extract_string(row_json, '$.created_at') AS TIMESTAMP) AS created_at,
       CAST(json_extract_string(row_json, '$.updated_at') AS TIMESTAMP) AS updated_at,
       change_id AS _cdc_change_id, op AS _cdc_op, changed_at AS _source_changed_at, is_deleted AS _is_deleted
FROM latest
