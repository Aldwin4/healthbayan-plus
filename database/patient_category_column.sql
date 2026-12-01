-- Adds program category for patients (children, maternal, adult, elderly).
-- Run once on existing databases that already have the `patients` table.

USE healthbayan;

ALTER TABLE patients
  ADD COLUMN patient_category ENUM('child', 'maternal', 'adult', 'elderly')
    NOT NULL DEFAULT 'adult'
    AFTER sex,
  ADD KEY idx_patients_category (patient_category);
