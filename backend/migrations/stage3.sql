-- Stage 3 migration: adds the `analyses` table to an EXISTING database.
-- Fresh installs don't need this (schema.sql already contains it).
-- Run against your database name, e.g.:
--     mysql -u root -p quizforge < migrations/stage3.sql
-- Safe to run twice.

CREATE TABLE IF NOT EXISTS analyses (
  id             INT AUTO_INCREMENT PRIMARY KEY,
  user_id        INT NOT NULL,
  mode           VARCHAR(10) NOT NULL,
  result_json    LONGTEXT NOT NULL,
  confirmed_json LONGTEXT NULL,
  created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY ix_analyses_user (user_id),
  CONSTRAINT ck_analyses_mode CHECK (mode IN ('syllabus','questions','both')),
  CONSTRAINT fk_analyses_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;
