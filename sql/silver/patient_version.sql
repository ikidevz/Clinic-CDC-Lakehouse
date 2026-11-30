-- One row per change event of a patient (city and insurance plan are the SCD2 attributes of dim_patient).
SELECT CAST(primary_key AS BIGINT) AS patient_id, change_id,
       json_extract_string(row_json, '$.city') AS city, json_extract_string(row_json, '$.insurance_plan') AS insurance_plan,
       changed_at, (op = 'D') AS is_delete_event, op AS _cdc_op
FROM events
ORDER BY patient_id, change_id
