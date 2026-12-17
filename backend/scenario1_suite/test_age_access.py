from datetime import date
from pathlib import Path

import pytest
import yaml

from src.consent.age_rules import ConsentMode, compute_age, may_learn

PINNED_TODAY = date(2026, 12, 17)
DATA = yaml.safe_load((Path(__file__).parent / "scenario1_test_data.yaml").read_text())
STUDENTS = DATA["students"]
STUDENT_IDS = [s["id"] for s in STUDENTS]


def _dob(student: dict) -> date:
    return date.fromisoformat(student["date_of_birth"])


def _student(student_id: str) -> dict:
    return next(s for s in STUDENTS if s["id"] == student_id)


@pytest.mark.parametrize("student_id", STUDENT_IDS)
def test_tc15_computed_age_matches_fixture(student_id):
    student = _student(student_id)
    assert compute_age(_dob(student), PINNED_TODAY) == student["expected_age"]


@pytest.mark.parametrize("student_id", STUDENT_IDS)
def test_tc30_restricted_mode_access_matches_fixture(student_id):
    student = _student(student_id)
    expected = student["expected_access_under_restrict"] == "allowed"
    assert may_learn(_dob(student), ConsentMode.RESTRICT_13_PLUS, PINNED_TODAY) is expected


def test_tc43_grade_does_not_unlock_access():
    student = _student("S-07")
    assert student["grade_setting"] == 9
    assert may_learn(_dob(student), ConsentMode.RESTRICT_13_PLUS, PINNED_TODAY) is False


def test_tc33_access_allowed_on_thirteenth_birthday():
    student = _student("S-01")
    assert may_learn(_dob(student), ConsentMode.RESTRICT_13_PLUS, date(2026, 12, 18)) is True


def test_tc33_access_denied_the_day_before_thirteenth_birthday():
    student = _student("S-01")
    assert may_learn(_dob(student), ConsentMode.RESTRICT_13_PLUS, PINNED_TODAY) is False
