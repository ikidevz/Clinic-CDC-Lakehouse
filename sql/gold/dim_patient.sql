-- SCD type 2 over (city, insurance_plan): one row per version per patient_id. A version starts at the change that
-- introduced it (registration time for the first one). person_key links re-registrations of the same person.
WITH v AS (
  SELECT patient_id, change_id, city, insurance_plan, changed_at FROM silver_patient_version WHERE NOT is_delete_event
), flagged AS (
  SELECT *, CASE WHEN city IS NOT DISTINCT FROM lag(city) OVER w
                  AND insurance_plan IS NOT DISTINCT FROM lag(insurance_plan) OVER w THEN 0 ELSE 1 END AS new_version
  FROM v WINDOW w AS (PARTITION BY patient_id ORDER BY change_id)
), grp AS (
  SELECT *, sum(new_version) OVER (PARTITION BY patient_id ORDER BY change_id) AS vno FROM flagged
), versions AS (
  SELECT patient_id, vno, min_by(city, change_id) AS city, min_by(insurance_plan, change_id) AS insurance_plan,
         min(changed_at) AS first_changed_at
  FROM grp GROUP BY patient_id, vno
), stamped AS (
  SELECT v.patient_id, v.vno, v.city, v.insurance_plan, p.person_key, p.sex, p.birth_date, p.blood_type, p.registered_on,
         CASE WHEN v.vno = 1 THEN CAST(p.registered_on AS TIMESTAMP) ELSE v.first_changed_at END AS valid_from
  FROM versions v JOIN silver_patient p USING (patient_id) WHERE NOT p._is_deleted
), spans AS (
  SELECT *, lead(valid_from) OVER (PARTITION BY patient_id ORDER BY vno) AS valid_to FROM stamped
)
SELECT CAST((hash('patient|' || patient_id || '|' || CAST(valid_from AS VARCHAR)) >> 1) AS BIGINT) AS patient_key,
       patient_id, person_key, sex,
       CASE WHEN date_diff('year', birth_date, CAST(valid_from AS DATE)) < 18 THEN '0-17'
            WHEN date_diff('year', birth_date, CAST(valid_from AS DATE)) < 40 THEN '18-39'
            WHEN date_diff('year', birth_date, CAST(valid_from AS DATE)) < 65 THEN '40-64' ELSE '65+' END AS age_band,
       city, insurance_plan, blood_type, registered_on, valid_from, valid_to, valid_to IS NULL AS is_current
FROM spans
