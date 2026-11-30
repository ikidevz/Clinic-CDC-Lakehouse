SELECT CAST(strftime(d, '%Y%m%d') AS INTEGER) AS date_key, CAST(d AS DATE) AS date, CAST(year(d) AS INTEGER) AS year,
       CAST(quarter(d) AS INTEGER) AS quarter, CAST(month(d) AS INTEGER) AS month, monthname(d) AS month_name,
       CAST(day(d) AS INTEGER) AS day_of_month, CAST(isodow(d) AS INTEGER) AS day_of_week, isodow(d) >= 6 AS is_weekend,
       CAST(date_trunc('week', d) AS DATE) AS week_start_date
FROM generate_series(DATE '2025-01-01', DATE '2028-12-31', INTERVAL 1 DAY) AS t(d)
