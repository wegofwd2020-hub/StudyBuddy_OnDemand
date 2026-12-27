#!/usr/bin/env python3
"""
backend/scripts/seed_academy_of_learning.py

Creates (or refreshes) the Academy of Learning school and its school admin
account on the live demo. Idempotent: re-running updates the existing rows.

The admin signs in via POST /auth/login. The temporary password comes from
ACADEMY_TEMP_PASSWORD (or a hidden prompt) and is never written to disk.
first_login is set, so the admin must change it on first sign-in.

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

TEMP_PASSWORD_DAYS = 30


def _hash(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=12)).decode()


def _read_password() -> str:
    password = os.environ.get("ACADEMY_TEMP_PASSWORD") or getpass.getpass(
        "Temporary password for the school admin: "
    )
    if not password:
        sys.exit("No password supplied; nothing written.")
    return password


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


async def _upsert_admin(
    conn: asyncpg.Connection, school_id: str, password_hash: str, expires_at: datetime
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
        ADMIN_EXTERNAL_AUTH_ID,
        ADMIN_NAME,
        ADMIN_EMAIL,
        ADMIN_ROLE,
        password_hash,
        expires_at,
    )
    return str(teacher_id)


async def seed(dry_run: bool) -> None:
    expires_at = datetime.now(tz=UTC) + timedelta(days=TEMP_PASSWORD_DAYS)

    if dry_run:
        print(f"[dry-run] School : {SCHOOL_NAME} ({SCHOOL_EMAIL})")
        print(f"[dry-run] Admin  : {ADMIN_NAME} <{ADMIN_EMAIL}> role={ADMIN_ROLE}")
        print(f"[dry-run] Temporary password expires: {expires_at.isoformat()}")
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
                teacher_id = await _upsert_admin(conn, school_id, password_hash, expires_at)
    finally:
        await pool.close()

    print(f"School  : {SCHOOL_NAME}  school_id={school_id}")
    print(f"Admin   : {ADMIN_EMAIL}  teacher_id={teacher_id}  role={ADMIN_ROLE}")
    print(f"Temporary password expires: {expires_at.isoformat()}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    asyncio.run(seed(dry_run=args.dry_run))


if __name__ == "__main__":
    main()
