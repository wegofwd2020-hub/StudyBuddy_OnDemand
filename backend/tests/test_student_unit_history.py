"""
tests/test_student_unit_history.py

GET /api/v1/student/progress/units — the student's unit-by-unit record for the
Progress History page. Metric definitions follow the teacher's per-student report.
"""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient

from tests.helpers.token_factory import make_student_token

_YEAR = 2026
_GRADE = 8


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _school(client: AsyncClient, suffix: str) -> str:
    r = await client.post(
        "/api/v1/schools/register",
        json={
            "school_name": f"History School{suffix}",
            "contact_email": f"history{suffix}@school.example.com",
            "country": "IN",
            "password": "SecureTestPwd1!",
        },
    )
    assert r.status_code == 201, r.text
    return r.json()["school_id"]


async def _school_curriculum(
    client: AsyncClient, school_id: str, units: list[tuple[str, str]]
) -> str:
    curriculum_id = str(uuid.uuid4())
    pool = client._transport.app.state.pool
    async with pool.acquire() as conn:
        await conn.execute("SELECT set_config('app.current_school_id', 'bypass', false)")
        await conn.execute(
            """
            INSERT INTO curricula
                (curriculum_id, name, grade, year, owner_type, school_id, is_default)
            VALUES ($1, 'History Curriculum', $2, $3, 'school', $4, FALSE)
            """,
            curriculum_id,
            _GRADE,
            _YEAR,
            uuid.UUID(school_id),
        )
        for i, (unit_id, subject) in enumerate(units, start=1):
            await conn.execute(
                """
                INSERT INTO curriculum_units
                    (unit_id, curriculum_id, subject, title, unit_name, sort_order)
                VALUES ($1, $2, $3, $4, $4, $5)
                """,
                unit_id,
                curriculum_id,
                subject,
                f"Title {unit_id}",
                i,
            )
    return curriculum_id


async def _student(client: AsyncClient, school_id: str | None) -> str:
    student_id = str(uuid.uuid4())
    email = f"history-{student_id[:8]}@example.com"
    pool = client._transport.app.state.pool
    async with pool.acquire() as conn:
        await conn.execute("SELECT set_config('app.current_school_id', 'bypass', false)")
        await conn.execute(
            """
            INSERT INTO students
                (student_id, external_auth_id, name, email, grade, locale, account_status, school_id)
            VALUES ($1, $2, 'History Student', $3, $4, 'en', 'active', $5)
            """,
            uuid.UUID(student_id),
            f"auth0|history-{student_id.replace('-', '')}",
            email,
            _GRADE,
            uuid.UUID(school_id) if school_id else None,
        )
        if school_id:
            await conn.execute(
                """
                INSERT INTO school_enrolments (school_id, student_email, student_id, status, grade)
                VALUES ($1, $2, $3, 'active', $4)
                """,
                uuid.UUID(school_id),
                email,
                uuid.UUID(student_id),
                _GRADE,
            )
    return student_id


async def _quiz(
    client: AsyncClient,
    student_id: str,
    unit_id: str,
    curriculum_id: str,
    *,
    score: int,
    total: int,
    passed: bool,
    attempt: int = 1,
) -> None:
    pool = client._transport.app.state.pool
    async with pool.acquire() as conn:
        await conn.execute("SELECT set_config('app.current_school_id', 'bypass', false)")
        await conn.execute(
            """
            INSERT INTO progress_sessions
                (student_id, unit_id, curriculum_id, grade, subject, started_at, ended_at,
                 score, total_questions, completed, attempt_number, passed)
            VALUES ($1, $2, $3, $4, 'History', NOW(), NOW(), $5, $6, TRUE, $7, $8)
            """,
            uuid.UUID(student_id),
            unit_id,
            curriculum_id,
            _GRADE,
            score,
            total,
            attempt,
            passed,
        )


async def _lesson_view(
    client: AsyncClient, student_id: str, unit_id: str, curriculum_id: str, duration_s: int
) -> None:
    pool = client._transport.app.state.pool
    async with pool.acquire() as conn:
        await conn.execute("SELECT set_config('app.current_school_id', 'bypass', false)")
        await conn.execute(
            """
            INSERT INTO lesson_views (student_id, unit_id, curriculum_id, duration_s)
            VALUES ($1, $2, $3, $4)
            """,
            uuid.UUID(student_id),
            unit_id,
            curriculum_id,
            duration_s,
        )


async def _history(client: AsyncClient, student_id: str) -> dict:
    token = make_student_token(student_id=student_id, grade=_GRADE)
    r = await client.get("/api/v1/student/progress/units", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.asyncio
async def test_an_earlier_curriculum_unit_is_kept_and_marked_not_current(client, db_conn):
    """A pass in an earlier stream counts and stays on the record, marked as such."""
    school = await _school(client, "_hist_earlier")
    served = await _school_curriculum(client, school, [("HS-1", "Maths")])
    other_school = await _school(client, "_hist_old")
    earlier = await _school_curriculum(client, other_school, [("HS-OLD-1", "Science")])
    student = await _student(client, school)

    await _quiz(client, student, "HS-1", served, score=9, total=10, passed=True)
    await _quiz(client, student, "HS-OLD-1", earlier, score=9, total=10, passed=True)

    data = await _history(client, student)
    by_unit = {u["unit_id"]: u for u in data["per_unit"]}
    assert by_unit["HS-1"]["current"] is True, by_unit
    assert by_unit["HS-OLD-1"]["current"] is False, by_unit
    assert data["summary"]["units_completed"] == 2, data["summary"]


@pytest.mark.asyncio
async def test_first_attempt_pass_rate_is_absent_before_any_quiz(client, db_conn):
    """Not 0% — a student who has only read a lesson has no first attempt to score."""
    school = await _school(client, "_hist_reader")
    served = await _school_curriculum(client, school, [("HR-1", "Maths")])
    student = await _student(client, school)
    await _lesson_view(client, student, "HR-1", served, duration_s=60)

    data = await _history(client, student)
    assert data["summary"]["first_attempt_pass_rate_pct"] is None, data["summary"]
    assert data["summary"]["units_in_progress"] == 1, data["summary"]
    assert data["summary"]["total_time_spent_s"] == 60, data["summary"]
    assert data["per_unit"][0]["lesson_viewed"] is True, data["per_unit"]
