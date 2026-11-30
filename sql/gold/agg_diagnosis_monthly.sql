SELECT branch_key, month_start_date, diagnosis_chapter, diagnosis_code, CAST(count(*) AS INTEGER) AS encounter_count
FROM fct_encounter WHERE diagnosis_code IS NOT NULL
GROUP BY branch_key, month_start_date, diagnosis_chapter, diagnosis_code
