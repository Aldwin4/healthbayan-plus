-- Adds age to patients for existing databases.
-- Run once on databases that already have the `patients` table.

USE healthbayan;

ALTER TABLE patients
  ADD COLUMN age TINYINT UNSIGNED DEFAULT NULL
    AFTER date_of_birth;
