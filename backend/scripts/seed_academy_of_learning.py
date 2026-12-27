#!/usr/bin/env python3
"""
backend/scripts/seed_academy_of_learning.py

Creates (or refreshes) the Academy of Learning school on the demo: the school
admin, a teacher and two students for each of Grades 8-12, one classroom per
grade linked to that grade's default curriculum, and the enrolments. Test
data only. Idempotent: re-running updates the existing rows.

Every account gets the same temporary password, read from
ACADEMY_TEMP_PASSWORD or a hidden prompt, never written to disk. Accounts sign
in via POST /auth/login with first_login set, so each user changes it on
first sign-in.

Usage (inside the api container, with the password in the environment):
    ACADEMY_TEMP_PASSWORD='...' \
      docker compose exec -e ACADEMY_TEMP_PASSWORD api \
      python scripts/seed_academy_of_learning.py

Or let it prompt (use `exec -it`):
    docker compose exec -it api python scripts/seed_academy_of_learning.py

Options:
    --dry-run    Print what would happen without writing to the database
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import sys
from datetime import UTC, datetime, timedelta

import asyncpg
import bcrypt

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

SCHOOL_NAME = "Academy of Learning"
SCHOOL_EMAIL = "siva.mambakkam@gmail.com"

ADMIN_NAME = "Siva Mambakkam"
ADMIN_EMAIL = "siva.mambakkam@gmail.com"
ADMIN_ROLE = "school_admin"
ADMIN_EXTERNAL_AUTH_ID = "local:siva.mambakkam@gmail.com"

TEST_DOMAIN = "academy.test"
GRADES = (8, 9, 10, 11, 12)
STUDENTS_PER_GRADE = 2

TEMP_PASSWORD_DAYS = 30


def _hash(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=12)).decode()


def _read_password() -> str:
    password = os.environ.get("ACADEMY_TEMP_PASSWORD") or getpass.getpass(
        "Shared temporary password for all Academy accounts: "
    )
    if not password:
        sys.exit("No password supplied; nothing written.")
    return password


def _roster() -> list[dict]:
    """One teacher and STUDENTS_PER_GRADE students per grade, one classroom each."""
    plan = []
    for grade in GRADES:
        teacher_email = f"teacher.g{grade}@{TEST_DOMAIN}"
        students = []
        for letter in "abcdefghij"[:STUDENTS_PER_GRADE]:
            email = f"student.g{grade}{letter}@{TEST_DOMAIN}"
            students.append(
                {
                    "name": f"Student Grade {grade} {letter.upper()}",
                    "email": email,
                    "external_auth_id": f"local:{email}",
                    "grade": grade,
                }
            )
        plan.append(
            {
                "grade": grade,
                "teacher_name": f"Teacher Grade {grade}",
                "teacher_email": teacher_email,
                "teacher_external_auth_id": f"local:{teacher_email}",
                "classroom_name": f"Grade {grade} Test Class",
                "curriculum_id": f"default-2026-g{grade}",
                "students": students,
            }
        )
    return plan


async def _upsert_school(conn: asyncpg.Connection) -> str:
    existing = await conn.fetchval("SELECT school_id FROM schools WHERE name = $1", SCHOOL_NAME)
    if existing:
        return str(existing)
    school_id = await conn.fetchval(
        """
        INSERT INTO schools (name, contact_email, status)
        VALUES ($1, $2, 'active')
        RETURNING school_id
        """,
        SCHOOL_NAME,
        SCHOOL_EMAIL,
    )
    return str(school_id)


async def _ensure_subscription(conn: asyncpg.Connection, school_id: str) -> None:
    """Without an active subscription the school falls to the two-lesson free
    tier and every lesson after the second returns 402. Idempotent; never
    touches an existing subscription row."""
    await conn.execute(
        """
        INSERT INTO school_subscriptions
            (school_id, plan, status, stripe_customer_id, stripe_subscription_id,
             max_students, max_teachers, current_period_end)
        SELECT $1, 'professional', 'active',
               'cus_demo_academy_local', 'sub_demo_academy_local', 500, 50,
               NOW() + INTERVAL '1 year'
        WHERE NOT EXISTS (
            SELECT 1 FROM school_subscriptions WHERE school_id = $1
        )
        """,
        school_id,
    )


async def _upsert_teacher(
    conn: asyncpg.Connection,
    school_id: str,
    name: str,
    email: str,
    external_auth_id: str,
    role: str,
    password_hash: str,
    expires_at: datetime,
) -> str:
    teacher_id = await conn.fetchval(
        """
        INSERT INTO teachers
            (school_id, external_auth_id, auth_provider, name, email, role,
             account_status, password_hash, first_login, password_expires_at)
        VALUES ($1, $2, 'local', $3, $4, $5, 'active', $6, TRUE, $7)
        ON CONFLICT (email) DO UPDATE
            SET school_id           = EXCLUDED.school_id,
                name                = EXCLUDED.name,
                role                = EXCLUDED.role,
                auth_provider       = EXCLUDED.auth_provider,
                account_status      = 'active',
                password_hash       = EXCLUDED.password_hash,
                first_login         = TRUE,
                password_expires_at = EXCLUDED.password_expires_at
        RETURNING teacher_id
        """,
        school_id,
        external_auth_id,
        name,
        email,
        role,
        password_hash,
        expires_at,
    )
    return str(teacher_id)


async def _upsert_student(
    conn: asyncpg.Connection,
    school_id: str,
    student: dict,
    password_hash: str,
    expires_at: datetime,
) -> str:
    student_id = await conn.fetchval(
        """
        INSERT INTO students
            (school_id, external_auth_id, auth_provider, name, email, grade,
             account_status, password_hash, first_login, password_expires_at)
        VALUES ($1, $2, 'local', $3, $4, $5, 'active', $6, TRUE, $7)
        ON CONFLICT (email) DO UPDATE
            SET school_id           = EXCLUDED.school_id,
                name                = EXCLUDED.name,
                grade               = EXCLUDED.grade,
                auth_provider       = EXCLUDED.auth_provider,
                account_status      = 'active',
                password_hash       = EXCLUDED.password_hash,
                first_login         = TRUE,
                password_expires_at = EXCLUDED.password_expires_at
        RETURNING student_id
        """,
        school_id,
        student["external_auth_id"],
        student["name"],
        student["email"],
        student["grade"],
        password_hash,
        expires_at,
    )
    await conn.execute(
        """
        INSERT INTO school_enrolments
            (school_id, student_email, student_id, status, grade)
        VALUES ($1, $2, $3, 'active', $4)
        ON CONFLICT (school_id, student_email) DO NOTHING
        """,
        school_id,
        student["email"],
        student_id,
        student["grade"],
    )
    return str(student_id)


async def _upsert_classroom(
    conn: asyncpg.Connection,
    school_id: str,
    teacher_id: str,
    name: str,
    grade: int,
    curriculum_id: str,
) -> str:
    classroom_id = await conn.fetchval(
        "SELECT classroom_id FROM classrooms WHERE school_id = $1 AND name = $2",
        school_id,
        name,
    )
    if classroom_id is None:
        classroom_id = await conn.fetchval(
            """
            INSERT INTO classrooms (school_id, teacher_id, name, grade, status)
            VALUES ($1, $2, $3, $4, 'active')
            RETURNING classroom_id
            """,
            school_id,
            teacher_id,
            name,
            grade,
        )
    await conn.execute(
        "DELETE FROM classroom_packages WHERE classroom_id = $1 AND curriculum_id <> $2",
        classroom_id,
        curriculum_id,
    )
    await conn.execute(
        """
        INSERT INTO classroom_packages (classroom_id, curriculum_id, sort_order)
        VALUES ($1, $2, 0)
        ON CONFLICT (classroom_id, curriculum_id) DO NOTHING
        """,
        classroom_id,
        curriculum_id,
    )
    return str(classroom_id)


async def _link_student(conn: asyncpg.Connection, classroom_id: str, student_id: str) -> None:
    await conn.execute(
        """
        INSERT INTO classroom_students (classroom_id, student_id)
        VALUES ($1, $2)
        ON CONFLICT (classroom_id, student_id) DO NOTHING
        """,
        classroom_id,
        student_id,
    )


def _print_plan(expires_at: datetime) -> None:
    print(f"School   : {SCHOOL_NAME} ({SCHOOL_EMAIL})")
    print(f"Admin    : {ADMIN_NAME} <{ADMIN_EMAIL}> role={ADMIN_ROLE}")
    for item in _roster():
        print(
            f"Grade {item['grade']:>2}  teacher {item['teacher_email']}  "
            f"classroom '{item['classroom_name']}'  curriculum {item['curriculum_id']}"
        )
        for s in item["students"]:
            print(f"          student {s['email']}")
    print(f"Temporary password expires: {expires_at.isoformat()}")


async def seed(dry_run: bool) -> None:
    expires_at = datetime.now(tz=UTC) + timedelta(days=TEMP_PASSWORD_DAYS)

    if dry_run:
        _print_plan(expires_at)
        print("[dry-run] No database writes.")
        return

    password_hash = _hash(_read_password())
    pool = await asyncpg.create_pool(os.environ["DATABASE_URL"], min_size=1, max_size=2)
    try:
        async with pool.acquire() as conn:
            await conn.execute("SELECT set_config('app.current_school_id', 'bypass', false)")
            async with conn.transaction():
                school_id = await _upsert_school(conn)
                await _ensure_subscription(conn, school_id)
                await _upsert_teacher(
                    conn,
                    school_id,
                    ADMIN_NAME,
                    ADMIN_EMAIL,
                    ADMIN_EXTERNAL_AUTH_ID,
                    ADMIN_ROLE,
                    password_hash,
                    expires_at,
                )
                for item in _roster():
                    teacher_id = await _upsert_teacher(
                        conn,
                        school_id,
                        item["teacher_name"],
                        item["teacher_email"],
                        item["teacher_external_auth_id"],
                        "teacher",
                        password_hash,
                        expires_at,
                    )
                    classroom_id = await _upsert_classroom(
                        conn,
                        school_id,
                        teacher_id,
                        item["classroom_name"],
                        item["grade"],
                        item["curriculum_id"],
                    )
                    for s in item["students"]:
                        student_id = await _upsert_student(
                            conn, school_id, s, password_hash, expires_at
                        )
                        await _link_student(conn, classroom_id, student_id)
    finally:
        await pool.close()

    print(f"School   : {SCHOOL_NAME}  school_id={school_id}")
    print(f"Admin    : {ADMIN_EMAIL}  role={ADMIN_ROLE}")
    for item in _roster():
        print(
            f"Grade {item['grade']:>2}  teacher {item['teacher_email']}  "
            f"{len(item['students'])} students  classroom '{item['classroom_name']}'"
        )
    print(f"Temporary password expires: {expires_at.isoformat()}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    asyncio.run(seed(dry_run=args.dry_run))


if __name__ == "__main__":
    main()
