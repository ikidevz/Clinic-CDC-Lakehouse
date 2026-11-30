SELECT lab_test_type, CAST(date_trunc('week', CAST(resulted_at AS DATE)) AS DATE) AS week_start_date,
       CAST(count(*) AS INTEGER) AS results_count,
       CAST(round(avg(turnaround_hours), 2) AS DECIMAL(7,2)) AS avg_turnaround_hours,
       CAST(max(turnaround_hours) AS DECIMAL(7,2)) AS max_turnaround_hours
FROM fct_lab_result GROUP BY lab_test_type, CAST(date_trunc('week', CAST(resulted_at AS DATE)) AS DATE)
