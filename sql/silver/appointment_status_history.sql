-- One row per change event of an appointment. `events` = all new, de-duplicated appointment events in change_id order.
-- previous_status comes from lag() over the status sequence (not from the before-image) so that a source that does not
-- ship before-images (a DMS-style stream, see the source-swap drill) gives identical results.
SELECT CAST(primary_key AS BIGINT) AS appointment_id, change_id,
       CASE WHEN op = 'D' THEN NULL ELSE json_extract_string(after_json, '$.status') END AS status_raw,
       changed_at, (op = 'D') AS is_delete_event, op AS _cdc_op
FROM events
ORDER BY appointment_id, change_id
