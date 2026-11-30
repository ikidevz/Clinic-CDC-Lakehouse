-- Semantic layer: governed metric views over CERTIFIED GOLD ONLY. Each metric is defined once in
-- config/registry/metric_dictionary.toml and implemented once here (rule M10 checks the lineage).
CREATE OR REPLACE VIEW $semantic_operations.v_no_show_rate AS
SELECT branch_key, date_key,
       CASE WHEN appointments_completed + no_shows = 0 THEN NULL
            ELSE no_shows::numeric / (appointments_completed + no_shows) END AS no_show_rate
FROM $gold_operations.agg_branch_daily;

CREATE OR REPLACE VIEW $semantic_operations.v_avg_wait_minutes AS
SELECT branch_key, date_key, avg_wait_minutes
FROM $gold_operations.agg_branch_daily;

CREATE OR REPLACE VIEW $semantic_operations.v_utilization AS
SELECT branch_key, date_key, utilization_pct
FROM $gold_operations.agg_branch_daily;

CREATE OR REPLACE VIEW $semantic_clinical.v_lab_turnaround_hours AS
SELECT lab_test_type, week_start_date, avg_turnaround_hours
FROM $gold_clinical.agg_lab_turnaround_weekly;

CREATE OR REPLACE VIEW $semantic_clinical.v_diagnosis_mix AS
SELECT branch_key, month_start_date, diagnosis_chapter,
       SUM(encounter_count)::numeric
         / SUM(SUM(encounter_count)) OVER (PARTITION BY branch_key, month_start_date) AS share
FROM $gold_clinical.agg_diagnosis_monthly
GROUP BY branch_key, month_start_date, diagnosis_chapter;
