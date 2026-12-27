# Academy of Learning — test accounts

Test data on the **demo** site (`demo.usestudybuddy.com`). Used for manual QA only.
Not real people; the `academy.test` domain is reserved for testing.

## Sign in

- Sign in at `/auth/login` (school login), with the email and the shared test password.
- The shared password is given separately. It is not stored in this repo.
- Every account is forced to change its password on first sign-in.
- Temporary passwords expire 30 days after the seed runs.

## School admin

| Name | Email | Role |
|---|---|---|
| Siva Mambakkam | siva.mambakkam@gmail.com | school_admin |

## Classrooms, teachers, students

Each grade has one teacher, one classroom linked to that grade's default
curriculum, and two students.

| Grade | Teacher email | Classroom | Curriculum | Students |
|---|---|---|---|---|
| 8 | teacher.g8@academy.test | Grade 8 Test Class | default-2026-g8 | student.g8a@academy.test, student.g8b@academy.test |
| 9 | teacher.g9@academy.test | Grade 9 Test Class | default-2026-g9 | student.g9a@academy.test, student.g9b@academy.test |
| 10 | teacher.g10@academy.test | Grade 10 Test Class | default-2026-g10 | student.g10a@academy.test, student.g10b@academy.test |
| 11 | teacher.g11@academy.test | Grade 11 Test Class | default-2026-g11 | student.g11a@academy.test, student.g11b@academy.test |
| 12 | teacher.g12@academy.test | Grade 12 Test Class | default-2026-g12 | student.g12a@academy.test, student.g12b@academy.test |

Grades 5 to 7 have no published curriculum yet, so they are not included.

Student names are `Student Grade N A` and `Student Grade N B`.
Teacher names are `Teacher Grade N`.

## Listing the accounts on the server

```bash
cd /opt/studybuddy
bash scripts/demo/list_academy_users.sh
```

The script prints every school-admin, teacher, and student for the school,
with their grade and classroom. It never prints passwords.

## Creating or refreshing the accounts

The seed is idempotent, so re-running it updates existing rows.

```bash
docker compose exec -it api python scripts/seed_academy_of_learning.py --dry-run
docker compose exec -it api python scripts/seed_academy_of_learning.py
```

The second command prompts for the shared password.
