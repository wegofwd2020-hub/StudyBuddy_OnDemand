#!/usr/bin/env bash
# Lists the Academy of Learning test accounts on the demo database.
# Prints names, emails, roles, grades, and classrooms. Never prints passwords.
# Run from anywhere on the server: bash scripts/demo/list_academy_users.sh
set -euo pipefail

cd "$(dirname "$0")/../.."

docker compose exec -T db sh -c 'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQL'
SELECT 'staff' AS kind, t.name, t.email, t.role, NULL::text AS grade,
       COALESCE(string_agg(DISTINCT c.name, ', '), '') AS classrooms
FROM teachers t
JOIN schools s ON s.school_id = t.school_id
LEFT JOIN classrooms c ON c.teacher_id = t.teacher_id
WHERE s.name = 'Academy of Learning'
GROUP BY t.teacher_id, t.name, t.email, t.role
UNION ALL
SELECT 'student', st.name, st.email, 'student', st.grade::text,
       COALESCE(string_agg(DISTINCT c.name, ', '), '') AS classrooms
FROM students st
JOIN schools s ON s.school_id = st.school_id
LEFT JOIN classroom_students cs ON cs.student_id = st.student_id
LEFT JOIN classrooms c ON c.classroom_id = cs.classroom_id
WHERE s.name = 'Academy of Learning'
GROUP BY st.student_id, st.name, st.email, st.grade
ORDER BY 1, 5, 2;
SQL
