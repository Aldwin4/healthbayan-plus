-- Requires `patients` table (see patients_table.sql).
USE healthbayan;

CREATE TABLE IF NOT EXISTS child_immunizations (
  id INT UNSIGNED NOT NULL AUTO_INCREMENT,
  patient_id INT UNSIGNED NOT NULL,
  vaccine_code VARCHAR(40) NOT NULL,
  vaccine_name VARCHAR(120) NOT NULL,
  dose_label VARCHAR(60) NOT NULL,
  due_date DATE DEFAULT NULL,
  administered_date DATE DEFAULT NULL,
  notes VARCHAR(500) DEFAULT NULL,
  recorded_by VARCHAR(255) DEFAULT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_child_imm_patient_vaccine (patient_id, vaccine_code),
  KEY idx_child_imm_patient (patient_id),
  KEY idx_child_imm_due (due_date),
  CONSTRAINT fk_child_imm_patient FOREIGN KEY (patient_id)
    REFERENCES patients (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
