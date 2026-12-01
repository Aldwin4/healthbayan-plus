-- Convert old "general" category to "adult" and update enum.
-- Run this on existing databases created before the adult category update.

UPDATE patients
SET patient_category = 'adult'
WHERE patient_category = 'general';

ALTER TABLE patients
  MODIFY COLUMN patient_category ENUM('child', 'maternal', 'adult', 'elderly')
    NOT NULL DEFAULT 'adult';
