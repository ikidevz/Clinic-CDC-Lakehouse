-- utilization_pct = completed visits / (active providers now x slots per provider per day), capped at 100.
SELECT f.branch_key, f.scheduled_date_key AS date_key,
       CAST(count(*) AS INTEGER) AS appointments_scheduled,
       CAST(count(*) FILTER (WHERE f.outcome = 'completed') AS INTEGER) AS appointments_completed,
       CAST(count(*) FILTER (WHERE f.is_no_show) AS INTEGER) AS no_shows,
       CAST(round(avg(f.wait_minutes) FILTER (WHERE f.outcome = 'completed'), 2) AS DECIMAL(6,2)) AS avg_wait_minutes,
       CAST(least(100, round(100.0 * count(*) FILTER (WHERE f.outcome = 'completed')
            / nullif(coalesce(max(ap.n), 0) * $slots, 0), 2)) AS DECIMAL(5,2)) AS utilization_pct,
       f.scheduled_date AS date
FROM fct_appointment f
LEFT JOIN (SELECT branch_key, count(*) AS n FROM dim_provider WHERE status = 'active' GROUP BY branch_key) ap USING (branch_key)
GROUP BY f.branch_key, f.scheduled_date_key, f.scheduled_date
