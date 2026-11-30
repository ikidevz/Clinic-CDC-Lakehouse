SELECT r.prescription_id, r.encounter_id, f.patient_key, f.provider_key, f.branch_key,
       CAST(strftime(CAST(r.issued_at AS DATE), '%Y%m%d') AS INTEGER) AS date_key,
       r.drug_name_generic, r.drug_name_brand, r.pharmacy_name, r.status
FROM silver_prescription r JOIN fct_encounter f USING (encounter_id) WHERE NOT r._is_deleted
