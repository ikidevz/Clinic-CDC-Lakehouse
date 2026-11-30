SELECT CAST((hash('provider|' || p.provider_id) >> 1) AS BIGINT) AS provider_key, p.provider_id,
       CAST((hash('branch|' || p.branch_id) >> 1) AS BIGINT) AS branch_key, p.full_name, p.medical_specialty,
       p.hired_on, p.status
FROM silver_provider p WHERE NOT p._is_deleted
