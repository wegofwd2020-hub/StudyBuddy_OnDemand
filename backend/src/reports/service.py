"""
backend/src/reports/service.py

Phase 11 teacher reporting dashboard — business logic.

All service functions query underlying tables directly for correctness and
testability. Materialized views (mv_class_summary, mv_student_progress,
mv_feedback_summary) exist as a performance layer — refresh them via
refresh_materialized_views() for production warm reads.

Shared helper:
  _enrolled_ids()       — active enrolled student IDs for a school
  _period_start()       — convert period string to UTC datetime
  _health_tier()        — classify a unit by pass rate + avg attempts
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

import asyncpg

from src.core.subjects import display_subject, resolve_subject_labels
from src.utils.logger import get_logger

log = get_logger("reports")

_STRUGGLE_PASS = 50.0  # below this → struggling (or watch)
_HEALTHY_PASS = 70.0  # at or above this → healthy
_STRUGGLE_ATT = 2.0  # above this → struggling
_HEALTHY_ATT = 1.5  # at or below this → healthy


# ── Helpers ───────────────────────────────────────────────────────────────────


def _period_start(period: str) -> datetime:
    now = datetime.now(UTC)
    if period == "30d":
        return now - timedelta(days=30)
    if period == "term":
        year = now.year if now.month >= 9 else now.year - 1
        return datetime(year, 9, 1, tzinfo=UTC)
    return now - timedelta(days=7)  # default: 7d


def _trend_weeks(period: str) -> int:
    return {"4w": 4, "12w": 12, "term": 16}.get(period, 4)


async def total_units_by_student(
    pool,
    redis,
    students: list[dict],
    school_id: str,
) -> dict[str, int]:
    """Map `student_id` -> how many units they are actually served, across every package.

    Fixes #638. Both report sites previously counted units with

        WHERE c.grade = <student grade> AND c.is_default

    which sums EVERY default curriculum at that grade. Since Epic 8 a grade has
    one default per stream, so a Grade 11 student was measured against STEM +
    Commerce + Humanities + Science together: 19 + 6 + 2 + 29 = 56. Grades with a
    single curriculum (8, 10) read correctly by accident, which is why it
    survived — the bug is invisible in exactly the grades most testing uses.

    The denominator now comes from `resolve_curriculum_ids()`, the same
    resolution that decides which content the student is served (school-owned →
    classroom packages → `default-{year}-g{grade}`), summed across every package
    because they are additive (#651).

    Deliberately NOT re-expressed as SQL. Re-deriving the curriculum with a
    simpler query is pitfall #31 exactly: `get_curriculum_tree` did that and
    quietly served stream students another stream's subjects. One resolver,
    called by everything, is the point — a second copy drifts silently and the
    symptom appears somewhere else entirely.

    Resolution is Redis-cached per student, and unit counts are fetched in one
    query for the distinct curricula rather than per student.
    """
    from src.content.service import resolve_curriculum_ids

    if not students:
        return {}

    # A classroom's packages are ADDITIVE (#651), so a student's denominator is
    # the sum across every package — not whichever one an arbitrary pick
    # returned. Getting this wrong is how "5/56" happened twice already
    # (#638 summed unrelated streams, #650 counted a fork holding no units).
    resolved: dict[str, list[str]] = {}
    for row in students:
        sid = str(row["student_id"])
        resolved[sid] = await resolve_curriculum_ids(
            sid,
            row["grade"],
            pool,
            redis,
            school_id=school_id,
        )

    async with pool.acquire() as conn:
        await conn.execute("SELECT set_config('app.current_school_id', $1, false)", school_id)
        # Count against the curriculum that actually HOLDS the units.
        #
        # A school FORK carries no rows in `curriculum_units` — they live under
        # its `source_curriculum_id`, which is why content serving swaps
        # fork -> source before reading (resolve_content_curriculum). Counting
        # the fork directly returns zero, so a student on a forked curriculum
        # went from a wrong denominator to an impossible one. Caught on the demo
        # minutes after #638 shipped: Venky_Gr11 resolves through a classroom
        # package to a fork with 0 own units and 20 under default-2026-g8.
        counts = await conn.fetch(
            """
            SELECT c.curriculum_id,
                   COALESCE(
                       -- the curriculum's own units, if it has any ...
                       NULLIF((SELECT COUNT(*) FROM curriculum_units own
                               WHERE own.curriculum_id = c.curriculum_id), 0),
                       -- ... otherwise the source it was forked from
                       (SELECT COUNT(*) FROM curriculum_units src
                        WHERE src.curriculum_id = c.source_curriculum_id),
                       0
                   ) AS units
            FROM curricula c
            WHERE c.curriculum_id = ANY($1::text[])
            """,
            sorted({cid for ids in resolved.values() for cid in ids}),
        )
    by_curriculum = {r["curriculum_id"]: r["units"] for r in counts}
    return {sid: sum(by_curriculum.get(cid, 0) for cid in ids) for sid, ids in resolved.items()}


async def cohort_unit_ids(
    conn: asyncpg.Connection,
    pool,
    redis,
    school_id: str,
    allowed_grades: list[int] | None = None,
    student_ids: list[str] | None = None,
) -> set[str]:
    """Every unit in the curricula this school's students are actually served.

    The catalog that "no activity" has to be measured against (#590). Both
    metrics that used the name were ungrounded: the overview compared two
    activity sets to each other, and curriculum health only ever saw units that
    already had a session — so the report meant to surface coverage gaps was
    blind to the units nobody had opened.

    Resolution goes through the shared resolver and the fork -> source rule, the
    same path as `total_units_by_student`, so the catalog matches what the
    students are actually served rather than what their grade nominally implies.
    Every package counts, since they are additive (#651) — measuring coverage
    against one of a classroom's three packages would report the other two as
    entirely untouched.

    `student_ids` restricts the catalog to an ALREADY-NARROWED cohort. Grade is
    expressible as a column predicate and stream is not -- a stream lives on the
    resolved curriculum, so the cohort has to be narrowed first and the catalog
    built from what is left. Without this the catalog stays wide while the rows
    narrow, and every other stream's units are reported as "no activity": the
    filter would manufacture the coverage gaps this catalog exists to measure
    honestly. Same trap the `cohort_grades` comment in `get_curriculum_health`
    describes, one axis over.
    """
    from src.content.service import resolve_curriculum_ids, served_units

    rows = await conn.fetch(
        """
        SELECT student_id::text AS student_id, grade
        FROM school_enrolments
        WHERE school_id = $1 AND status = 'active' AND student_id IS NOT NULL
          AND ($2::smallint[] IS NULL OR grade = ANY($2::smallint[]))
          AND ($3::uuid[] IS NULL OR student_id = ANY($3::uuid[]))
        """,
        uuid.UUID(school_id),
        allowed_grades,
        [uuid.UUID(s) for s in student_ids] if student_ids is not None else None,
    )
    if not rows:
        return set()

    curricula: set[str] = set()
    for row in rows:
        curricula.update(
            await resolve_curriculum_ids(
                row["student_id"], row["grade"], pool, redis, school_id=school_id
            )
        )

    async with pool.acquire() as conn2:
        await conn2.execute("SELECT set_config('app.current_school_id', $1, false)", school_id)
        unit_rows = await served_units(conn2, list(curricula))
    return {r["unit_id"] for r in unit_rows}


async def _enrolled_ids(
    conn: asyncpg.Connection,
    school_id: str,
    allowed_grades: list[int] | None = None,
) -> list[str]:
    """Return active enrolled student UUIDs (as strings) for a school.

    `allowed_grades` narrows the cohort to the grades the caller is entitled to
    (#576). `None` means no restriction — a `school_admin`, who is a teacher
    superset under ADR-005, or an internal caller with no teacher context.

    This is the single place five of the six aggregate reports get their cohort
    from (overview, unit, curriculum-health, feedback, trends), so scoping here
    scopes all of them at once rather than repeating the filter per endpoint.
    `get_at_risk_students` builds its own `enrolled` CTE and is scoped
    separately.

    An EMPTY list is meaningful and distinct from None: a teacher with no grade
    assignments has no cohort and must see no students, rather than every
    student. Callers must pass None to mean "unrestricted".
    """
    rows = await conn.fetch(
        """
        SELECT student_id::text
        FROM school_enrolments
        WHERE school_id = $1 AND status = 'active' AND student_id IS NOT NULL
          AND ($2::smallint[] IS NULL OR grade = ANY($2::smallint[]))
        """,
        uuid.UUID(school_id),
        allowed_grades,
    )
    return [r["student_id"] for r in rows]


async def _cohort_grades(
    conn: asyncpg.Connection,
    school_id: str,
    allowed_grades: list[int] | None = None,
) -> list[int]:
    """Grades with at least one active enrolment, within the caller's scope.

    This is what a grade PICKER may offer. It is deliberately derived from the
    caller's PERMISSION scope (`allowed_grades`) and never from whatever grade
    is currently selected: a selector whose options come from its own filtered
    result narrows to one option on first use and cannot be widened again
    without a reload. The rows in a report answer "what did grade 8 do"; this
    answers "which grades may you ask about", and they are different cohorts.

    Grades with no enrolments are omitted because picking one could only ever
    return an empty report — the picker should not offer a dead end. A grade
    whose students exist but have no ACTIVITY is still offered: that is a real
    and interesting answer, not an empty one.
    """
    rows = await conn.fetch(
        """
        SELECT DISTINCT grade
        FROM school_enrolments
        WHERE school_id = $1 AND status = 'active' AND student_id IS NOT NULL
          AND grade IS NOT NULL
          AND ($2::smallint[] IS NULL OR grade = ANY($2::smallint[]))
        ORDER BY grade
        """,
        uuid.UUID(school_id),
        allowed_grades,
    )
    return [r["grade"] for r in rows]


# The bucket for a student whose curricula carry no stream. NOT a stream code --
# it can never collide with one because migration 0045's registry is a table of
# real codes and this is not in it.
UNSTREAMED = "unstreamed"


async def _streams_by_student(
    conn: asyncpg.Connection,
    pool,
    redis,
    school_id: str,
    allowed_grades: list[int] | None = None,
) -> dict[str, set[str]]:
    """`student_id` -> the stream codes that student is actually taught.

    A stream is a property of the CURRICULUM (migration 0044's
    `curricula.stream_code`), not of the student: `students.stream` exists but
    nothing has ever written it, and routing goes through classroom packages. So
    a student's stream is whatever their resolved curricula say it is.

    Resolution goes through `resolve_curriculum_ids` -- the same resolver that
    decides which content they are served -- for the reason spelled out in
    `_units_served`: a second, simpler re-derivation is pitfall #31 exactly, and
    drifts silently. It is Redis-cached per student, so this is cheap on repeat.

    A SET, not a value. Classroom packages are additive (#651), so a student can
    sit in more than one stream, and collapsing that to "their stream" would
    silently drop them from one of the two reports they belong in.

    A school FORK carries no `stream_code` of its own -- its units, and its
    identity, live under `source_curriculum_id` (#650). Falling back to the
    source is what stops every forked commerce class reading as unstreamed.

    Students whose curricula resolve to no stream at all get `UNSTREAMED` rather
    than an empty set, so they are filterable instead of invisible.
    """
    from src.content.service import resolve_curriculum_ids

    rows = await conn.fetch(
        """
        SELECT student_id::text AS sid, grade
        FROM school_enrolments
        WHERE school_id = $1 AND status = 'active' AND student_id IS NOT NULL
          AND ($2::smallint[] IS NULL OR grade = ANY($2::smallint[]))
        """,
        uuid.UUID(school_id),
        allowed_grades,
    )
    if not rows:
        return {}

    resolved: dict[str, list[str]] = {}
    for r in rows:
        resolved[r["sid"]] = await resolve_curriculum_ids(
            r["sid"], r["grade"], pool, redis, school_id=school_id
        )

    every_id = sorted({cid for ids in resolved.values() for cid in ids})
    if not every_id:
        return {sid: {UNSTREAMED} for sid in resolved}

    stream_rows = await conn.fetch(
        """
        SELECT c.curriculum_id,
               COALESCE(c.stream_code, src.stream_code) AS stream_code
        FROM curricula c
        LEFT JOIN curricula src ON src.curriculum_id = c.source_curriculum_id
        WHERE c.curriculum_id = ANY($1::text[])
        """,
        every_id,
    )
    stream_of = {r["curriculum_id"]: r["stream_code"] for r in stream_rows}

    out: dict[str, set[str]] = {}
    for sid, ids in resolved.items():
        codes = {stream_of.get(cid) for cid in ids}
        codes.discard(None)
        out[sid] = codes or {UNSTREAMED}
    return out


async def _grades_by_unit(conn: asyncpg.Connection, unit_ids: Iterable[str]) -> dict[str, int]:
    """`unit_id` -> the grade its curriculum is for.

    Needed to GROUP report rows by grade (#773, #776). A unit's grade is not on
    `curriculum_units`; it is a property of the curriculum that holds it.

    `DISTINCT ON` because the same unit_id can appear under more than one
    curriculum — a school fork shares its source's unit ids — and a fan-out here
    would duplicate rows in the caller's grouped output. Lowest grade wins so the
    choice is deterministic rather than plan-dependent; in practice the
    candidates agree, because a fork is of one grade's curriculum.
    """
    ids = [u for u in dict.fromkeys(unit_ids) if u]
    if not ids:
        return {}
    rows = await conn.fetch(
        """
        SELECT DISTINCT ON (cu.unit_id) cu.unit_id, c.grade
        FROM curriculum_units cu
        JOIN curricula c ON c.curriculum_id = cu.curriculum_id
        WHERE cu.unit_id = ANY($1::text[]) AND c.grade IS NOT NULL
        ORDER BY cu.unit_id, c.grade
        """,
        ids,
    )
    return {r["unit_id"]: r["grade"] for r in rows}


async def _curricula_by_unit(conn: asyncpg.Connection, unit_ids: Iterable[str]) -> dict[str, str]:
    """`unit_id` -> the curriculum whose `curriculum_units` hold it (#762).

    The row is the entry point to quiz answer review, whose page route is
    `/school/content/{curriculum_id}/units/{unit_id}/answers`. A unit id alone
    is ambiguous once a school has a fork, so the link needs the curriculum —
    and this report is, on the demo, the ONLY workable entry point, because no
    curriculum any class uses is adopted.

    It resolves to the SOURCE, never to a school's fork, and that is deliberate
    on both sides:

      * a fork carries no `curriculum_units` rows of its own — its units live
        under `source_curriculum_id` (`content/service.served_units`, #650) — so
        a per-unit mapping simply has no fork row to find;
      * `answer_review_service._resolve_ownership` documents the platform id as
        what this report sends, and looks the school's fork up from it, so a
        school that owns one still reviews its own questions.

    `DISTINCT ON` for the reason `_grades_by_unit` gives (one unit id can sit
    under more than one curriculum), preferring a PLATFORM curriculum so the id
    is the one the content store and every `stable_question_id` are keyed by,
    with the id itself as the deterministic tiebreak.
    """
    ids = [u for u in dict.fromkeys(unit_ids) if u]
    if not ids:
        return {}
    rows = await conn.fetch(
        """
        SELECT DISTINCT ON (cu.unit_id) cu.unit_id, cu.curriculum_id
        FROM curriculum_units cu
        JOIN curricula c ON c.curriculum_id = cu.curriculum_id
        WHERE cu.unit_id = ANY($1::text[])
        ORDER BY cu.unit_id, (c.owner_type <> 'platform'), cu.curriculum_id
        """,
        ids,
    )
    return {r["unit_id"]: r["curriculum_id"] for r in rows}


async def _streams_by_unit(conn: asyncpg.Connection, unit_ids: Iterable[str]) -> dict[str, str]:
    """`unit_id` -> the stream of the curriculum that holds it (#772).

    The unit-level twin of `_streams_by_student`, with the same two rules so a
    row's label always matches the chip that selects it:

      * A school FORK carries no `stream_code`; it inherits its source's.
      * No stream at all is `UNSTREAMED`, never NULL — a real bucket, because
        school-owned content has no stream and never will.

    `DISTINCT ON` for the reason `_grades_by_unit` gives (a fork shares its
    source's unit ids). A streamed candidate beats an unstreamed one, so a unit
    held by both a Commerce source and its stream-less fork reads Commerce.
    """
    ids = [u for u in dict.fromkeys(unit_ids) if u]
    if not ids:
        return {}
    rows = await conn.fetch(
        """
        SELECT DISTINCT ON (cu.unit_id)
               cu.unit_id,
               COALESCE(c.stream_code, src.stream_code) AS stream_code
        FROM curriculum_units cu
        JOIN curricula c ON c.curriculum_id = cu.curriculum_id
        LEFT JOIN curricula src ON src.curriculum_id = c.source_curriculum_id
        WHERE cu.unit_id = ANY($1::text[])
        ORDER BY cu.unit_id,
                 COALESCE(c.stream_code, src.stream_code) IS NULL,
                 COALESCE(c.stream_code, src.stream_code)
        """,
        ids,
    )
    found = {r["unit_id"]: r["stream_code"] for r in rows}
    return {u: found.get(u) or UNSTREAMED for u in ids}


async def _unit_refs(conn: asyncpg.Connection, unit_ids: Iterable[str]) -> list[dict]:
    """Turn bare unit ids into rows a reader can group and act on (#773).

    The overview reported `units_with_struggles` and `units_no_activity` as
    lists of raw ids -- "G8-MATH-002" -- so the screen showed a teacher a code
    to decode, and nothing on the row said which grade or subject it belonged
    to. Grouping by grade was not merely unimplemented; it was not expressible.

    Subject goes through `resolve_subject_labels` / `display_subject`, the same
    path the other two reports use, because `curriculum_units.subject` holds a
    CODE for every stream curriculum (pitfall #32) and one column speaking two
    vocabularies is exactly what #755's predecessor complained about.

    An id with no `curriculum_units` row keeps its id as the name and reports
    `grade: None` rather than being dropped: an unresolvable unit is still a
    real coverage gap, and silently shortening the list would understate it.

    Sorted by (grade, subject, unit_id) so the caller's grouping starts from a
    deterministic order rather than whatever the planner returned -- the same
    reason `get_student_dashboard`'s "up next" had to be ordered (#733).
    """
    ids = [u for u in dict.fromkeys(unit_ids) if u]
    if not ids:
        return []

    rows = await conn.fetch(
        """
        SELECT DISTINCT ON (cu.unit_id)
               cu.unit_id, cu.unit_name, cu.subject, c.grade
        FROM curriculum_units cu
        JOIN curricula c ON c.curriculum_id = cu.curriculum_id
        WHERE cu.unit_id = ANY($1::text[])
        ORDER BY cu.unit_id, c.grade
        """,
        ids,
    )
    by_id = {r["unit_id"]: r for r in rows}
    labels = await resolve_subject_labels(conn, ids)

    out: list[dict] = []
    for unit_id in ids:
        row = by_id.get(unit_id)
        out.append(
            {
                "unit_id": unit_id,
                "unit_name": (row["unit_name"] if row else None) or unit_id,
                "subject": display_subject(labels, unit_id, row["subject"] if row else ""),
                "grade": row["grade"] if row else None,
            }
        )
    # None grade sorts last: an unresolvable unit belongs in "Other", after every
    # real grade, not before Grade 5.
    out.sort(key=lambda u: (u["grade"] is None, u["grade"] or 0, u["subject"], u["unit_id"]))
    return out


def _health_tier(pass_rate: float, avg_attempts: float, has_activity: bool) -> str:
    if not has_activity:
        return "no_activity"
    if pass_rate >= _HEALTHY_PASS and avg_attempts <= _HEALTHY_ATT:
        return "healthy"
    if pass_rate < _STRUGGLE_PASS or avg_attempts > _STRUGGLE_ATT:
        return "struggling"
    return "watch"


def _recommended_action(tier: str) -> str:
    return {
        "healthy": "none",
        "watch": "review_content",
        "struggling": "report_to_admin",
        "no_activity": "add_class_time",
    }.get(tier, "none")


# ── Report 1: Class Overview ──────────────────────────────────────────────────


async def get_overview(
    conn: asyncpg.Connection,
    school_id: str,
    period: str,
    allowed_grades: list[int] | None = None,
    pool=None,
    redis=None,
    grade: int | None = None,
    subject: str | None = None,
) -> dict:
    """Single-screen class summary for the selected period.

    `allowed_grades` limits the cohort to the caller's assigned grades
    (#576); None means unrestricted (school_admin / internal caller).

    `grade` / `subject` are the reader's own choice WITHIN that entitlement
    (#773), both defaulting to everything.

    They act at different levels and that is deliberate:

      * `grade` narrows the COHORT, so every figure on the screen moves with it
        — the same rule as `get_curriculum_health`, and the reason it is passed
        as a one-element `allowed_grades` rather than applied afterwards.
      * `subject` narrows only the two UNIT LISTS. A subject is a property of a
        unit, not of a student, so "Commerce" cannot mean a different set of
        enrolled students or a different pass rate; applying it to the headline
        tiles would invent a figure the data cannot support.
    """
    start = _period_start(period)
    cohort_grades = [grade] if grade is not None else allowed_grades

    enrolled = await _enrolled_ids(conn, school_id, cohort_grades)
    n_enrolled = len(enrolled)

    if not enrolled:
        return {
            "school_id": school_id,
            "period": period,
            "enrolled_students": 0,
            "active_students_period": 0,
            "active_pct": 0.0,
            "lessons_viewed": 0,
            "quiz_attempts": 0,
            "first_attempt_pass_rate_pct": 0.0,
            "audio_play_rate_pct": 0.0,
            "units_with_struggles": [],
            "units_no_activity": [],
            "unreviewed_feedback_count": 0,
            # Carried even here, or a selection matching nobody is a dead end
            # the reader cannot leave without reloading the page.
            "available_grades": await _cohort_grades(conn, school_id, allowed_grades),
            "selected_grade": grade,
            "available_subjects": [],
            "selected_subject": subject,
        }

    id_uuids = [uuid.UUID(s) for s in enrolled]
    placeholders = ", ".join(f"${i + 2}" for i in range(len(id_uuids)))

    # Active students (any lesson view in period)
    active_row = await conn.fetchrow(
        f"""
        SELECT COUNT(DISTINCT student_id) AS active_students,
               COUNT(*) AS lessons_viewed,
               COUNT(*) FILTER (WHERE audio_played) AS audio_plays
        FROM lesson_views
        WHERE student_id = ANY(ARRAY[{placeholders}]::uuid[])
          AND started_at >= $1
        """,
        start,
        *id_uuids,
    )
    active_students = active_row["active_students"] or 0
    lessons_viewed = active_row["lessons_viewed"] or 0
    audio_plays = active_row["audio_plays"] or 0

    # Quiz attempts + pass rates in period
    quiz_row = await conn.fetchrow(
        f"""
        SELECT
            -- An attempt is a quiz the student actually engaged with (#579).
            -- This counted every row, and a row was written on every quiz-page
            -- load — which is how a school with 8 real attempts read "QUIZ
            -- ATTEMPTS 85". Sessions with no answers that were never completed
            -- are page loads, not attempts.
            --
            -- The pass rates below already filter on `completed`, so they were
            -- never inflated by this and are deliberately left alone: the two
            -- must not be conflated (avg score verified correct on the demo).
            COUNT(*) FILTER (
                WHERE completed
                   OR EXISTS (
                       SELECT 1 FROM progress_answers pa
                       WHERE pa.session_id = progress_sessions.session_id
                   )
            ) AS quiz_attempts,
            ROUND(
                100.0 * COUNT(*) FILTER (WHERE attempt_number = 1 AND passed AND completed)
                -- Denominator counts first-attempt SESSIONS, not distinct
                -- students (#471). School-wide a student has one attempt-1
                -- session per unit, so COUNT(DISTINCT student_id) under-counts
                -- the denominator and the rate blew past 100% (e.g. 500% for
                -- 2 students who each passed ~10 units on the first try).
                / NULLIF(COUNT(*) FILTER (WHERE attempt_number = 1 AND completed), 0),
                1
            ) AS first_attempt_pass_rate_pct
        FROM progress_sessions
        WHERE student_id = ANY(ARRAY[{placeholders}]::uuid[])
          AND started_at >= $1
        """,
        start,
        *id_uuids,
    )
    quiz_attempts = quiz_row["quiz_attempts"] or 0
    pass_rate = float(quiz_row["first_attempt_pass_rate_pct"] or 0)

    # Audio play rate
    audio_rate = round(100.0 * audio_plays / lessons_viewed, 1) if lessons_viewed else 0.0

    # Units with struggle (all time for the school)
    struggle_rows = await conn.fetch(
        f"""
        -- Same correction as get_curriculum_health: attempts-to-pass is the
        -- MINIMUM passing attempt per student, averaged over students — not the
        -- mean attempt number across passing sessions, which counts a retake of
        -- an already-passed unit as evidence the unit is hard. This value drives
        -- the struggle flag below, so the inflation put units on the list for
        -- being popular rather than difficult.
        WITH first_pass AS (
            SELECT unit_id, AVG(first_pass_attempt)::numeric AS avg_att
            FROM (
                SELECT unit_id, student_id, MIN(attempt_number) AS first_pass_attempt
                FROM progress_sessions
                WHERE passed AND completed
                  AND student_id = ANY(ARRAY[{placeholders}]::uuid[])
                  AND started_at >= $1
                GROUP BY unit_id, student_id
            ) per_student
            GROUP BY unit_id
        )
        SELECT ps.unit_id,
               ROUND(
                   -- Per unit the population is STUDENTS, so both sides count distinct
                   -- students. Counting rows in the numerator let one student with
                   -- several completed attempt-1 sessions on a unit exceed 100% (#623).
                   -- Unlike get_curriculum_health this query has no join, so it was
                   -- never inflated by lesson-view fan-out (#625) — it is fixed here
                   -- because the metric is the same and the row/student mismatch is
                   -- wrong either way, not because it was observed misreporting.
                   -- NOTE: the school-wide query above is rows/rows on purpose —
                   -- see the #471 comment there. Do not "unify" them.
                   100.0 * COUNT(DISTINCT ps.student_id) FILTER (WHERE ps.attempt_number = 1 AND ps.passed AND ps.completed)
                   / NULLIF(COUNT(DISTINCT ps.student_id) FILTER (WHERE ps.attempt_number = 1 AND ps.completed), 0),
                   1
               ) AS first_pass_rate,
               ROUND(MAX(fp.avg_att), 1) AS avg_att
        FROM progress_sessions ps
        LEFT JOIN first_pass fp ON fp.unit_id = ps.unit_id
        WHERE ps.student_id = ANY(ARRAY[{placeholders}]::uuid[])
          AND ps.started_at >= $1
        GROUP BY ps.unit_id
        """,
        start,
        *id_uuids,
    )
    struggle_ids = [
        r["unit_id"]
        for r in struggle_rows
        if (
            float(r["first_pass_rate"] or 0) < _STRUGGLE_PASS
            or float(r["avg_att"] or 1) > _STRUGGLE_ATT
        )
    ]

    # Units with NO activity in the period, measured against the real catalog
    # (#590).
    #
    # This used to be (units viewed BEFORE the period) minus (units quizzed
    # DURING it) — "went quiet", not "untouched", and structurally empty
    # whenever no lesson views predate the window. A unit never opened could
    # therefore never appear, which is the one case the card exists for.
    touched_rows = await conn.fetch(
        f"""
        SELECT DISTINCT unit_id FROM lesson_views
        WHERE student_id = ANY(ARRAY[{placeholders}]::uuid[]) AND started_at >= $1
        UNION
        SELECT DISTINCT unit_id FROM progress_sessions
        WHERE student_id = ANY(ARRAY[{placeholders}]::uuid[]) AND started_at >= $1
        """,
        start,
        *id_uuids,
    )
    touched_units = {r["unit_id"] for r in touched_rows}
    catalog = (
        # `cohort_grades`, not `allowed_grades`: the catalog narrows WITH the
        # cohort, or filtering to one grade lists every other grade's units as
        # untouched and the filter manufactures coverage gaps (#773).
        await cohort_unit_ids(conn, pool, redis, school_id, cohort_grades)
        if pool is not None and redis is not None
        else set()
    )
    no_activity_ids = sorted(catalog - touched_units)

    # Decorate both lists with name / subject / grade so the screen can GROUP
    # them (#773) and a teacher reads "Fractions and Decimals — Mathematics"
    # instead of "G8-MATH-002". One call per list, after both are final.
    units_with_struggles = await _unit_refs(conn, struggle_ids)
    units_no_activity = await _unit_refs(conn, no_activity_ids)

    # Subject options come from the units this cohort actually has, BEFORE the
    # subject filter is applied — a picker populated from its own filtered
    # result collapses to the one option chosen and cannot be widened again.
    available_subjects = sorted(
        {u["subject"] for u in (*units_with_struggles, *units_no_activity) if u["subject"]}
    )

    # Subject narrows the two unit lists only; see the docstring for why it
    # cannot touch the headline tiles.
    if subject is not None:
        units_with_struggles = [u for u in units_with_struggles if u["subject"] == subject]
        units_no_activity = [u for u in units_no_activity if u["subject"] == subject]

    # Unreviewed feedback from enrolled students (no $1=start param here)
    fb_placeholders = ", ".join(f"${i + 1}" for i in range(len(id_uuids)))
    feedback_row = await conn.fetchrow(
        f"""
        SELECT COUNT(*) AS cnt FROM feedback
        WHERE student_id = ANY(ARRAY[{fb_placeholders}]::uuid[]) AND NOT reviewed
        """,
        *id_uuids,
    )
    unreviewed = feedback_row["cnt"] or 0

    return {
        "school_id": school_id,
        "period": period,
        "enrolled_students": n_enrolled,
        "active_students_period": active_students,
        "active_pct": round(100.0 * active_students / n_enrolled, 1) if n_enrolled else 0.0,
        "lessons_viewed": lessons_viewed,
        "quiz_attempts": quiz_attempts,
        "first_attempt_pass_rate_pct": pass_rate,
        "audio_play_rate_pct": audio_rate,
        "units_with_struggles": units_with_struggles,
        "units_no_activity": units_no_activity,
        "unreviewed_feedback_count": unreviewed,
        # Picker options describe the PERMISSION scope (grades) and the cohort's
        # real catalog (subjects); the selections are echoed so the client
        # renders its controls from the server's answer rather than its own
        # request, which can be in flight or rejected.
        "available_grades": await _cohort_grades(conn, school_id, allowed_grades),
        "selected_grade": grade,
        "available_subjects": available_subjects,
        "selected_subject": subject,
    }


# ── Report 2: Unit Performance ────────────────────────────────────────────────


async def get_unit_report(
    conn: asyncpg.Connection,
    school_id: str,
    unit_id: str,
    period: str,
    allowed_grades: list[int] | None = None,
) -> dict:
    """Per-unit deep-dive for enrolled students in the period.

    `allowed_grades` limits the cohort to the caller's assigned grades
    (#576); None means unrestricted (school_admin / internal caller).
    """
    start = _period_start(period)
    enrolled = await _enrolled_ids(conn, school_id, allowed_grades)
    n_enrolled = len(enrolled)
    id_uuids = [uuid.UUID(s) for s in enrolled]

    if not enrolled:
        return _empty_unit_report(school_id, unit_id, period)

    placeholders = ", ".join(f"${i + 3}" for i in range(len(id_uuids)))

    # Lesson view stats
    lv_row = await conn.fetchrow(
        f"""
        SELECT
            COUNT(DISTINCT student_id)                          AS students_viewed,
            COUNT(*)                                            AS total_views,
            ROUND(AVG(duration_s)::numeric, 1)                  AS avg_duration_s,
            COUNT(*) FILTER (WHERE audio_played)                AS audio_plays,
            COUNT(*) FILTER (WHERE experiment_viewed)           AS exp_views
        FROM lesson_views
        WHERE unit_id = $1
          AND started_at >= $2
          AND student_id = ANY(ARRAY[{placeholders}]::uuid[])
        """,
        unit_id,
        start,
        *id_uuids,
    )
    students_viewed = lv_row["students_viewed"] or 0
    total_views = lv_row["total_views"] or 0
    avg_duration = float(lv_row["avg_duration_s"] or 0)
    audio_plays = lv_row["audio_plays"] or 0
    exp_views = lv_row["exp_views"] or 0
    audio_rate = round(100.0 * audio_plays / total_views, 1) if total_views else 0.0
    exp_rate = round(100.0 * exp_views / total_views, 1) if total_views else None

    # Quiz stats
    quiz_rows = await conn.fetch(
        f"""
        SELECT student_id::text, attempt_number, score, passed, completed
        FROM progress_sessions
        WHERE unit_id = $1
          AND started_at >= $2
          AND student_id = ANY(ARRAY[{placeholders}]::uuid[])
        """,
        unit_id,
        start,
        *id_uuids,
    )
    students_attempted = len({r["student_id"] for r in quiz_rows if r["completed"]})
    first_pass = sum(
        1 for r in quiz_rows if r["attempt_number"] == 1 and r["passed"] and r["completed"]
    )
    first_attempt_students = len(
        {r["student_id"] for r in quiz_rows if r["attempt_number"] == 1 and r["completed"]}
    )
    pass_rate = (
        round(100.0 * first_pass / first_attempt_students, 1) if first_attempt_students else 0.0
    )

    completed_rows = [r for r in quiz_rows if r["completed"]]
    avg_score = (
        round(
            sum(r["score"] for r in completed_rows if r["score"] is not None) / len(completed_rows),
            1,
        )
        if completed_rows
        else 0.0
    )

    # Average attempts to pass — the FIRST attempt at which each student passed.
    #
    # This took `max()`, i.e. the LAST attempt on which a student passed. A
    # student who passed on attempt 1, retook the unit for practice and passed
    # again on attempt 3 was recorded as having needed 3 attempts to pass. The
    # metric is named "attempts TO PASS": once they have passed, later passes
    # are revision, not difficulty.
    #
    # Reported 2026-09-02 as a unit showing 100% first-attempt pass rate while
    # being coloured "Watch" — the inflated attempt count was what pushed it over
    # the healthy threshold.
    passed_students: dict[str, int] = {}
    for r in quiz_rows:
        if r["passed"] and r["completed"]:
            sid = r["student_id"]
            prev = passed_students.get(sid)
            passed_students[sid] = (
                r["attempt_number"] if prev is None else min(prev, r["attempt_number"])
            )
    avg_att = (
        round(sum(passed_students.values()) / len(passed_students), 1) if passed_students else None
    )

    # Attempt distribution
    att_counts: dict[str, int] = {}
    for r in quiz_rows:
        if r["completed"]:
            sid = r["student_id"]
            att_counts[sid] = max(att_counts.get(sid, 0), r["attempt_number"])
    dist = {"one": 0, "two": 0, "three": 0, "four_plus": 0}
    for v in att_counts.values():
        if v == 1:
            dist["one"] += 1
        elif v == 2:
            dist["two"] += 1
        elif v == 3:
            dist["three"] += 1
        else:
            dist["four_plus"] += 1

    struggle_flag = pass_rate < _STRUGGLE_PASS or (avg_att or 0.0) > _STRUGGLE_ATT

    # Feedback for this unit from enrolled students
    fb_placeholders = ", ".join(f"${i + 2}" for i in range(len(id_uuids)))
    fb_rows = await conn.fetch(
        f"""
        SELECT feedback_id::text, category, rating, message, helpful, content_type, submitted_at
        FROM feedback
        WHERE unit_id = $1
          AND student_id = ANY(ARRAY[{fb_placeholders}]::uuid[])
        ORDER BY submitted_at DESC
        LIMIT 3
        """,
        unit_id,
        *id_uuids,
    )
    fb_count_row = await conn.fetchrow(
        f"""
        SELECT COUNT(*) AS cnt, ROUND(AVG(rating)::numeric, 1) AS avg_rating
        FROM feedback
        WHERE unit_id = $1 AND student_id = ANY(ARRAY[{fb_placeholders}]::uuid[])
        """,
        unit_id,
        *id_uuids,
    )

    return {
        "school_id": school_id,
        "unit_id": unit_id,
        "period": period,
        "students_viewed_lesson": students_viewed,
        "lesson_view_pct": round(100.0 * students_viewed / n_enrolled, 1) if n_enrolled else 0.0,
        "avg_lesson_duration_s": avg_duration,
        "audio_play_rate_pct": audio_rate,
        "experiment_view_pct": exp_rate,
        "students_attempted_quiz": students_attempted,
        "quiz_attempt_pct": round(100.0 * students_attempted / n_enrolled, 1)
        if n_enrolled
        else 0.0,
        "first_attempt_pass_rate_pct": pass_rate,
        "avg_score_pct": avg_score,
        "avg_attempts_to_pass": avg_att,
        "attempt_distribution": dist,
        "struggle_flag": struggle_flag,
        "feedback_count": fb_count_row["cnt"] or 0,
        "avg_rating": float(fb_count_row["avg_rating"]) if fb_count_row["avg_rating"] else None,
        "feedback_summary": [
            {
                "feedback_id": r["feedback_id"],
                "category": r["category"],
                "rating": r["rating"],
                "message": r["message"],
                "submitted_at": r["submitted_at"],
            }
            for r in fb_rows
        ],
    }


def _empty_unit_report(school_id: str, unit_id: str, period: str) -> dict:
    return {
        "school_id": school_id,
        "unit_id": unit_id,
        "period": period,
        "students_viewed_lesson": 0,
        "lesson_view_pct": 0.0,
        "avg_lesson_duration_s": 0.0,
        "audio_play_rate_pct": 0.0,
        "experiment_view_pct": None,
        "students_attempted_quiz": 0,
        "quiz_attempt_pct": 0.0,
        "first_attempt_pass_rate_pct": 0.0,
        "avg_score_pct": 0.0,
        "avg_attempts_to_pass": None,
        "attempt_distribution": {"one": 0, "two": 0, "three": 0, "four_plus": 0},
        "struggle_flag": False,
        "feedback_count": 0,
        "avg_rating": None,
        "feedback_summary": [],
    }


# ── Report 3: Student Progress ────────────────────────────────────────────────


async def get_student_report(
    conn: asyncpg.Connection,
    school_id: str,
    student_id: str,
    pool=None,
    redis=None,
) -> dict:
    """Per-student report card. Raises LookupError if not enrolled.

    `pool` + `redis` let each unit be marked `current` — in a curriculum the
    student is served NOW, per the shared resolver — so activity left over from
    a curriculum their classroom has moved off can be grouped apart (#758).
    Without them every unit reads as current, which is the pre-#758 view.
    """
    # Verify this student is enrolled in the school
    enrol = await conn.fetchrow(
        "SELECT 1 FROM school_enrolments WHERE school_id = $1 AND student_id = $2 AND status = 'active'",
        uuid.UUID(school_id),
        uuid.UUID(student_id),
    )
    if enrol is None:
        raise LookupError(f"student {student_id} not enrolled in school {school_id}")

    # Student basics
    student = await conn.fetchrow(
        "SELECT name, grade, email FROM students WHERE student_id = $1",
        uuid.UUID(student_id),
    )
    if student is None:
        raise LookupError(f"student {student_id} not found")

    # Last active
    last_lv = await conn.fetchval(
        "SELECT MAX(started_at) FROM lesson_views WHERE student_id = $1",
        uuid.UUID(student_id),
    )
    last_ps = await conn.fetchval(
        "SELECT MAX(started_at) FROM progress_sessions WHERE student_id = $1",
        uuid.UUID(student_id),
    )
    last_active = max(filter(None, [last_lv, last_ps]), default=None)

    # Summary
    summary = await conn.fetchrow(
        """
        SELECT
            COUNT(DISTINCT unit_id) FILTER (WHERE passed)                AS units_completed,
            ROUND((AVG(score::float / NULLIF(total_questions, 0)) FILTER (WHERE completed) * 100)::numeric, 1) AS avg_score,
            COUNT(*) FILTER (WHERE attempt_number = 1 AND passed AND completed) AS first_pass,
            COUNT(DISTINCT student_id) FILTER (WHERE attempt_number = 1 AND completed) AS first_att_students
        FROM progress_sessions
        WHERE student_id = $1
        """,
        uuid.UUID(student_id),
    )
    units_completed = summary["units_completed"] or 0
    avg_score = float(summary["avg_score"] or 0)
    # Recalculate first attempt pass rate properly
    first_att_row = await conn.fetchrow(
        """
        SELECT
            COUNT(*) FILTER (WHERE attempt_number = 1 AND passed AND completed) AS passed,
            COUNT(*) FILTER (WHERE attempt_number = 1 AND completed) AS total
        FROM progress_sessions
        WHERE student_id = $1
        """,
        uuid.UUID(student_id),
    )
    first_pass_rate = (
        round(100.0 * (first_att_row["passed"] or 0) / (first_att_row["total"] or 1), 1)
        if (first_att_row["total"] or 0) > 0
        else 0.0
    )

    # Total time.
    #
    # Every lesson_views row for this student, which is now exactly the set the
    # per-unit column sums over — so the tile and the column below it are the
    # same quantity at two grains, and adding the column up reaches the tile.
    # Before, the tile summed every unit while the table only listed units with a
    # quiz session, and the column held averages, so the two could not agree by
    # any arithmetic a teacher might try.
    #
    # NULL durations (a view whose end beacon never arrived) are skipped by SUM
    # on both sides, so they cannot make one side larger than the other.
    time_row = await conn.fetchrow(
        "SELECT COALESCE(SUM(duration_s), 0)::int AS total_s FROM lesson_views WHERE student_id = $1",
        uuid.UUID(student_id),
    )
    total_time = time_row["total_s"] or 0

    # Units in progress (lesson viewed but not yet passed)
    in_progress_row = await conn.fetchrow(
        """
        SELECT COUNT(DISTINCT lv.unit_id) AS cnt
        FROM lesson_views lv
        LEFT JOIN (
            SELECT unit_id FROM progress_sessions
            WHERE student_id = $1 AND passed
        ) ps ON ps.unit_id = lv.unit_id
        WHERE lv.student_id = $1 AND ps.unit_id IS NULL
        """,
        uuid.UUID(student_id),
    )
    units_in_progress = in_progress_row["cnt"] or 0

    # Per-unit breakdown.
    #
    # Grouped by unit_id ONLY (not ps.subject, issue: duplicate unit rows).
    # progress_sessions.subject is a raw stored value that can legitimately
    # differ across sessions for the SAME unit — pre-#524 sessions stored the
    # "unknown" sentinel, later sessions store the real subject code — while
    # the response's display subject is resolved from unit_id alone
    # (resolve_subject_labels / display_subject, below). Grouping on the raw
    # column produced two rows sharing an identical resolved display label,
    # which is exactly the "same unit shown twice" bug a QA tester reported.
    # MAX(ps.subject) just picks a representative raw value for the fallback
    # path in display_subject() — it is never the value actually shown when a
    # curriculum-derived label exists.
    # Each side is aggregated to one row per unit BEFORE they meet, then joined
    # FULL OUTER. Two separate defects made the numbers on this screen impossible
    # to reconcile, and both are fixed by that shape.
    #
    # 1. The "Time" column was AVG(lv.duration_s) — an average presented under a
    #    heading that reads as a total, beneath a "Reading time" tile that is a
    #    SUM. A student who read one lesson three times for five minutes each
    #    showed "5m" while contributing 15m to the tile. No amount of adding the
    #    column up could ever reach the number above it. It is now the SUM of
    #    that unit's view durations, which is the same quantity the tile totals.
    #
    #    (The old LEFT JOIN did NOT distort the average, despite looking like the
    #    #625 fan-out: within one (student, unit) group the join is a uniform
    #    cartesian, so every view repeats the same number of times and AVG is
    #    unchanged. It cost rows, not correctness. SUM would not have been so
    #    lucky — hence aggregating first rather than switching the function.)
    #
    # 2. The table read FROM progress_sessions, so a unit the student READ but
    #    never took a quiz on had no row at all — while its minutes were still
    #    inside the "Reading time" tile and it was still counted by
    #    `units_in_progress`, which comes from lesson_views. So the tiles counted
    #    units the table refused to show. Same correction migration 0065 made to
    #    `mv_student_curriculum_progress`, for the same reason: "reached the unit"
    #    is the honest population, not "started a quiz on it".
    unit_rows = await conn.fetch(
        """
        WITH s AS (
            SELECT
                unit_id,
                MAX(subject)                                     AS subject,
                MAX(attempt_number)                              AS quiz_attempts,
                -- best_score is a PERCENTAGE (issue #463): score is a raw
                -- question count, so divide by total_questions. NULLIF guards
                -- divide-by-zero.
                MAX((score::float / NULLIF(total_questions, 0)) * 100)
                    FILTER (WHERE completed AND score IS NOT NULL
                                  AND total_questions > 0)       AS best_score,
                BOOL_OR(passed)                                  AS passed
            FROM progress_sessions
            WHERE student_id = $1
            GROUP BY unit_id
        ),
        v AS (
            SELECT
                unit_id,
                COUNT(*)                                         AS view_count,
                COALESCE(SUM(duration_s), 0)::int                AS total_duration_s
            FROM lesson_views
            WHERE student_id = $1
            GROUP BY unit_id
        )
        SELECT
            COALESCE(s.unit_id, v.unit_id)                       AS unit_id,
            s.subject                                            AS subject,
            COALESCE(s.quiz_attempts, 0)                         AS quiz_attempts,
            s.best_score                                         AS best_score,
            COALESCE(s.passed, FALSE)                            AS passed,
            COALESCE(v.view_count, 0) > 0                        AS lesson_viewed,
            COALESCE(v.total_duration_s, 0)                      AS total_duration_s
        FROM s
        FULL OUTER JOIN v ON v.unit_id = s.unit_id
        ORDER BY 1
        """,
        uuid.UUID(student_id),
    )

    # Get unit_names from curriculum_units
    unit_ids = [r["unit_id"] for r in unit_rows]
    unit_names: dict[str, str] = {}
    if unit_ids:
        name_rows = await conn.fetch(
            "SELECT unit_id, unit_name FROM curriculum_units WHERE unit_id = ANY($1::text[])",
            unit_ids,
        )
        unit_names = {r["unit_id"]: r["unit_name"] for r in name_rows if r["unit_name"]}

    # Resolve human-readable subject names (issue #462).
    subject_labels = await resolve_subject_labels(conn, unit_ids)

    # Which of these units the student is taught NOW (#758).
    #
    # Venki: a Commerce student's "Unit progress" listed Engineering and
    # Mathematics & Technology. The rows were real — that student had been
    # served G11 STEM and then G5 STEM before the classroom was moved onto
    # Commerce — but a table built from activity cannot tell "working on" from
    # "worked on once, somewhere else". Rows are marked rather than dropped:
    # they are educational records, and "Reading time" above must still equal
    # the sum of this column, so hiding rows would break that on screen.
    current_units: set[str] | None = None
    if pool is not None and redis is not None:
        from src.content.service import resolve_curriculum_ids, served_units

        try:
            cids = await resolve_curriculum_ids(
                student_id, int(student["grade"] or 0), pool, redis, school_id=school_id
            )
            current_units = {r["unit_id"] for r in await served_units(conn, cids)}
        except Exception as exc:  # pragma: no cover - grouping is best-effort
            log.warning("student_report_current_units_failed", error=str(exc))

    per_unit = [
        {
            "unit_id": r["unit_id"],
            "unit_name": unit_names.get(r["unit_id"]),
            "subject": display_subject(subject_labels, r["unit_id"], r["subject"]),
            "lesson_viewed": bool(r["lesson_viewed"]),
            "quiz_attempts": r["quiz_attempts"] or 0,
            "best_score": min(100.0, round(float(r["best_score"]), 1))
            if r["best_score"] is not None
            else None,
            "passed": bool(r["passed"]),
            "total_duration_s": int(r["total_duration_s"] or 0),
            "current": current_units is None or r["unit_id"] in current_units,
        }
        for r in unit_rows
    ]

    # Strongest / needs-attention subject (keyed on the resolved display name)
    # Current units only (#758): "Needs attention: Engineering" names a subject a
    # Commerce student is no longer taught, which is advice they cannot act on.
    subj_scores: dict[str, list[float]] = {}
    for r in unit_rows:
        if current_units is not None and r["unit_id"] not in current_units:
            continue
        s = display_subject(subject_labels, r["unit_id"], r["subject"])
        if r["best_score"] is not None:
            subj_scores.setdefault(s, []).append(min(100.0, float(r["best_score"])))
    subj_avg = {s: sum(v) / len(v) for s, v in subj_scores.items() if v}
    strongest = max(subj_avg, key=subj_avg.__getitem__) if subj_avg else None
    alert_settings = await get_alert_settings(conn, school_id)
    weak_below = alert_settings["pass_rate_threshold"]
    needs_att = sorted(
        (s for s, avg in subj_avg.items() if avg < weak_below),
        key=subj_avg.__getitem__,
    )

    return {
        "school_id": school_id,
        "student_id": student_id,
        "student_name": student["name"],
        "grade": student["grade"],
        "last_active": last_active,
        "units_completed": units_completed,
        "units_in_progress": units_in_progress,
        "first_attempt_pass_rate_pct": first_pass_rate,
        "overall_avg_score_pct": avg_score,
        "total_time_spent_s": total_time,
        "per_unit": per_unit,
        "strongest_subject": strongest,
        "needs_attention_subjects": needs_att,
    }


# ── Report 4: Curriculum Health ───────────────────────────────────────────────


async def get_curriculum_health(
    conn: asyncpg.Connection,
    school_id: str,
    allowed_grades: list[int] | None = None,
    pool=None,
    redis=None,
    grade: int | None = None,
    stream: str | None = None,
) -> dict:
    """All units ranked by health tier.

    `allowed_grades` limits the cohort to the caller's assigned grades
    (#576); None means unrestricted (school_admin / internal caller).

    `grade` is the teacher's own CHOICE within that entitlement — the report
    filter a tester asked for, defaulting to all grades. It narrows; it never
    widens. The router rejects a grade outside `allowed_grades` before we get
    here, and passing it as a one-element list rather than replacing
    `allowed_grades` keeps that impossible to get wrong by refactor: the value
    flows through the SAME parameter every other scoping rule already uses,
    so nothing downstream needs to know a selection happened.

    The two scopes in the response are deliberately different:
      * `units` and every count       — the SELECTED grade
      * `available_grades`            — everything the caller MAY select
    See `_cohort_grades` for why the picker must not read its options off its
    own filtered result.
    """
    available_grades = await _cohort_grades(conn, school_id, allowed_grades)
    cohort_grades = [grade] if grade is not None else allowed_grades

    # Streams the caller MAY select, on the same rule as `available_grades`:
    # derived from the permission scope, never from the filtered result, or the
    # picker collapses to its own selection and cannot be widened again.
    #
    # Computed against `allowed_grades` rather than `cohort_grades` for exactly
    # that reason -- narrowing to Grade 11 must not remove Commerce from the
    # stream picker.
    streams_by_student: dict[str, set[str]] = {}
    available_streams: list[str] = []
    if pool is not None and redis is not None:
        streams_by_student = await _streams_by_student(conn, pool, redis, school_id, allowed_grades)
        available_streams = sorted({s for codes in streams_by_student.values() for s in codes})

    enrolled = await _enrolled_ids(conn, school_id, cohort_grades)

    # A stream selection narrows the COHORT, like a grade selection does, so the
    # pass rates and scores are measured over that stream's students. It narrows
    # the unit rows as well, further down (#793), with the counts rebuilt from
    # them — the cohort alone let a student who changed stream carry their
    # earlier stream's units into this one.
    if stream is not None and streams_by_student:
        enrolled = [s for s in enrolled if stream in streams_by_student.get(s, set())]

    if not enrolled:
        return {
            "school_id": school_id,
            "total_units": 0,
            "healthy_count": 0,
            "watch_count": 0,
            "struggling_count": 0,
            "no_activity_count": 0,
            # Carried even here, or a grade that happens to have no enrolled
            # students becomes a dead end: the picker would come back empty and
            # the teacher could not get back to "All grades" without a reload.
            "available_grades": available_grades,
            "selected_grade": grade,
            # Same reason as available_grades above: a stream with no enrolled
            # students must not be a dead end the teacher cannot get back out of.
            "available_streams": available_streams,
            "selected_stream": stream,
            "units": [],
        }

    id_uuids = [uuid.UUID(s) for s in enrolled]
    placeholders = ", ".join(f"${i + 1}" for i in range(len(id_uuids)))

    # All units these students have interacted with.
    #
    # Grouped by unit_id ONLY — see the identical comment in get_student_report
    # above. Here it matters even more: this query aggregates across MANY
    # students, so grouping on the raw (possibly-"unknown") subject silently
    # split a single unit's health stats into two partial rows — each with its
    # own (wrong, partial) pass rate / avg score / avg attempts — and inflated
    # total_units / healthy_count / watch_count / struggling_count by double-
    # counting the unit. MAX(ps.subject) is only a FALLBACK for display_subject
    # below — see the resolution step after the untouched-unit merge.
    rows = await conn.fetch(
        f"""
        -- Attempts-to-pass, computed per STUDENT before being averaged.
        --
        -- This used to be AVG(attempt_number) FILTER (WHERE passed) taken across
        -- session rows, which is the mean attempt number among PASSES, not the
        -- attempts a student needed to pass. A student who passed on attempt 1,
        -- retook for practice and passed again on attempt 3 contributed
        -- AVG(1, 3) = 2.0.
        --
        -- On the demo that produced a unit reading 100% first-attempt pass rate
        -- and 2.00 attempts-to-pass simultaneously — arithmetically impossible,
        -- and enough to push it from "healthy" (attempts <= 1.5) into "watch",
        -- which is what a tester reported as a 100% bar coloured orange.
        --
        -- MIN per (unit, student) first, then AVG over students. Nesting the two
        -- aggregates directly is not allowed, hence the CTE; it yields one row
        -- per unit, so joining it adds no fan-out (#625).
        WITH first_pass AS (
            SELECT unit_id, ROUND(AVG(first_pass_attempt)::numeric, 1) AS avg_att
            FROM (
                SELECT unit_id, student_id, MIN(attempt_number) AS first_pass_attempt
                FROM progress_sessions
                WHERE passed AND completed
                  AND student_id = ANY(ARRAY[{placeholders}]::uuid[])
                GROUP BY unit_id, student_id
            ) per_student
            GROUP BY unit_id
        )
        SELECT
            ps.unit_id,
            MAX(ps.subject)                                    AS subject,
            ROUND(
                -- Both sides count distinct students: per unit the population is
                -- STUDENTS, not session rows (#623).
                100.0 * COUNT(DISTINCT ps.student_id) FILTER (WHERE ps.attempt_number = 1 AND ps.passed AND ps.completed)
                / NULLIF(COUNT(DISTINCT ps.student_id) FILTER (WHERE ps.attempt_number = 1 AND ps.completed), 0),
                1
            )                                                   AS first_pass_rate,
            ROUND((AVG(ps.score::float / NULLIF(ps.total_questions, 0)) FILTER (WHERE ps.completed) * 100)::numeric, 1) AS avg_score,
            MAX(fp.avg_att)                                     AS avg_att,
            BOOL_OR(lv.viewed)                                  AS has_lesson_view
        FROM progress_sessions ps
        LEFT JOIN first_pass fp ON fp.unit_id = ps.unit_id
        -- Collapse lesson views to at most ONE row per (student, unit) BEFORE
        -- joining (issue #625). Joining `lesson_views` directly fanned each quiz
        -- session out into one row per view, so a student who opened the lesson
        -- N times was counted N times by every row-based aggregate here:
        --
        --   * the pass-rate numerator counted joined rows against distinct
        --     students and reported 200% / 300% / 800% — this was the actual
        --     cause of #623, which was fixed by making both sides DISTINCT
        --     (immune to fan-out) while the wrong cause was recorded;
        --   * AVG(score) and AVG(attempt_number) are NOT immune, and still
        --     weighted each student by their lesson-view count — the reason a
        --     struggling student who re-read the lesson less could be averaged
        --     away by a strong one who re-read it more.
        --
        -- Same defect and same remedy as #464 in analytics/service.py. Joining
        -- on (student_id, unit_id) keeps the original meaning of has_lesson_view:
        -- "a student with a session on this unit also viewed its lesson".
        LEFT JOIN (
            SELECT student_id, unit_id, TRUE AS viewed
            FROM lesson_views
            WHERE student_id = ANY(ARRAY[{placeholders}]::uuid[])
            GROUP BY student_id, unit_id
        ) lv ON lv.student_id = ps.student_id AND lv.unit_id = ps.unit_id
        WHERE ps.student_id = ANY(ARRAY[{placeholders}]::uuid[])
        GROUP BY ps.unit_id
        ORDER BY ps.unit_id
        """,
        *id_uuids,
    )

    # Get unit_names
    unit_ids = [r["unit_id"] for r in rows]
    unit_names: dict[str, str] = {}
    if unit_ids:
        name_rows = await conn.fetch(
            "SELECT unit_id, unit_name FROM curriculum_units WHERE unit_id = ANY($1::text[])",
            unit_ids,
        )
        unit_names = {r["unit_id"]: r["unit_name"] for r in name_rows if r["unit_name"]}

    # Feedback summary per unit
    fb_rows = await conn.fetch(
        f"""
        SELECT unit_id,
               COUNT(*) AS fb_count,
               ROUND(AVG(rating)::numeric, 1) AS avg_rating
        FROM feedback
        WHERE student_id = ANY(ARRAY[{placeholders}]::uuid[]) AND unit_id IS NOT NULL
        GROUP BY unit_id
        """,
        *id_uuids,
    )
    fb_map = {r["unit_id"]: r for r in fb_rows}

    # Units nobody has touched never appear in `rows`, because those come
    # `FROM progress_sessions` — so the report designed to surface coverage gaps
    # was blind to exactly the units that represent one (#590). Merge the
    # school's real catalog in, so an untouched unit is REPORTED as untouched
    # rather than silently missing from `total_units` and every tier count.
    catalog = (
        # `cohort_grades`, not `allowed_grades` — the catalog has to narrow with
        # the cohort. Leaving it wide would list every other grade's units as
        # "no activity" the moment a teacher filtered to one grade, turning the
        # filter into a way to manufacture coverage gaps that do not exist.
        # `enrolled` rather than the grades alone, because a stream selection has
        # already narrowed it and stream is not expressible as a column
        # predicate. When no stream is selected the two are the same set, so
        # this changes nothing for the grade-only case.
        await cohort_unit_ids(conn, pool, redis, school_id, cohort_grades, student_ids=enrolled)
        if pool is not None and redis is not None
        else set()
    )

    # Units that have FEEDBACK but neither activity nor a place in the catalog.
    #
    # Without this the report and the dashboard disagree, and a tester found the
    # gap: the "Unreviewed feedback" tile read 22 while the Unit Performance
    # export summed to 17. The missing 5 were feedback rows on four units this
    # school's students had commented on but never opened — real units, present
    # in `curriculum_units`, simply outside the cohort catalog.
    #
    # Surfacing them is the right direction rather than narrowing the tile to
    # match. A student took the trouble to say something about a unit; the number
    # a teacher sees should lead somewhere. Scoping the tile down instead would
    # have made the two numbers agree by hiding feedback nobody would then read.
    #
    # Unit-less feedback (`unit_id IS NULL`) still cannot appear in a per-unit
    # report by definition; it is 0 on the demo today, and the response now
    # reports it separately so the two figures can always be reconciled rather
    # than merely looking equal.
    with_feedback = {
        r["unit_id"]
        for r in await conn.fetch(
            f"""
            SELECT DISTINCT unit_id FROM feedback
            WHERE student_id = ANY(ARRAY[{placeholders}]::uuid[]) AND unit_id IS NOT NULL
            """,
            *id_uuids,
        )
    }

    seen = {r["unit_id"] for r in rows}
    untouched = sorted((catalog | with_feedback) - seen)

    units = []
    counts = {"healthy": 0, "watch": 0, "struggling": 0, "no_activity": 0}
    for r in rows:
        pass_rate = float(r["first_pass_rate"] or 0)
        avg_att = float(r["avg_att"]) if r["avg_att"] is not None else None
        avg_score = float(r["avg_score"] or 0)
        has_lv = bool(r["has_lesson_view"])
        tier = _health_tier(pass_rate, avg_att or 0.0, has_lv)
        action = _recommended_action(tier)
        counts[tier] += 1
        fb = fb_map.get(r["unit_id"])
        units.append(
            {
                "unit_id": r["unit_id"],
                "unit_name": unit_names.get(r["unit_id"]),
                "subject": r["subject"],
                "health_tier": tier,
                "first_attempt_pass_rate_pct": pass_rate,
                "avg_attempts_to_pass": avg_att,
                "avg_score_pct": avg_score,
                "feedback_count": fb["fb_count"] if fb else 0,
                "avg_rating": float(fb["avg_rating"]) if fb and fb["avg_rating"] else None,
                "recommended_action": action,
            }
        )

    if untouched:
        untouched_names = await conn.fetch(
            "SELECT unit_id, unit_name, subject FROM curriculum_units WHERE unit_id = ANY($1::text[])",
            untouched,
        )
        meta = {r["unit_id"]: r for r in untouched_names}
        for unit_id in untouched:
            row = meta.get(unit_id)
            counts["no_activity"] += 1
            units.append(
                {
                    "unit_id": unit_id,
                    "unit_name": row["unit_name"] if row else None,
                    "subject": row["subject"] if row else None,
                    "health_tier": "no_activity",
                    "first_attempt_pass_rate_pct": 0.0,
                    "avg_attempts_to_pass": None,
                    "avg_score_pct": 0.0,
                    # Read from fb_map rather than hardcoded 0. A unit can have
                    # feedback and no activity — that is precisely the case that
                    # made the export sum to 5 fewer than the dashboard tile, and
                    # surfacing the row without its count would have moved the
                    # discrepancy rather than closed it.
                    "feedback_count": (fb_map[unit_id]["fb_count"] if unit_id in fb_map else 0),
                    "avg_rating": (
                        float(fb_map[unit_id]["avg_rating"])
                        if unit_id in fb_map and fb_map[unit_id]["avg_rating"] is not None
                        else None
                    ),
                    "recommended_action": _recommended_action("no_activity"),
                }
            )

    # Resolve display names for BOTH sources at once.
    #
    # This report had no resolution step at all, so it showed whatever was stored
    # — and the two sources store different things. Touched units carried
    # `progress_sessions.subject`, which is a mix of real names and subject codes;
    # untouched units carried `curriculum_units.subject`, which is a CODE for
    # every stream curriculum (pitfall #32). The result was one column reading
    # "Engineering" on one row and "G5-ENG" on the next, which is what a tester
    # reported as an inconsistency.
    #
    # The student progress report has always done this (`get_student_report`).
    # Doing it here makes the two reports agree, which matters more than either
    # one being individually defensible: a teacher reads them side by side.
    #
    # One query for the whole page, after the untouched merge, so the resolution
    # cannot diverge between the two paths the way the raw values did.
    if units:
        unit_ids_all = [u["unit_id"] for u in units]
        subject_labels = await resolve_subject_labels(conn, unit_ids_all)
        # Grade too, so the client can group by Grade then subject (#776) without
        # a second request. Resolved on the SAME pass as the subject label, after
        # the untouched merge, so the two attributes cannot diverge between the
        # touched and untouched paths the way the raw subject values once did.
        unit_grades = await _grades_by_unit(conn, unit_ids_all)
        # Stream on the same pass (#772), so a whole-school export can say which
        # stream each row belongs to rather than only being filterable by one.
        unit_streams = await _streams_by_unit(conn, unit_ids_all)
        # The curriculum the unit lives in, on the SAME pass (#762), so the
        # "Review answers" link on a row can name both ids. Nullable for the
        # same reason `grade` is: a unit with no `curriculum_units` row (
        # feedback on a unit outside the cohort catalog) has no curriculum to
        # name, and the client hides the link rather than build a broken one.
        unit_curricula = await _curricula_by_unit(conn, unit_ids_all)
        for u in units:
            u["subject"] = display_subject(subject_labels, u["unit_id"], u["subject"])
            u["grade"] = unit_grades.get(u["unit_id"])
            u["stream"] = unit_streams.get(u["unit_id"], UNSTREAMED)
            u["curriculum_id"] = unit_curricula.get(u["unit_id"])

    # A stream selection narrows the UNITS too, not only the cohort (#793).
    #
    # The cohort filter above picks students whose curricula are in the stream,
    # but a student who CHANGED stream brings activity on their earlier
    # curricula with them — on the demo, filtering ABC School to Commerce listed
    # 14 STEM/Science units, all from one student moved off STEM on 11 Sep.
    # Those rows are real and stay in the unfiltered view, labelled with their
    # own stream; they are just not Commerce units.
    #
    # The counts are rebuilt from the surviving rows, so the headline still
    # describes the table beneath it — the property the cohort-first design was
    # protecting.
    if stream is not None and streams_by_student:
        units = [u for u in units if u["stream"] == stream]
        counts = dict.fromkeys(counts, 0)
        for u in units:
            counts[u["health_tier"]] += 1

    # Feedback that names no unit, so a per-unit report structurally cannot show
    # it. Reported explicitly so the export and the dashboard tile can be
    # reconciled by arithmetic instead of by hoping they agree:
    #
    #     dashboard unreviewed tile  ==  sum(units[].feedback_count that is
    #                                        unreviewed)  +  general_feedback_count
    general_feedback = await conn.fetchval(
        f"""
        SELECT COUNT(*) FROM feedback
        WHERE student_id = ANY(ARRAY[{placeholders}]::uuid[]) AND unit_id IS NULL
        """,
        *id_uuids,
    )

    return {
        "school_id": school_id,
        "total_units": len(units),
        "healthy_count": counts["healthy"],
        "watch_count": counts["watch"],
        "struggling_count": counts["struggling"],
        "no_activity_count": counts["no_activity"],
        "general_feedback_count": int(general_feedback or 0),
        "available_grades": available_grades,
        "selected_grade": grade,
        "available_streams": available_streams,
        "selected_stream": stream,
        "units": units,
    }


# ── Report 5: Feedback Report ─────────────────────────────────────────────────


async def get_feedback_report(
    conn: asyncpg.Connection,
    school_id: str,
    unit_id: str | None = None,
    category: str | None = None,
    reviewed: bool | None = None,
    sort: str = "recent",
    page: int = 1,
    page_size: int = 50,
    allowed_grades: list[int] | None = None,
    pool=None,
    redis=None,
    grade: int | None = None,
    stream: str | None = None,
) -> dict:
    """A page of feedback from enrolled students, newest first by default.

    This used to group by unit and loop, issuing three queries PER UNIT and
    returning every item ever recorded — so both the query count and the
    payload grew with a school's total feedback volume (issue #611). It is now
    three queries regardless of how many units have feedback: the summary, the
    filtered count, and the page itself.

    `grade` / `stream` are COHORT filters (#771) and behave differently from
    `unit_id` / `category` / `reviewed`, which are CONTENT filters. The summary
    above is deliberately blind to the content filters — the header describes
    the school, not whatever slice is on screen — but it MUST follow a cohort
    filter, or a header reading "120 items" sits above a table showing one
    grade's twelve, and the two halves of the page disagree with no way to tell
    which is wrong. Same rule `get_curriculum_health` follows for its counts.

    Every item carries `grade` and `stream` so the client can GROUP by them
    (the second half of #771) without a second request or a guess.
    """
    cohort = await _enrolled_ids(conn, school_id, allowed_grades)

    # Picker options come from the caller's whole entitlement, never from the
    # current selection — see `_cohort_grades`.
    available_grades = await _cohort_grades(conn, school_id, allowed_grades)
    streams_by_student: dict[str, set[str]] = {}
    available_streams: list[str] = []
    if pool is not None and redis is not None:
        streams_by_student = await _streams_by_student(conn, pool, redis, school_id, allowed_grades)
        available_streams = sorted({s for codes in streams_by_student.values() for s in codes})

    grade_of = {
        r["sid"]: r["grade"]
        for r in await conn.fetch(
            """
            SELECT student_id::text AS sid, grade
            FROM school_enrolments
            WHERE school_id = $1 AND status = 'active' AND student_id IS NOT NULL
            """,
            uuid.UUID(school_id),
        )
    }

    enrolled = cohort
    if grade is not None:
        enrolled = [s for s in enrolled if grade_of.get(s) == grade]
    if stream is not None and streams_by_student:
        enrolled = [s for s in enrolled if stream in streams_by_student.get(s, set())]

    empty = {
        "school_id": school_id,
        "total_feedback_count": 0,
        "unreviewed_count": 0,
        "avg_rating_overall": None,
        "items": [],
        "pagination": {"page": page, "page_size": page_size, "total": 0},
        # Carried even when the cohort is empty, or the selection is a dead end
        # the reader cannot get back out of without a reload.
        "available_grades": available_grades,
        "selected_grade": grade,
        "available_streams": available_streams,
        "selected_stream": stream,
    }
    if not enrolled:
        return empty

    id_uuids = [uuid.UUID(s) for s in enrolled]

    # 1) Summary over ALL of the school's feedback — the header describes the
    #    school, not whatever the current filters happen to show.
    summary = await conn.fetchrow(
        """
        SELECT COUNT(*) AS total,
               COUNT(*) FILTER (WHERE NOT reviewed) AS unreviewed,
               ROUND(AVG(rating)::numeric, 1) AS avg_rating
        FROM feedback
        WHERE student_id = ANY($1::uuid[])
        """,
        id_uuids,
    )

    # 2) The filtered set — drives pagination, so it must honour the filters.
    filters = ["student_id = ANY($1::uuid[])"]
    params: list = [id_uuids]
    if unit_id:
        params.append(unit_id)
        filters.append(f"unit_id = ${len(params)}")
    if category:
        params.append(category)
        filters.append(f"category = ${len(params)}")
    if reviewed is not None:
        params.append(reviewed)
        filters.append(f"reviewed = ${len(params)}")
    where = " AND ".join(filters)

    total = await conn.fetchval(f"SELECT COUNT(*) FROM feedback WHERE {where}", *params)

    # 3) The page. feedback_id breaks ties so paging cannot repeat or skip a row
    #    when several arrive in the same instant.
    direction = "ASC" if sort == "oldest" else "DESC"
    offset = max(page - 1, 0) * page_size
    rows = await conn.fetch(
        f"""
        SELECT f.feedback_id::text,
               f.unit_id,
               cu.unit_name,
               f.category,
               f.rating,
               f.helpful,
               f.content_type,
               f.message,
               f.submitted_at,
               f.reviewed,
               -- For grouping (#771). Selected rather than joined per row in
               -- Python so the page stays one query; the student id itself is
               -- NOT returned, since a named student attached to a complaint is
               -- an educational record this report has no reason to expose.
               f.student_id::text AS _sid
        FROM feedback f
        LEFT JOIN LATERAL (
            SELECT unit_name FROM curriculum_units
            WHERE unit_id = f.unit_id LIMIT 1
        ) cu ON TRUE
        WHERE {where}
        ORDER BY f.submitted_at {direction}, f.feedback_id {direction}
        LIMIT ${len(params) + 1} OFFSET ${len(params) + 2}
        """,
        *params,
        page_size,
        offset,
    )

    items = []
    for r in rows:
        item = dict(r)
        sid = item.pop("_sid", None)
        item["grade"] = grade_of.get(sid)
        # Sorted for a stable caption. A student in two streams genuinely
        # belongs to both, so this is a list rather than a value — collapsing it
        # would file their feedback under one stream and hide it from the other.
        item["streams"] = sorted(streams_by_student.get(sid, set()))
        items.append(item)

    return {
        "school_id": school_id,
        "total_feedback_count": summary["total"] or 0,
        "unreviewed_count": summary["unreviewed"] or 0,
        "avg_rating_overall": float(summary["avg_rating"]) if summary["avg_rating"] else None,
        "items": items,
        "pagination": {"page": page, "page_size": page_size, "total": total or 0},
        "available_grades": available_grades,
        "selected_grade": grade,
        "available_streams": available_streams,
        "selected_stream": stream,
    }


async def get_trends(
    conn: asyncpg.Connection,
    school_id: str,
    period: str,
    allowed_grades: list[int] | None = None,
) -> dict:
    """Week-over-week trend data for enrolled students.

    `allowed_grades` limits the cohort to the caller's assigned grades
    (#576); None means unrestricted (school_admin / internal caller).
    """
    n_weeks = _trend_weeks(period)
    now = datetime.now(UTC)

    enrolled = await _enrolled_ids(conn, school_id, allowed_grades)
    id_uuids = [uuid.UUID(s) for s in enrolled]
    # Placeholders for student IDs starting at $3 (after week_start=$1 and week_end=$2).
    # For empty enrollment ARRAY[]::uuid[] is used — PostgreSQL returns 0 counts correctly.
    id_placeholders = ", ".join(f"${i + 3}" for i in range(len(id_uuids)))
    enrolled_filter = (
        f"AND student_id = ANY(ARRAY[{id_placeholders}]::uuid[])" if id_uuids else "AND FALSE"
    )

    # Anchor buckets to ISO weeks (Monday 00:00 UTC) so the week_start labels are
    # always Mondays, regardless of which weekday the report happens to be run on.
    # (Previously week_start = now - N weeks, which tracked today's weekday.)
    this_monday = (now - timedelta(days=now.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    weeks = []
    for i in range(n_weeks - 1, -1, -1):
        week_start = this_monday - timedelta(weeks=i)
        week_end = week_start + timedelta(weeks=1)

        lv_row = await conn.fetchrow(
            f"""
            SELECT COUNT(DISTINCT student_id) AS active,
                   COUNT(*) AS views,
                   COUNT(*) FILTER (WHERE audio_played) AS audio
            FROM lesson_views
            WHERE started_at >= $1 AND started_at < $2
              {enrolled_filter}
            """,
            week_start,
            week_end,
            *id_uuids,
        )
        ps_row = await conn.fetchrow(
            f"""
            SELECT COUNT(*) AS attempts,
                   ROUND((AVG(score::float / NULLIF(total_questions, 0)) FILTER (WHERE completed) * 100)::numeric, 1) AS avg_score,
                   ROUND(
                       100.0 * COUNT(*) FILTER (WHERE attempt_number = 1 AND passed AND completed)
                       -- count first-attempt SESSIONS, not distinct students (#471)
                       / NULLIF(COUNT(*) FILTER (WHERE attempt_number = 1 AND completed), 0),
                       1
                   ) AS pass_rate
            FROM progress_sessions
            WHERE started_at >= $1 AND started_at < $2
              {enrolled_filter}
            """,
            week_start,
            week_end,
            *id_uuids,
        )
        weeks.append(
            {
                "week_start": week_start.strftime("%Y-%m-%d"),
                "active_students": lv_row["active"] or 0,
                "lessons_viewed": lv_row["views"] or 0,
                "quiz_attempts": ps_row["attempts"] or 0,
                "avg_score_pct": float(ps_row["avg_score"] or 0),
                "first_attempt_pass_rate_pct": float(ps_row["pass_rate"] or 0),
            }
        )

    return {"school_id": school_id, "period": period, "weeks": weeks}


# ── Alerts ────────────────────────────────────────────────────────────────────


async def get_alerts(
    conn: asyncpg.Connection,
    school_id: str,
    allowed_grades: list[int] | None = None,
) -> dict:
    """Return open and acknowledged alerts, scoped to the caller's grades (#647).

    Acknowledged rows are included so the inbox can show dismissed alerts after a
    reload; callers that count open alerts must filter on `acknowledged`.

    Alerts were filtered on school alone, so a Grade-8 teacher's landing page
    listed pass-rate breaches for Grades 5, 10 and 11. Narrower than the #576
    original — unit-level rather than named students — but the same class of
    leak, and on the first screen a teacher sees.

    `allowed_grades=None` is unrestricted (`school_admin`). An EMPTY list means
    a teacher with no assignments, who correctly sees nothing.

    ## Where the grade comes from

    `report_alerts` has no grade column; the only alert type written is
    `pass_rate_breach`, whose `details` carries a `unit_id`. The grade is
    resolved through `curriculum_units -> curricula`. Every alert on the demo
    resolves to exactly one grade, so this is a lookup rather than a guess.

    Adding a `grade` column and populating it at write time would be tidier and
    is worth doing if more alert types arrive — but it needs a migration plus a
    backfill of existing rows via this same join, so the join is the honest
    first step rather than a shortcut.

    ## Unresolvable units fail CLOSED

    An alert whose unit is not in `curriculum_units` has no determinable grade,
    and is withheld from a restricted teacher (admins still see it). This is a
    disclosure fix, so the safe direction is to show less. The cost is real —
    a withheld alert is one a teacher does not act on — which is why the
    resolvability was checked against live data first rather than assumed.
    """
    # `grade` is returned alongside each alert so the page can show which grade
    # it belongs to. Without it, a scoped list is indistinguishable from an
    # unscoped one, and the fix is unverifiable by eye.
    rows = await conn.fetch(
        """
        SELECT a.alert_id::text, a.alert_type, a.school_id::text, a.details,
               a.triggered_at, a.acknowledged,
               -- Unit-derived grade first, then the STUDENT's own. Without
               -- the fallback, `inactive_students` -- which carries no unit at
               -- all -- would resolve to a NULL grade, and the scoping filter
               -- below withholds NULL-grade alerts from every grade-restricted
               -- teacher. The alert would have existed and been visible only to
               -- school admins, which for "your student has stopped working" is
               -- the wrong audience entirely.
               COALESCE(
                 (SELECT MIN(c.grade)
                    FROM curriculum_units cu
                    JOIN curricula c ON c.curriculum_id = cu.curriculum_id
                   WHERE cu.unit_id = a.details->>'unit_id'),
                 (SELECT MIN(se.grade)
                    FROM school_enrolments se
                   WHERE se.school_id = a.school_id
                     AND se.status = 'active'
                     AND a.details->>'student_id' ~*
                         '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
                     AND se.student_id = (a.details->>'student_id')::uuid)
               ) AS grade,
               -- The unit's human name, resolved through the same join the grade
               -- already uses. Without it the inbox shows only `G5-TECH-004`,
               -- which a teacher cannot match to anything on the Subjects page
               -- (reported 2026-08-31). MIN() because a unit id can appear in
               -- more than one curriculum; the title is the same in each.
               (SELECT MIN(cu.title)
                  FROM curriculum_units cu
                 WHERE cu.unit_id = a.details->>'unit_id') AS unit_title,
               -- Only `student_stuck_on_unit` carries a student_id; for every
               -- other type this subquery has nothing to match and yields NULL.
               -- Resolved HERE rather than stored in `details` on purpose: a name
               -- written into an operational JSONB row is a PII duplicate that
               -- goes stale, survives the account's deletion, and is invisible to
               -- the retention schedule. The join is also how `grade` and
               -- `unit_title` already work, so the shape is not new.
               -- The regex is not decoration. `details` is free-form JSONB, and
               -- a cast failure is not a per-row NULL: it aborts the statement,
               -- so ONE malformed value 500s the whole inbox for that school.
               -- Matching the shape first means a bad row costs its own name and
               -- nothing else. Keyed on the value, not on `alert_type`, so the
               -- next type that names a student inherits this for free.
               (SELECT st.name
                  FROM students st
                 WHERE a.details->>'student_id'
                       ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
                   AND st.student_id = (a.details->>'student_id')::uuid) AS student_name
        FROM report_alerts a
        WHERE a.school_id = $1
          -- Alerts whose breach has since cleared are withdrawn by the evaluator
          -- (migration 0066) rather than lingering until a human dismisses them.
          AND a.resolved_at IS NULL
        ORDER BY a.triggered_at DESC
        """,
        uuid.UUID(school_id),
    )

    if allowed_grades is not None:
        permitted = set(allowed_grades)
        rows = [r for r in rows if r["grade"] is not None and r["grade"] in permitted]

    return {
        "alerts": [
            {
                "alert_id": r["alert_id"],
                "alert_type": r["alert_type"],
                "school_id": r["school_id"],
                "details": r["details"],
                "triggered_at": r["triggered_at"],
                "acknowledged": r["acknowledged"],
                "grade": r["grade"],
                "unit_title": r["unit_title"],
                "student_name": r["student_name"],
            }
            for r in rows
        ]
    }


async def acknowledge_alert(
    conn: asyncpg.Connection,
    school_id: str,
    alert_id: str,
    allowed_grades: list[int] | None = None,
) -> bool:
    """Persist a person's dismissal. False when the alert is not visible to the caller."""
    visible = await get_alerts(conn, school_id, allowed_grades)
    if not any(a["alert_id"] == alert_id for a in visible["alerts"]):
        return False
    await conn.execute(
        "UPDATE report_alerts SET acknowledged = TRUE WHERE alert_id = $1 AND school_id = $2",
        uuid.UUID(alert_id),
        uuid.UUID(school_id),
    )
    return True


# ── Alert lifecycle ───────────────────────────────────────────────────────────
#
# These live here, rather than inline in `evaluate_report_alerts_task`, so the
# tests exercise the same statements the evaluator runs. A test that re-types the
# SQL only proves the copy is consistent with itself, which is how the original
# bug survived: `ON CONFLICT DO NOTHING` looked like deduplication and had no
# constraint to act on, and nothing ever asserted that a second insert was a
# no-op.


async def raise_pass_rate_alert(
    conn: asyncpg.Connection,
    school_id: str,
    unit_id: str,
    pass_rate: float,
) -> None:
    """Open (or refresh) the single open pass-rate alert for a unit.

    Keyed on `uq_report_alerts_open_unit`, so a unit that keeps breaching updates
    one row rather than appending one per daily run. Migration 0070 narrowed that
    index to `alert_type = 'pass_rate_breach'` and moved `alert_type` out of the
    key columns, so this ON CONFLICT must carry the predicate: an ON CONFLICT
    specification that does not match an index exactly raises
    `InvalidColumnReferenceError` at runtime, not at deploy time.
    `triggered_at` is deliberately NOT touched: the alert should keep saying how
    long the breach has run, not reset to "new" every morning.
    """
    # `details` is built in SQL from scalars rather than bound as JSON, because
    # this runs on two pools with different codecs: the app pool registers a
    # jsonb codec, the Celery task's raw asyncpg pool does not. A pre-dumped
    # string is double-encoded by the codec and lands as a JSON *string*, so
    # `details->>'unit_id'` reads NULL and both the unique index and every
    # unit-keyed query silently stop matching. jsonb_build_object is immune.
    await conn.execute(
        """
        INSERT INTO report_alerts (school_id, alert_type, details)
        VALUES ($1, 'pass_rate_breach',
                jsonb_build_object('unit_id', $2::text, 'pass_rate', $3::float8))
        ON CONFLICT (school_id, (details->>'unit_id'))
            WHERE alert_type = 'pass_rate_breach'
              AND NOT acknowledged AND resolved_at IS NULL
        DO UPDATE SET details = EXCLUDED.details
        """,
        uuid.UUID(school_id),
        unit_id,
        float(pass_rate or 0),
    )


async def resolve_cleared_alerts(
    conn: asyncpg.Connection,
    school_id: str,
    still_breaching: list[str],
) -> int:
    """Withdraw open pass-rate alerts whose breach has cleared. Returns the count.

    An empty `still_breaching` resolves every open alert, which is correct: no
    unit is breaching. `resolved_at` rather than `acknowledged`, because
    acknowledged records that a PERSON dismissed the alert and folding a machine
    observation into that loses the distinction.
    """
    result = await conn.execute(
        """
        UPDATE report_alerts
           SET resolved_at = NOW()
         WHERE school_id = $1
           AND alert_type = 'pass_rate_breach'
           AND resolved_at IS NULL
           AND NOT acknowledged
           AND NOT (details->>'unit_id' = ANY($2::text[]))
        """,
        uuid.UUID(school_id),
        still_breaching,
    )
    return int(result.split()[-1]) if result else 0


# ── Alert lifecycle: one student, one unit ────────────────────────────────────
#
# Every alert type before this one is UNIT-grained. `evaluate_report_alerts_task`
# runs `GROUP BY ps.unit_id`, so `student_id` survives only inside
# `COUNT(DISTINCT …)` and is consumed by the aggregate — the sentence the system
# could produce was "unit X is hard for this school", never "student Y is not
# getting through unit X" (Venki, 2026-09-02).
#
# These three live here rather than inline in the task for the same reason
# `raise_pass_rate_alert` does: the tests exercise the statements the evaluator
# actually runs. A test that re-types the SQL only proves the copy is consistent
# with itself, which is how a dedupe that could never fire survived for months.


async def find_stuck_students(
    conn: asyncpg.Connection,
    school_id: str,
    threshold: int,
) -> list[asyncpg.Record]:
    """Students with `threshold`+ completed attempts on a unit and no pass, ever.

    Deliberately NOT the case that prompted this. The reported student failed
    attempt 1, passed attempts 2-10, then failed attempt 11 — one slip after nine
    passes, which is revision. A threshold low enough to catch it catches everyone
    who revises, and the cost of that lands on an inbox migration 0066 just cut
    from 294 rows to 13.
    """
    return await conn.fetch(
        """
        WITH per_student AS (
            SELECT ps.student_id,
                   ps.unit_id,
                   -- DISTINCT session_id, not COUNT(*): a student with two ACTIVE
                   -- enrolments at the same school fans this join out and doubles
                   -- the count, pushing a 2-attempt student over a 3 threshold.
                   -- Same defect as #623, same fix as #625.
                   COUNT(DISTINCT ps.session_id)
                       FILTER (WHERE ps.completed AND NOT ps.passed) AS failed_attempts,
                   -- The COALESCE is unreachable today and kept deliberately.
                   -- `passed` is NULLABLE, but `NULL AND FALSE` is FALSE in SQL's
                   -- three-valued logic, so BOOL_OR only yields NULL when EVERY
                   -- row is (completed, passed IS NULL) — and such rows contribute
                   -- nothing to `failed_attempts` below, so the threshold filters
                   -- them out first. Verified, not assumed: mutating this line
                   -- fails no test. It stays because the day someone widens the
                   -- FILTER to treat an unfinished attempt as a failure, NULL
                   -- becomes reachable and `WHERE NOT NULL` would drop the
                   -- student silently — the wrong direction to fail.
                   COALESCE(BOOL_OR(ps.passed AND ps.completed), FALSE) AS ever_passed
            FROM progress_sessions ps
            INNER JOIN school_enrolments se ON se.student_id = ps.student_id
            WHERE se.school_id = $1 AND se.status = 'active'
            GROUP BY ps.student_id, ps.unit_id
        )
        SELECT student_id::text AS student_id, unit_id, failed_attempts
        FROM per_student
        WHERE NOT ever_passed
          AND failed_attempts >= $2
        ORDER BY failed_attempts DESC, unit_id
        """,
        uuid.UUID(school_id),
        threshold,
    )


async def raise_stuck_student_alert(
    conn: asyncpg.Connection,
    school_id: str,
    student_id: str,
    unit_id: str,
    failed_attempts: int,
) -> None:
    """Open (or refresh) the single open stuck alert for one student on one unit.

    Keyed on `uq_report_alerts_open_stuck` (migration 0070), which includes
    `student_id`. It cannot share `uq_report_alerts_open_unit`: keyed on unit
    alone, two students stuck on the same unit collide and the second insert
    `DO UPDATE`s the first, so one of them is never reported.

    `triggered_at` is deliberately NOT touched on a repeat, matching
    `raise_pass_rate_alert`: the alert should keep saying how long the student has
    been stuck rather than resetting to "new" every morning. Reading that value as
    a bare date is what made a live breach look like old news (#733).

    `details` is built in SQL from scalars rather than bound as JSON. This runs on
    two pools with different codecs — the app pool registers a jsonb codec, the
    Celery task's raw asyncpg pool does not — and a pre-dumped string is
    double-encoded by the codec and lands as a JSON *string*, so
    `details->>'student_id'` reads NULL and both the unique index and every keyed
    query silently stop matching. jsonb_build_object is immune.
    """
    await conn.execute(
        """
        INSERT INTO report_alerts (school_id, alert_type, details)
        VALUES ($1, 'student_stuck_on_unit',
                jsonb_build_object('unit_id', $2::text,
                                   'student_id', $3::text,
                                   'failed_attempts', $4::int))
        ON CONFLICT (school_id,
                     COALESCE(details->>'student_id', ''),
                     COALESCE(details->>'unit_id', ''))
            WHERE alert_type = 'student_stuck_on_unit'
              AND NOT acknowledged AND resolved_at IS NULL
        DO UPDATE SET details = EXCLUDED.details
        """,
        uuid.UUID(school_id),
        unit_id,
        student_id,
        int(failed_attempts),
    )


async def resolve_cleared_stuck_alerts(
    conn: asyncpg.Connection,
    school_id: str,
    still_stuck: list[tuple[str, str]],
) -> int:
    """Withdraw stuck alerts for students who have since passed. Returns the count.

    An empty `still_stuck` resolves every open alert of this type, which is
    correct: nobody is stuck. `resolved_at` rather than `acknowledged`, because
    acknowledged records that a PERSON dismissed the alert, and folding a machine
    observation into that loses the distinction that makes the inbox trustworthy.

    The pair list is passed as two parallel arrays rather than a composite type:
    asyncpg has no clean binding for an array of records, and `unnest` of two
    text[] is positional, so the arrays must be built from the same iteration.
    """
    students = [s for s, _ in still_stuck]
    units = [u for _, u in still_stuck]
    result = await conn.execute(
        """
        UPDATE report_alerts
           SET resolved_at = NOW()
         WHERE school_id = $1
           AND alert_type = 'student_stuck_on_unit'
           AND resolved_at IS NULL
           AND NOT acknowledged
           AND (details->>'student_id', details->>'unit_id') NOT IN (
                   SELECT s, u FROM unnest($2::text[], $3::text[]) AS t(s, u)
               )
        """,
        uuid.UUID(school_id),
        students,
        units,
    )
    return int(result.split()[-1]) if result else 0


# ── Alert lifecycle: a student who has stopped ────────────────────────────────
#
# `inactive_days_threshold` has been settable since migration 0010 and read by
# nothing. `evaluate_report_alerts_task` even SELECTed it and then never
# referenced the value, so a school admin could tune it, watch it persist, and
# get no alert ever (#735).


async def find_inactive_students(
    conn: asyncpg.Connection,
    school_id: str,
    threshold_days: int,
) -> list[asyncpg.Record]:
    """Active enrolments with no lesson view and no quiz session for N days.

    Silence is measured from `added_at` when a student has done nothing at all,
    not from epoch. Otherwise every newly enrolled student is instantly "14 days
    inactive", and the first thing a school sees after uploading a roster is an
    inbox full of alerts about students who have not had a chance to log in yet.

    Scalar subqueries rather than joins onto `lesson_views` / `progress_sessions`:
    joining both would multiply rows together (#625), and the aggregate is over
    two independent histories that have no business being combined row-wise.

    DISTINCT ON because a student can hold two ACTIVE enrolments at one school
    (#623) -- the same fan-out that inflated pass rates past 100%. Here it would
    produce two identical alerts that the unique index then silently collapses,
    so the count reported by the evaluator would be wrong even though the inbox
    looked right.
    """
    return await conn.fetch(
        """
        WITH activity AS (
            SELECT DISTINCT ON (se.student_id)
                   se.student_id::text AS student_id,
                   se.added_at,
                   (SELECT MAX(lv.started_at) FROM lesson_views lv
                     WHERE lv.student_id = se.student_id) AS last_view,
                   (SELECT MAX(ps.started_at) FROM progress_sessions ps
                     WHERE ps.student_id = se.student_id) AS last_session
            FROM school_enrolments se
            WHERE se.school_id = $1 AND se.status = 'active'
            ORDER BY se.student_id, se.added_at
        ), seen AS (
            SELECT student_id,
                   added_at,
                   -- `added_at` is the FLOOR, not a stand-in for activity: a
                   -- student enrolled yesterday must not read as inactive since
                   -- the epoch. It is why the two facts below are reported
                   -- separately rather than inferred from this one value.
                   GREATEST(
                       added_at,
                       COALESCE(last_view, added_at),
                       COALESCE(last_session, added_at)
                   ) AS last_active_at,
                   (last_view IS NULL AND last_session IS NULL) AS never_active
            FROM activity
        )
        SELECT student_id,
               EXTRACT(DAY FROM (NOW() - last_active_at))::int AS days_inactive,
               -- #755. A student with NO activity at all is not a student who
               -- stopped; for them `last_active_at` is the enrolment date, so
               -- `days_inactive` counts days since ENROLMENT and the figure
               -- answers a different question than it does for everyone else.
               -- Reported as its own fact so the alert can say which it means
               -- instead of one label covering two states that need opposite
               -- actions -- re-engage a student who lapsed, onboard one who
               -- never began. Same distinction #590 drew for units.
               never_active
        FROM seen
        WHERE last_active_at < NOW() - make_interval(days => $2)
        ORDER BY last_active_at
        """,
        uuid.UUID(school_id),
        int(threshold_days),
    )


async def raise_inactive_student_alert(
    conn: asyncpg.Connection,
    school_id: str,
    student_id: str,
    days_inactive: int,
    never_active: bool = False,
) -> None:
    """Open (or refresh) the single open inactivity alert for one student.

    Keyed on `uq_report_alerts_open_inactive` (migration 0071). This type carries
    NO unit_id, which is exactly the case migration 0066's docstring flagged:
    through the old unit-keyed index every row would key on NULL, NULLs are
    distinct, and the daily task would append one row per student per day.

    `triggered_at` is untouched on a repeat, so the alert says how long the
    student has been gone rather than resetting to "new" each morning. The
    `days_inactive` figure IS refreshed -- the count grows, the alert does not
    get younger.

    `details` built with jsonb_build_object from scalars, never a pre-dumped
    string: the app pool registers a jsonb codec and the Celery task's raw pool
    does not, and a dumped string lands as a JSON *string* so
    `details->>'student_id'` reads NULL and the unique index stops matching.
    """
    await conn.execute(
        """
        INSERT INTO report_alerts (school_id, alert_type, details)
        VALUES ($1, 'inactive_students',
                jsonb_build_object('student_id', $2::text,
                                   'days_inactive', $3::int,
                                   'never_active', $4::boolean))
        ON CONFLICT (school_id, COALESCE(details->>'student_id', ''))
            WHERE alert_type = 'inactive_students'
              AND NOT acknowledged AND resolved_at IS NULL
        DO UPDATE SET details = EXCLUDED.details
        """,
        uuid.UUID(school_id),
        student_id,
        int(days_inactive),
        bool(never_active),
    )


async def resolve_cleared_inactive_alerts(
    conn: asyncpg.Connection,
    school_id: str,
    still_inactive: list[str],
) -> int:
    """Withdraw alerts for students who have come back. Returns the count.

    An empty list resolves every open alert of this type, which is correct:
    nobody is inactive. `resolved_at` rather than `acknowledged`, because
    acknowledged records that a PERSON dismissed the alert.
    """
    result = await conn.execute(
        """
        UPDATE report_alerts
           SET resolved_at = NOW()
         WHERE school_id = $1
           AND alert_type = 'inactive_students'
           AND resolved_at IS NULL
           AND NOT acknowledged
           AND NOT (details->>'student_id' = ANY($2::text[]))
        """,
        uuid.UUID(school_id),
        still_inactive,
    )
    return int(result.split()[-1]) if result else 0


# Server-owned defaults for a school that has never saved its thresholds. The
# client no longer keeps its own copy (#526) — these are the single source.
# Only thresholds the evaluator actually reads. `score_drop_threshold` and
# `feedback_count_threshold` were settable from migration 0010 onward and no code
# ever consulted them (#735); their columns remain (NOT NULL with defaults) but
# they are no longer offered, because a control that persists and does nothing is
# worse than no control.
ALERT_SETTINGS_DEFAULTS = {
    "pass_rate_threshold": 50.0,
    "inactive_days_threshold": 14,
    "stuck_attempts_threshold": 3,
    "new_feedback_immediate": True,
}


async def get_alert_settings(
    conn: asyncpg.Connection,
    school_id: str,
) -> dict:
    """Return the school's saved alert thresholds, or the server defaults if it has
    never saved any. The write existed but nothing read it back, so the form always
    redrew hardcoded defaults and saved values looked lost (#526)."""
    row = await conn.fetchrow(
        """
        SELECT school_id::text, pass_rate_threshold, inactive_days_threshold,
               stuck_attempts_threshold, new_feedback_immediate, updated_at
        FROM report_alert_settings
        WHERE school_id = $1
        """,
        uuid.UUID(school_id),
    )
    if row is not None:
        return dict(row)
    return {"school_id": school_id, **ALERT_SETTINGS_DEFAULTS, "updated_at": None}


async def save_alert_settings(
    conn: asyncpg.Connection,
    school_id: str,
    settings: dict,
) -> dict:
    """Upsert alert threshold settings for a school."""
    row = await conn.fetchrow(
        """
        INSERT INTO report_alert_settings
            (school_id, pass_rate_threshold, inactive_days_threshold,
             stuck_attempts_threshold, new_feedback_immediate, updated_at)
        VALUES ($1, $2, $3, $4, $5, NOW())
        ON CONFLICT (school_id) DO UPDATE SET
            pass_rate_threshold      = EXCLUDED.pass_rate_threshold,
            inactive_days_threshold  = EXCLUDED.inactive_days_threshold,
            stuck_attempts_threshold = EXCLUDED.stuck_attempts_threshold,
            new_feedback_immediate   = EXCLUDED.new_feedback_immediate,
            updated_at               = NOW()
        RETURNING school_id::text, pass_rate_threshold, inactive_days_threshold,
                  stuck_attempts_threshold, new_feedback_immediate, updated_at
        """,
        uuid.UUID(school_id),
        settings.get("pass_rate_threshold", ALERT_SETTINGS_DEFAULTS["pass_rate_threshold"]),
        settings.get("inactive_days_threshold", ALERT_SETTINGS_DEFAULTS["inactive_days_threshold"]),
        settings.get(
            "stuck_attempts_threshold", ALERT_SETTINGS_DEFAULTS["stuck_attempts_threshold"]
        ),
        settings.get("new_feedback_immediate", ALERT_SETTINGS_DEFAULTS["new_feedback_immediate"]),
    )
    return dict(row)


# ── Digest ────────────────────────────────────────────────────────────────────


async def subscribe_digest(
    conn: asyncpg.Connection,
    school_id: str,
    teacher_id: str,
    email: str,
    timezone_str: str,
    enabled: bool,
) -> dict:
    """Upsert weekly digest subscription for a teacher."""
    row = await conn.fetchrow(
        """
        INSERT INTO digest_subscriptions (school_id, teacher_id, email, timezone, enabled)
        VALUES ($1, $2, $3, $4, $5)
        ON CONFLICT (school_id, teacher_id) DO UPDATE SET
            email    = EXCLUDED.email,
            timezone = EXCLUDED.timezone,
            enabled  = EXCLUDED.enabled
        RETURNING subscription_id::text, school_id::text, email, timezone, enabled
        """,
        uuid.UUID(school_id),
        uuid.UUID(teacher_id),
        email,
        timezone_str,
        enabled,
    )
    return dict(row)


# ── At-Risk Student Action Queue (#79) ───────────────────────────────────────


async def get_at_risk_students(
    conn: asyncpg.Connection,
    school_id: str,
    allowed_grades: list[int] | None = None,
    pool=None,
    redis=None,
) -> dict:
    """
    Return students who are either inactive beyond the school's threshold or
    have a pass rate below the school's threshold.  Augments each row with
    whether a teacher has already marked the student as "seen".
    """
    # Fetch school-specific thresholds (or defaults if not configured).
    settings_row = await conn.fetchrow(
        """
        SELECT inactive_days_threshold, pass_rate_threshold
        FROM report_alert_settings
        WHERE school_id = $1
        """,
        uuid.UUID(school_id),
    )
    inactive_days_threshold = settings_row["inactive_days_threshold"] if settings_row else 14
    pass_rate_threshold = float(settings_row["pass_rate_threshold"]) if settings_row else 50.0

    rows = await conn.fetch(
        """
        WITH enrolled AS (
            -- Scoped to the caller's assigned grades (#576). This report NAMES
            -- individual students flagged as struggling, so an unscoped row is
            -- an educational record disclosed to a teacher who was never
            -- assigned to that student. Grade lives on both `students` and
            -- `school_enrolments`; the enrolment is the authority for "which
            -- grade at THIS school", so filter on it.
            SELECT s.student_id, s.name, s.grade, se.added_at
            FROM students s
            JOIN school_enrolments se ON se.student_id = s.student_id
            WHERE se.school_id = $1 AND se.status = 'active'
              AND ($4::smallint[] IS NULL OR se.grade = ANY($4::smallint[]))
        ),
        quiz_stats AS (
            SELECT
                ps.student_id,
                MAX(ps.ended_at)                                                          AS last_active,
                COALESCE(
                    100.0 * SUM(CASE WHEN ps.passed THEN 1 END)::float / NULLIF(COUNT(*), 0),
                    0
                )                                                                         AS pass_rate_pct,
                -- DISTINCT units, not passed sessions (#655) — see the student
                -- progress report for the same fix. This one also feeds the
                -- `low_pass_rate` gate below, so an inflated count could mark a
                -- student as having done work they had not.
                COUNT(DISTINCT ps.unit_id) FILTER (WHERE ps.passed)                        AS units_completed
            FROM progress_sessions ps
            WHERE ps.student_id IN (SELECT student_id FROM enrolled)
              AND ps.completed = TRUE
            GROUP BY ps.student_id
        ),
        lesson_stats AS (
            -- Lesson views are activity too. Without them a student who reads
            -- lessons but has not sat a quiz shows "Never active" here while the
            -- inactivity alert (find_inactive_students) counts them as active.
            SELECT lv.student_id, MAX(lv.started_at) AS last_view
            FROM lesson_views lv
            WHERE lv.student_id IN (SELECT student_id FROM enrolled)
            GROUP BY lv.student_id
        ),
        activity AS (
            SELECT e.student_id, e.name, e.grade, e.added_at,
                   GREATEST(qs.last_active, ls.last_view) AS last_active,
                   qs.pass_rate_pct,
                   qs.units_completed
            FROM enrolled e
            LEFT JOIN quiz_stats qs USING (student_id)
            LEFT JOIN lesson_stats ls USING (student_id)
        ),
        total_units AS (
            -- Placeholder only. The real denominator is each student's OWN
            -- resolved curriculum, filled in by total_units_by_student (#638);
            -- summing every default curriculum at a grade counted four streams
            -- for one Grade 11 student.
            SELECT NULL::int AS grade, 0 AS total WHERE FALSE
        )
        SELECT
            a.student_id,
            a.name                                    AS student_name,
            a.grade,
            a.last_active,
            CASE WHEN a.last_active IS NOT NULL
                THEN EXTRACT(EPOCH FROM (NOW() - a.last_active)) / 86400
            END::int                                  AS inactive_days,
            a.pass_rate_pct,
            COALESCE(a.units_completed, 0)            AS units_completed,
            0                                         AS total_units,
            GREATEST(a.added_at, COALESCE(a.last_active, a.added_at))
                < NOW() - make_interval(days => $2)   AS inactive,
            CASE WHEN COALESCE(a.pass_rate_pct, 0) < $3
                      AND COALESCE(a.units_completed, 0) > 0
                 THEN TRUE ELSE FALSE END             AS low_pass_rate,
            ars.seen_at                               AS seen_at
        FROM activity a
        LEFT JOIN total_units tu ON tu.grade = a.grade
        LEFT JOIN at_risk_seen ars ON ars.school_id = $1::uuid
                                   AND ars.student_id = a.student_id
        WHERE
            GREATEST(a.added_at, COALESCE(a.last_active, a.added_at))
                < NOW() - make_interval(days => $2)
            OR (COALESCE(a.pass_rate_pct, 0) < $3 AND COALESCE(a.units_completed, 0) > 0)
        ORDER BY inactive_days DESC NULLS LAST, pass_rate_pct ASC NULLS FIRST
        """,
        uuid.UUID(school_id),
        inactive_days_threshold,
        pass_rate_threshold,
        allowed_grades,
    )

    # Each student's OWN curriculum decides the denominator (#638).
    totals = (
        await total_units_by_student(pool, redis, rows, school_id)
        if pool is not None and redis is not None
        else {}
    )

    students = [
        {
            "student_id": str(r["student_id"]),
            "student_name": r["student_name"],
            "grade": r["grade"],
            "last_active": r["last_active"],
            "inactive_days": r["inactive_days"],
            "pass_rate_pct": round(float(r["pass_rate_pct"]), 1)
            if r["pass_rate_pct"] is not None
            else None,
            "units_completed": int(r["units_completed"]),
            "total_units": totals.get(str(r["student_id"]), 0),
            "risk_reasons": {
                "inactive": bool(r["inactive"]),
                "low_pass_rate": bool(r["low_pass_rate"]),
            },
            "is_seen": r["seen_at"] is not None,
            "seen_at": r["seen_at"],
        }
        for r in rows
    ]
    return {
        "school_id": school_id,
        "inactive_days_threshold": inactive_days_threshold,
        "pass_rate_threshold": pass_rate_threshold,
        "students": students,
        "total": len(students),
    }


async def mark_at_risk_student_seen(
    conn: asyncpg.Connection,
    school_id: str,
    student_id: str,
    teacher_id: str,
    seen: bool,
) -> dict:
    """Toggle the seen flag for an at-risk student."""
    if seen:
        row = await conn.fetchrow(
            """
            INSERT INTO at_risk_seen (school_id, student_id, seen_by, seen_at)
            VALUES ($1, $2, $3, NOW())
            ON CONFLICT (school_id, student_id) DO UPDATE SET
                seen_by = EXCLUDED.seen_by,
                seen_at = NOW()
            RETURNING seen_at
            """,
            uuid.UUID(school_id),
            uuid.UUID(student_id),
            uuid.UUID(teacher_id),
        )
        return {
            "school_id": school_id,
            "student_id": student_id,
            "seen": True,
            "seen_at": row["seen_at"],
        }
    else:
        await conn.execute(
            "DELETE FROM at_risk_seen WHERE school_id = $1 AND student_id = $2",
            uuid.UUID(school_id),
            uuid.UUID(student_id),
        )
        return {"school_id": school_id, "student_id": student_id, "seen": False, "seen_at": None}


async def send_at_risk_reminder(
    conn: asyncpg.Connection,
    school_id: str,
    student_id: str,
) -> dict:
    """
    Queue a push notification nudge for a specific at-risk student.

    Mirrors check_quiz_nudges — sends via the existing push task on the io queue.
    Returns immediately; delivery is fire-and-forget.
    """
    from src.core.celery_app import celery_app

    rows = await conn.fetch(
        """
        SELECT pt.device_token
        FROM push_tokens pt
        WHERE pt.student_id = $1
        """,
        uuid.UUID(student_id),
    )
    queued = False
    for row in rows:
        celery_app.send_task(
            "src.auth.tasks.send_push_notification_task",
            kwargs={
                "device_token": row["device_token"],
                "title": "Your teacher checked in!",
                "body": "Keep going — log in to StudyBuddy and continue where you left off.",
            },
            queue="io",
        )
        queued = True

    log.info(
        "at_risk_reminder_queued",
        school_id=school_id,
        student_id=student_id,
        tokens=len(rows),
    )
    return {"school_id": school_id, "student_id": student_id, "queued": queued}


# ── Refresh ───────────────────────────────────────────────────────────────────


async def refresh_materialized_views(pool: asyncpg.Pool) -> dict:
    """
    Refresh all report materialized views.

    Uses REFRESH MATERIALIZED VIEW (not CONCURRENTLY) so this works even
    when the views have no unique index populated. For production, prefer
    CONCURRENTLY to avoid brief read locks.
    """
    views = ["mv_class_summary", "mv_student_progress", "mv_feedback_summary"]
    async with pool.acquire() as conn:
        for view in views:
            await conn.execute(f"REFRESH MATERIALIZED VIEW {view}")
    log.info("materialized_views_refreshed", views=views)
    return {
        "refreshed_at": datetime.now(UTC),
        "views_refreshed": views,
    }
