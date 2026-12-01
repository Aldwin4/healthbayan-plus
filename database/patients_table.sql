-- Creates the `patients` table inside `healthbayan`.
-- The Flask app auto-creates the database if MySQL is running; you still need this file for the TABLE.
-- Run in MySQL Workbench (SQL tab) or: mysql -u root -p < patients_table.sql

CREATE DATABASE IF NOT EXISTS healthbayan
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE healthbayan;

CREATE TABLE IF NOT EXISTS patients (
  id INT UNSIGNED NOT NULL AUTO_INCREMENT,
  first_name VARCHAR(80) NOT NULL,
  last_name VARCHAR(80) NOT NULL,
  date_of_birth DATE DEFAULT NULL,
  age TINYINT UNSIGNED DEFAULT NULL,
  sex ENUM('female', 'male', 'other', 'unknown') NOT NULL DEFAULT 'unknown',
  patient_category ENUM('child', 'maternal', 'adult', 'elderly') NOT NULL DEFAULT 'adult',
  phone VARCHAR(40) DEFAULT NULL,
  email VARCHAR(255) DEFAULT NULL,
  address_line VARCHAR(255) DEFAULT NULL,
  barangay VARCHAR(120) DEFAULT NULL,
  notes TEXT,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_patients_name (last_name, first_name),
  KEY idx_patients_barangay (barangay),
  KEY idx_patients_phone (phone),
  KEY idx_patients_category (patient_category)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- After patients exist, add visit logs: run patient_visit_logs.sql
-- Existing DBs without `patient_category`: run patient_category_column.sql
-- Existing DBs without `age`: run patient_age_column.sql

-- Optional demo row (uncomment to insert):
-- INSERT INTO patients (first_name, last_name, date_of_birth, sex, patient_category, phone, email, barangay)
-- VALUES ('Maria', 'Santos', '1988-03-15', 'female', 'maternal', '09171234567', NULL, 'Sample Barangay');
