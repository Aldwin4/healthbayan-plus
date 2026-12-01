-- Requires `patients` table (see patients_table.sql).
USE healthbayan;

CREATE TABLE IF NOT EXISTS patient_visit_logs (
  id INT UNSIGNED NOT NULL AUTO_INCREMENT,
  patient_id INT UNSIGNED NOT NULL,
  visited_at DATETIME NOT NULL,
  visit_type VARCHAR(80) DEFAULT NULL,
  chief_complaint VARCHAR(500) DEFAULT NULL,
  notes TEXT,
  recorded_by VARCHAR(255) DEFAULT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_pvl_patient (patient_id),
  KEY idx_pvl_visited (visited_at),
  CONSTRAINT fk_pvl_patient FOREIGN KEY (patient_id) REFERENCES patients (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
