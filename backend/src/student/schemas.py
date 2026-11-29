"""
backend/src/student/schemas.py

Pydantic schemas for student dashboard, progress map, and stats endpoints.
"""

from __future__ import annotations

from pydantic import BaseModel

# ── Dashboard ─────────────────────────────────────────────────────────────────


class DashboardSummary(BaseModel):
    units_completed: int
    units_total: int
    quizzes_passed: int
    current_streak_days: int
    total_time_minutes: int
    avg_quiz_score: float


class SubjectProgress(BaseModel):
    subject: str
    units_total: int
    units_completed: int
    pct: float
    # None when the student has answered nothing in the subject yet, so the UI
    # can say "not started" rather than show a 0% they did not earn.
    avg_score: float | None = None


class Standing(BaseModel):
    """The student's average beside their grade cohort's.

    Omitted entirely (None on the response) when the cohort is too small to
    aggregate without disclosing an individual's record — see
    `_MIN_COHORT_FOR_STANDING` in service.py.
    """

    you: float
    cohort: float
    cohort_size: int
    grade: int


class NextUnit(BaseModel):
    unit_id: str
    title: str
    subject: str
    # None when the lesson cannot be read or is too thin to estimate from. The
    # card omits the line entirely rather than printing a number it guessed.
    estimated_minutes: int | None = None


class RecentActivityItem(BaseModel):
    type: str  # "quiz" | "lesson"
    unit_id: str
    title: str
    score: int | None = None
    at: str


class DashboardResponse(BaseModel):
    summary: DashboardSummary
    subject_progress: list[SubjectProgress]
    next_unit: NextUnit | None
    standing: Standing | None = None
    recent_activity: list[RecentActivityItem]


# ── Progress map ──────────────────────────────────────────────────────────────


class UnitProgressItem(BaseModel):
    unit_id: str
    title: str
    status: str  # not_started | in_progress | needs_retry | completed
    best_score: int | None
    attempts: int
    last_attempt_at: str | None


class SubjectProgressMap(BaseModel):
    subject: str
    units_total: int
    units_completed: int
    units: list[UnitProgressItem]


class ProgressMapResponse(BaseModel):
    curriculum_id: str
    pending_count: int
    needs_retry_count: int
    subjects: list[SubjectProgressMap]


# ── Stats ─────────────────────────────────────────────────────────────────────


class DailyActivity(BaseModel):
    date: str
    lessons: int
    quizzes: int
    minutes: int


class StatsResponse(BaseModel):
    period: str
    lessons_viewed: int
    quizzes_completed: int
    quizzes_passed: int
    avg_quiz_score: float
    total_time_minutes: int
    audio_plays: int
    streak_current_days: int
    streak_longest_days: int
    daily_activity: list[DailyActivity]


class UnitHistorySummary(BaseModel):
    units_completed: int
    units_in_progress: int
    # None, not 0, when the student has no first attempts yet, so the UI can
    # say so instead of showing a pass rate they did not earn.
    first_attempt_pass_rate_pct: float | None
    total_time_spent_s: int


class UnitHistoryItem(BaseModel):
    unit_id: str
    unit_name: str | None
    subject: str
    lesson_viewed: bool
    quiz_attempts: int
    best_score: float | None
    passed: bool
    total_duration_s: int
    # False for a unit from a curriculum the student is no longer served (#758).
    current: bool


class UnitHistoryResponse(BaseModel):
    summary: UnitHistorySummary
    per_unit: list[UnitHistoryItem]
    strongest_subject: str | None
