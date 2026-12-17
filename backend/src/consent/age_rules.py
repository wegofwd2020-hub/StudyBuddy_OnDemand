from datetime import date
from enum import StrEnum

RESTRICT_MIN_AGE = 13


class ConsentMode(StrEnum):
    RESTRICT_13_PLUS = "RESTRICT_13_PLUS"


def compute_age(date_of_birth: date, today: date) -> int:
    before_birthday = (today.month, today.day) < (date_of_birth.month, date_of_birth.day)
    return today.year - date_of_birth.year - before_birthday


def may_learn(date_of_birth: date, mode: ConsentMode, today: date) -> bool:
    return compute_age(date_of_birth, today) >= RESTRICT_MIN_AGE
