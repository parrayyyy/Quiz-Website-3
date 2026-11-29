"""SQLAlchemy models. SOURCE OF TRUTH: schema.sql defines the real MySQL schema;
these models mirror it column for column (names, types, nullability, constraints).
If you change one, change the other.
"""
from datetime import datetime

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import CheckConstraint, UniqueConstraint
from sqlalchemy.dialects.mysql import LONGTEXT

db = SQLAlchemy()


class User(db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(255), nullable=False, unique=True)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class Upload(db.Model):
    __tablename__ = "uploads"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"),
                        nullable=False, index=True)
    zone = db.Column(db.String(20), nullable=False)  # 'syllabus' | 'questions'
    original_name = db.Column(db.String(255), nullable=False)
    stored_name = db.Column(db.String(255), nullable=False, unique=True)
    mime_type = db.Column(db.String(50), nullable=False)
    size_bytes = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    __table_args__ = (
        CheckConstraint("zone IN ('syllabus','questions')", name="ck_uploads_zone"),
    )


class Topic(db.Model):
    __tablename__ = "topics"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"),
                        nullable=False, index=True)
    unit = db.Column(db.String(150), nullable=True)
    name = db.Column(db.String(200), nullable=False)
    concepts = db.Column(db.Text, nullable=True)  # JSON list of key concepts
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    __table_args__ = (
        UniqueConstraint("user_id", "unit", "name", name="uq_topics_user_unit_name"),
    )


class Analysis(db.Model):
    """Result of one AI analysis run (Stage 3). result_json = validated extraction (topics, sample
    questions, per-image status). confirmed_json = what the user kept/renamed on the review screen."""
    __tablename__ = "analyses"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"),
                        nullable=False, index=True)
    mode = db.Column(db.String(10), nullable=False)  # 'syllabus' | 'questions' | 'both'
    result_json = db.Column(db.Text().with_variant(LONGTEXT, "mysql"), nullable=False)
    confirmed_json = db.Column(db.Text().with_variant(LONGTEXT, "mysql"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    __table_args__ = (
        CheckConstraint("mode IN ('syllabus','questions','both')", name="ck_analyses_mode"),
    )


class Quiz(db.Model):
    __tablename__ = "quizzes"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"),
                        nullable=False, index=True)
    title = db.Column(db.String(200), nullable=False)
    unit_name = db.Column(db.String(200), nullable=False, index=True)
    difficulty = db.Column(db.String(10), nullable=False)
    num_questions = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    __table_args__ = (
        CheckConstraint("difficulty IN ('easy','medium','hard','mixed')",
                        name="ck_quizzes_difficulty"),
    )


class QuizTopic(db.Model):
    __tablename__ = "quiz_topics"
    quiz_id = db.Column(db.Integer, db.ForeignKey("quizzes.id", ondelete="CASCADE"),
                        primary_key=True)
    topic_id = db.Column(db.Integer, db.ForeignKey("topics.id", ondelete="CASCADE"),
                         primary_key=True, index=True)


class Question(db.Model):
    __tablename__ = "questions"
    id = db.Column(db.Integer, primary_key=True)
    quiz_id = db.Column(db.Integer, db.ForeignKey("quizzes.id", ondelete="CASCADE"),
                        nullable=False, index=True)
    topic_id = db.Column(db.Integer, db.ForeignKey("topics.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    text = db.Column(db.Text, nullable=False)
    option_a = db.Column(db.String(500), nullable=False)
    option_b = db.Column(db.String(500), nullable=False)
    option_c = db.Column(db.String(500), nullable=False)
    option_d = db.Column(db.String(500), nullable=False)
    correct_index = db.Column(db.SmallInteger, nullable=False)
    explanation = db.Column(db.Text, nullable=False)
    difficulty = db.Column(db.String(10), nullable=False)
    __table_args__ = (
        CheckConstraint("correct_index BETWEEN 0 AND 3", name="ck_questions_correct"),
    )


class Attempt(db.Model):
    __tablename__ = "attempts"
    id = db.Column(db.Integer, primary_key=True)
    quiz_id = db.Column(db.Integer, db.ForeignKey("quizzes.id", ondelete="CASCADE"),
                        nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"),
                        nullable=False, index=True)
    score = db.Column(db.Integer, nullable=False)
    total = db.Column(db.Integer, nullable=False)
    time_taken = db.Column(db.Integer, nullable=True)  # seconds
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class AttemptAnswer(db.Model):
    __tablename__ = "attempt_answers"
    id = db.Column(db.Integer, primary_key=True)
    attempt_id = db.Column(db.Integer, db.ForeignKey("attempts.id", ondelete="CASCADE"),
                           nullable=False)
    question_id = db.Column(db.Integer, db.ForeignKey("questions.id", ondelete="CASCADE"),
                            nullable=False, index=True)
    selected_index = db.Column(db.SmallInteger, nullable=True)  # NULL = unanswered
    is_correct = db.Column(db.Boolean, nullable=False, default=False)
    __table_args__ = (
        UniqueConstraint("attempt_id", "question_id", name="uq_answers_attempt_question"),
        CheckConstraint("selected_index IS NULL OR selected_index BETWEEN 0 AND 3",
                        name="ck_answers_selected"),
    )


class RevisitItem(db.Model):
    __tablename__ = "revisit_items"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"),
                        nullable=False)
    question_id = db.Column(db.Integer, db.ForeignKey("questions.id", ondelete="CASCADE"),
                            nullable=False, index=True)
    status = db.Column(db.String(10), nullable=False, default="active")
    times_wrong = db.Column(db.Integer, nullable=False, default=1)
    last_attempted = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    __table_args__ = (
        UniqueConstraint("user_id", "question_id", name="uq_revisit_user_question"),
        CheckConstraint("status IN ('active','resolved')", name="ck_revisit_status"),
        db.Index("ix_revisit_user_status", "user_id", "status"),
    )
