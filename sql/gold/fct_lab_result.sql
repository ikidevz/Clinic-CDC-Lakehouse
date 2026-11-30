SELECT lr.lab_result_id, lr.lab_order_id, lo.encounter_id, f.patient_key, f.branch_key,
       CAST(strftime(CAST(lr.resulted_at AS DATE), '%Y%m%d') AS INTEGER) AS date_key,
       lo.lab_test, lo.lab_test_type, lo.ordered_at, lr.resulted_at,
       CAST(round(date_diff('second', lo.ordered_at, lr.resulted_at) / 3600.0, 2) AS DECIMAL(7,2)) AS turnaround_hours,
       lr.abnormal_flag
FROM silver_lab_result lr
JOIN silver_lab_order lo USING (lab_order_id)
JOIN fct_encounter f ON f.encounter_id = lo.encounter_id
WHERE NOT lr._is_deleted AND NOT lo._is_deleted
