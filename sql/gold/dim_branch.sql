SELECT CAST((hash('branch|' || branch_id) >> 1) AS BIGINT) AS branch_key, branch_id, branch_name, city, region,
       facility_type, opened_on, is_active
FROM silver_branch WHERE NOT _is_deleted
