-- Quiz site schema (MySQL 8, InnoDB, utf8mb4).
-- SOURCE OF TRUTH for the database. app/models.py mirrors this file.
-- Run:  mysql -u root -p < schema.sql
--
-- !!! CHANGE 'CHANGE_ME_PASSWORD' below, and use the same password in backend/.env (DB_URL).

CREATE DATABASE IF NOT EXISTS quizdb
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE USER IF NOT EXISTS 'quizuser'@'localhost' IDENTIFIED BY 'CHANGE_ME_PASSWORD';
GRANT ALL PRIVILEGES ON quizdb.* TO 'quizuser'@'localhost';
FLUSH PRIVILEGES;

USE quizdb;

CREATE TABLE IF NOT EXISTS users (
  id            INT AUTO_INCREMENT PRIMARY KEY,
  name          VARCHAR(100) NOT NULL,
  email         VARCHAR(255) NOT NULL,
  password_hash VARCHAR(255) NOT NULL,
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_users_email (email)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS uploads (
  id            INT AUTO_INCREMENT PRIMARY KEY,
  user_id       INT NOT NULL,
  zone          VARCHAR(20) NOT NULL,
  original_name VARCHAR(255) NOT NULL,
  stored_name   VARCHAR(255) NOT NULL,
  mime_type     VARCHAR(50) NOT NULL,
  size_bytes    INT NOT NULL,
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_uploads_stored (stored_name),
  KEY ix_uploads_user (user_id),
  CONSTRAINT ck_uploads_zone CHECK (zone IN ('syllabus','questions')),
  CONSTRAINT fk_uploads_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS topics (
  id         INT AUTO_INCREMENT PRIMARY KEY,
  user_id    INT NOT NULL,
  unit       VARCHAR(150) NULL,
  name       VARCHAR(200) NOT NULL,
  concepts   TEXT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_topics_user_unit_name (user_id, unit, name),
  KEY ix_topics_user (user_id),
  CONSTRAINT fk_topics_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;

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

CREATE TABLE IF NOT EXISTS quizzes (
  id            INT AUTO_INCREMENT PRIMARY KEY,
  user_id       INT NOT NULL,
  title         VARCHAR(200) NOT NULL,
  unit_name     VARCHAR(200) NOT NULL,
  difficulty    VARCHAR(10) NOT NULL,
  num_questions INT NOT NULL,
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY ix_quizzes_user (user_id),
  KEY ix_quizzes_unit (unit_name),
  CONSTRAINT ck_quizzes_difficulty CHECK (difficulty IN ('easy','medium','hard','mixed')),
  CONSTRAINT fk_quizzes_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS quiz_topics (
  quiz_id  INT NOT NULL,
  topic_id INT NOT NULL,
  PRIMARY KEY (quiz_id, topic_id),
  KEY ix_quiz_topics_topic (topic_id),
  CONSTRAINT fk_qt_quiz  FOREIGN KEY (quiz_id)  REFERENCES quizzes(id) ON DELETE CASCADE,
  CONSTRAINT fk_qt_topic FOREIGN KEY (topic_id) REFERENCES topics(id)  ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS questions (
  id            INT AUTO_INCREMENT PRIMARY KEY,
  quiz_id       INT NOT NULL,
  topic_id      INT NOT NULL,
  text          TEXT NOT NULL,
  option_a      VARCHAR(500) NOT NULL,
  option_b      VARCHAR(500) NOT NULL,
  option_c      VARCHAR(500) NOT NULL,
  option_d      VARCHAR(500) NOT NULL,
  correct_index SMALLINT NOT NULL,
  explanation   TEXT NOT NULL,
  difficulty    VARCHAR(10) NOT NULL,
  KEY ix_questions_quiz (quiz_id),
  KEY ix_questions_topic (topic_id),
  CONSTRAINT ck_questions_correct CHECK (correct_index BETWEEN 0 AND 3),
  CONSTRAINT fk_questions_quiz  FOREIGN KEY (quiz_id)  REFERENCES quizzes(id) ON DELETE CASCADE,
  CONSTRAINT fk_questions_topic FOREIGN KEY (topic_id) REFERENCES topics(id)  ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS attempts (
  id         INT AUTO_INCREMENT PRIMARY KEY,
  quiz_id    INT NOT NULL,
  user_id    INT NOT NULL,
  score      INT NOT NULL,
  total      INT NOT NULL,
  time_taken INT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY ix_attempts_quiz (quiz_id),
  KEY ix_attempts_user (user_id),
  CONSTRAINT fk_attempts_quiz FOREIGN KEY (quiz_id) REFERENCES quizzes(id) ON DELETE CASCADE,
  CONSTRAINT fk_attempts_user FOREIGN KEY (user_id) REFERENCES users(id)   ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS attempt_answers (
  id             INT AUTO_INCREMENT PRIMARY KEY,
  attempt_id     INT NOT NULL,
  question_id    INT NOT NULL,
  selected_index SMALLINT NULL,            -- NULL = unanswered
  is_correct     TINYINT(1) NOT NULL DEFAULT 0,
  UNIQUE KEY uq_answers_attempt_question (attempt_id, question_id),
  KEY ix_answers_question (question_id),
  CONSTRAINT ck_answers_selected CHECK (selected_index IS NULL OR selected_index BETWEEN 0 AND 3),
  CONSTRAINT fk_answers_attempt  FOREIGN KEY (attempt_id)  REFERENCES attempts(id)  ON DELETE CASCADE,
  CONSTRAINT fk_answers_question FOREIGN KEY (question_id) REFERENCES questions(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS revisit_items (
  id             INT AUTO_INCREMENT PRIMARY KEY,
  user_id        INT NOT NULL,
  question_id    INT NOT NULL,
  status         VARCHAR(10) NOT NULL DEFAULT 'active',
  times_wrong    INT NOT NULL DEFAULT 1,
  last_attempted DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_revisit_user_question (user_id, question_id),
  KEY ix_revisit_user_status (user_id, status),
  KEY ix_revisit_question (question_id),
  CONSTRAINT ck_revisit_status CHECK (status IN ('active','resolved')),
  CONSTRAINT fk_revisit_user     FOREIGN KEY (user_id)     REFERENCES users(id)     ON DELETE CASCADE,
  CONSTRAINT fk_revisit_question FOREIGN KEY (question_id) REFERENCES questions(id) ON DELETE CASCADE
) ENGINE=InnoDB;
