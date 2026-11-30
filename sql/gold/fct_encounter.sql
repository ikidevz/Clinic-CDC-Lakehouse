SELECT e.encounter_id, e.appointment_id,
       COALESCE(p.patient_key, f.patient_key) AS patient_key,
       CAST((hash('provider|' || e.provider_id) >> 1) AS BIGINT) AS provider_key,
       CAST((hash('branch|' || a.branch_id) >> 1) AS BIGINT) AS branch_key,
       CAST(strftime(e.started_date, '%Y%m%d') AS INTEGER) AS date_key, e.started_at, e.ended_at, e.duration_minutes,
       e.diagnosis_code, e.diagnosis_chapter, e.pain_level, e.heart_rate_bpm, e.systolic_mmhg, e.diastolic_mmhg,
       CASE WHEN e.systolic_mmhg IS NULL OR e.diastolic_mmhg IS NULL THEN NULL
            WHEN e.systolic_mmhg >= 140 OR e.diastolic_mmhg >= 90 THEN 'high'
            WHEN e.systolic_mmhg >= 120 OR e.diastolic_mmhg >= 80 THEN 'elevated' ELSE 'normal' END AS bp_band,
       CAST(date_trunc('month', e.started_date) AS DATE) AS month_start_date
FROM silver_encounter e
JOIN silver_appointment a USING (appointment_id)
LEFT JOIN dim_patient p ON p.patient_id = e.patient_id AND e.started_at >= p.valid_from AND (p.valid_to IS NULL OR e.started_at < p.valid_to)
LEFT JOIN (SELECT patient_id, min_by(patient_key, valid_from) AS patient_key FROM dim_patient GROUP BY patient_id) f ON f.patient_id = e.patient_id
WHERE NOT e._is_deleted
