-- Adds the `age` column to an existing `users` table.
-- Run this once in MySQL if your `users` table was created before the age field existed.
-- In MySQL Workbench (SQL tab) or: mysql -u root -p < user_age_column.sql

USE healthbayan;

ALTER TABLE users
  ADD COLUMN age TINYINT UNSIGNED DEFAULT NULL AFTER password_hash;
