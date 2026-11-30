"""
tests/test_units_done_earlier_stream_and_abandoned.py

The teacher roster's "Units done" denominator must match the student's own
definition: served units UNION units attempted since enrolment, abandoned
attempts included. Passed units can then never exceed the total, so the
"5/2" shown to Venki on 29 Nov cannot recur.

Still bounded by the enrolment date: work done before a student joined the
school stays out of the teacher's view (FERPA).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient

from tests.helpers.token_factory import make_teacher_token

_YEAR = 2026
_CURRENT = f"default-{_YEAR}-g11"
_COMMERCE = f"default-{_YEAR}-g11-commerce"
_SCIENCE = f"default-{_YEAR}-g11-science"


async def _register_school(client: AsyncClient, suffix: str) -> dict:
    r = await client.post(
        "/api/v1/schools/register",
        json={
            "school_name": f"Union School{suffix}",
            "contact_email": f"union{suffix}@school.example.com",
            "country": "IN",
            "password": "SecureTestPwd1!",
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def _headers(reg: dict) -> dict:
    return {
        "Authorization": "Bearer "
        + make_teacher_token(
            teacher_id=reg["teacher_id"], school_id=reg["school_id"], role="school_admin"
        )
    }


async def _seed_curriculum(
    client: AsyncClient, curriculum_id: str, grade: int, n_units: int, *, subject: str
) -> None:
    pool = client._transport.app.state.pool
    async with pool.acquire() as conn:
        await conn.execute("SELECT set_config('app.current_school_id', 'bypass', false)")
        await conn.execute(
            """
            INSERT INTO curricula (curriculum_id, name, grade, year, owner_type, is_default)
            VALUES ($1, $2, $3, $4, 'platform', TRUE)
            ON CONFLICT (curriculum_id) DO NOTHING
            """,
            curriculum_id,
            f"Seeded {curriculum_id}",
            grade,
            _YEAR,
        )
        for i in range(1, n_units + 1):
            await conn.execute(
                """
                INSERT INTO curriculum_units
                    (unit_id, curriculum_id, subject, title, unit_name, sort_order)
                VALUES ($1, $2, $3, $4, $4, $5)
                ON CONFLICT DO NOTHING
                """,
                f"{curriculum_id}-U{i}",
                curriculum_id,
                subject,
                f"Unit {i}",
                i,
            )


async def _enrol(client: AsyncClient, school_id: str, grade: int, name: str) -> str:
    student_id = str(uuid.uuid4())
    email = f"union-{student_id[:8]}@example.com"
    pool = client._transport.app.state.pool
    async with pool.acquire() as conn:
        await conn.execute("SELECT set_config('app.current_school_id', 'bypass', false)")
        await conn.execute(
            """
            INSERT INTO students
                (student_id, external_auth_id, name, email, grade, locale, account_status, school_id)
            VALUES ($1, $2, $3, $4, $5, 'en', 'active', $6)
            """,
            uuid.UUID(student_id),
            f"auth0|union-{student_id.replace('-', '')}",
            name,
            email,
            grade,
            uuid.UUID(school_id),
        )
        await conn.execute(
            """
            INSERT INTO school_enrolments (school_id, student_email, student_id, status, grade)
            VALUES ($1, $2, $3, 'active', $4)
            """,
            uuid.UUID(school_id),
            email,
            uuid.UUID(student_id),
            grade,
        )
    return student_id


async def _session(
    client: AsyncClient,
    student_id: str,
    unit_id: str,
    curriculum_id: str,
    subject: str,
    *,
    passed: bool,
    completed: bool,
    ago: timedelta = timedelta(0),
) -> None:
    pool = client._transport.app.state.pool
    when = datetime.now(UTC) - ago
    async with pool.acquire() as conn:
        await conn.execute("SELECT set_config('app.current_school_id', 'bypass', false)")
        await conn.execute(
            """
            INSERT INTO progress_sessions
                (student_id, unit_id, curriculum_id, grade, subject, started_at, ended_at,
                 score, total_questions, completed, attempt_number, passed)
            VALUES ($1, $2, $3, 11, $4, $5, $6, $7, 10, $8, 1, $9)
            """,
            uuid.UUID(student_id),
            unit_id,
            curriculum_id,
            subject,
            when,
            when if completed else None,
            8 if completed else None,
            completed,
            passed,
        )


async def _roster_row(client: AsyncClient, school: dict) -> dict:
    r = await client.get(
        f"/api/v1/reports/school/{school['school_id']}/roster", headers=_headers(school)
    )
    assert r.status_code == 200, r.text
    students = r.json()["students"]
    assert len(students) == 1, students
    return students[0]


@pytest.mark.asyncio
async def test_earlier_stream_pass_and_abandoned_attempt_both_count_in_total(client, db_conn):
    """Served 3 + earlier-stream attempted 2 = total 5, and the pass is counted.

    The Commerce pass is an earlier-stream unit, not in the served curriculum.
    The abandoned Commerce attempt never finished, but it is still an attempt
    the student made, so it widens the denominator as it does on the student page.
    """
    await _seed_curriculum(client, _CURRENT, 11, 3, subject="G11-STEM")
    await _seed_curriculum(client, _COMMERCE, 11, 2, subject="G11-COM")

    school = await _register_school(client, "_union")
    student = await _enrol(client, school["school_id"], 11, "Earlier Stream Student")

    await _session(
        client, student, f"{_COMMERCE}-U1", _COMMERCE, "G11-COM", passed=True, completed=True
    )
    await _session(
        client, student, f"{_COMMERCE}-U2", _COMMERCE, "G11-COM", passed=False, completed=False
    )

    row = await _roster_row(client, school)
    assert row["units_completed"] == 1, row
    assert row["total_units"] == 5, f"expected 3 served + 2 attempted = 5, got {row}"
    assert row["units_completed"] <= row["total_units"], row


@pytest.mark.asyncio
async def test_work_before_enrolment_stays_out_of_the_total(client, db_conn):
    """FERPA guard: a session from before the school enrolled the student is hidden.

    A pass and an abandoned attempt on a Science unit, both dated ten days before
    the enrolment row, must change neither the numerator nor the denominator.
    """
    await _seed_curriculum(client, _CURRENT, 11, 3, subject="G11-STEM")
    await _seed_curriculum(client, _SCIENCE, 11, 4, subject="G11-SCI")

    school = await _register_school(client, "_prehistory")
    student = await _enrol(client, school["school_id"], 11, "Transferred Student")

    await _session(
        client,
        student,
        f"{_SCIENCE}-U1",
        _SCIENCE,
        "G11-SCI",
        passed=True,
        completed=True,
        ago=timedelta(days=10),
    )
    await _session(
        client,
        student,
        f"{_SCIENCE}-U2",
        _SCIENCE,
        "G11-SCI",
        passed=False,
        completed=False,
        ago=timedelta(days=10),
    )

    row = await _roster_row(client, school)
    assert row["units_completed"] == 0, f"counted a pre-enrolment pass: {row}"
    assert row["total_units"] == 3, f"counted pre-enrolment attempts in total: {row}"
