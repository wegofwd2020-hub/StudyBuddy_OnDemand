/**
 * tests/e2e/student_flow.spec.ts
 *
 * Critical-path E2E tests for the student learning loop.
 *
 * Covers 3 paths:
 *   1. Public landing page — hero heading and sign-in CTA visible (no auth)
 *   2. Curriculum map → lesson navigation (authenticated)
 *   3. Lesson → quiz → result screen → progress history (authenticated, full loop)
 *
 * Auth strategy: same pattern as personas/student-accessibility.spec.ts
 *   - sb_dev_session cookie  → satisfies server-component layout check
 *   - sb_token in localStorage → satisfies Axios API-client Bearer header
 *
 * All backend API calls are intercepted with page.route() — no live backend needed.
 */

import { test, expect } from "@playwright/test";
import type { Page } from "@playwright/test";
import { makeStudentToken, devSessionCookie } from "./helpers/tokens";
import {
  MOCK_CURRICULUM_TREE,
  MOCK_PROGRESS_WITH_STATUS,
} from "./data/curriculum-map-page";
import {
  MOCK_LESSON_WITH_AUDIO,
  MOCK_AUDIO_URL_RESPONSE,
  LESSON_STRINGS,
} from "./data/lesson-page";
import {
  MOCK_QUIZ,
  MOCK_BACKEND_QUIZ_RESPONSE,
  MOCK_QUIZ_DISPLAY_TITLE,
  MOCK_SESSION_ID,
  MOCK_CORRECT_INDEXES,
  QUIZ_EXPLANATIONS,
  correctOptionText,
  QUIZ_STRINGS,
} from "./data/quiz-page";
// MOCK_PROGRESS_HISTORY not imported — stubProgressApis uses inline backend-format response
// (getProgressHistory maps /progress/student backend shape; frontend ProgressHistory type differs)
import { HERO, NAV_LINKS } from "./data/landing-page";

// ---------------------------------------------------------------------------
// Auth + API stub helpers
// ---------------------------------------------------------------------------

const STUDENT_TOKEN = makeStudentToken();

async function setupStudentAuth(page: Page) {
  await page
    .context()
    .addCookies([devSessionCookie("Alex Student", "alex@test.invalid")]);
  await page.addInitScript(
    (token) => localStorage.setItem("sb_token", token),
    STUDENT_TOKEN,
  );
}

async function stubCommonApis(page: Page) {
  await page.route("**/api/v1/subscription/status**", (route) =>
    route.fulfill({ status: 200, json: { status: "active", plan: "student" } }),
  );
  await page.route("**/api/v1/analytics/student/stats**", (route) =>
    route.fulfill({
      status: 200,
      json: {
        streak_days: 3,
        session_dates: [],
        lessons_viewed: 5,
        quizzes_completed: 3,
        pass_rate: 1.0,
        avg_score: 90,
        audio_sessions: 1,
        period: "30d",
      },
    }),
  );
}

async function stubCurriculumApis(page: Page) {
  await page.route("**/api/v1/curriculum/tree**", (route) =>
    route.fulfill({ status: 200, json: MOCK_CURRICULUM_TREE }),
  );
  await page.route("**/api/v1/progress/history**", (route) =>
    route.fulfill({ status: 200, json: MOCK_PROGRESS_WITH_STATUS }),
  );
}

async function stubLessonApis(page: Page) {
  await page.route("**/api/v1/content/G8-SCI-001/lesson**", (route) =>
    route.fulfill({ status: 200, json: MOCK_LESSON_WITH_AUDIO }),
  );
  await page.route("**/api/v1/content/G8-SCI-001/lesson/audio**", (route) =>
    route.fulfill({ status: 200, json: MOCK_AUDIO_URL_RESPONSE }),
  );
}

async function stubQuizApis(page: Page) {
  // Stub must return BackendQuizResponse shape — getQuiz() in content.ts maps it.
  await page.route("**/api/v1/content/G8-SCI-001/quiz**", (route) =>
    route.fulfill({ status: 200, json: MOCK_BACKEND_QUIZ_RESPONSE }),
  );
  // POST /progress/session — actual URL used by startSession() in progress.ts
  // Use function predicate: glob "**/api/v1/progress/session" (no trailing **)
  // is ambiguous in Playwright's LIFO resolver when the more-specific
  // "/*/answer" and "/*/end" patterns are registered after it.
  await page.route(
    (url) => url.pathname === "/api/v1/progress/session",
    (route) => route.fulfill({ status: 200, json: { session_id: MOCK_SESSION_ID } }),
  );
  // POST /progress/session/{id}/answer
  //
  // Grading is server-side now: the client posts only the option it picked, and
  // the response carries the verdict plus the reveal (correct_index +
  // explanation), which the quiz payload no longer contains. The stub grades the
  // same way the real endpoint does — by looking the question up — rather than
  // blindly answering `correct: true`, so the spec would catch the player sending
  // the wrong question_id.
  await page.route("**/api/v1/progress/session/*/answer", (route) => {
    const body = route.request().postDataJSON() as {
      question_id: string;
      student_answer: number;
    };
    const i = MOCK_QUIZ.questions.findIndex((q) => q.question_id === body.question_id);
    if (i === -1) {
      route.fulfill({ status: 400, json: { detail: { error: "unknown_question" } } });
      return;
    }
    // An acknowledgement only since #684 — no verdict, no key, no explanation.
    // Returning them here let a student read the answer and re-answer for a
    // perfect score. The reveal now comes with /end below.
    route.fulfill({ status: 200, json: { answer_id: "", recorded: true } });
  });
  // POST /progress/session/{id}/end — backend returns total_questions, not total
  await page.route("**/api/v1/progress/session/*/end", (route) =>
    route.fulfill({
      status: 200,
      json: {
        session_id: MOCK_SESSION_ID,
        score: 3,
        total_questions: 3,
        passed: true,
        attempt_number: 1,
        ended_at: new Date().toISOString(),
        // The answer key, released only now that the attempt is closed (#684).
        reveal: MOCK_QUIZ.questions.map((q, i) => ({
          question_id: q.question_id,
          correct_index: MOCK_CORRECT_INDEXES[i],
          explanation: QUIZ_EXPLANATIONS[i],
          your_answer: MOCK_CORRECT_INDEXES[i],
          correct: true,
        })),
      },
    }),
  );
}

async function stubProgressApis(page: Page) {
  // GET /student/progress — per-unit status for the Curriculum Map and the
  // Subjects page (#677). Left unstubbed it falls through to the proxy and
  // logs ECONNREFUSED on every run; the pages then render every unit as
  // "not started", which is a silent dependence on a failure.
  await page.route("**/api/v1/student/progress**", (route) =>
    route.fulfill({
      status: 200,
      json: {
        curriculum_id: "default-2026-g8",
        pending_count: 0,
        needs_retry_count: 0,
        subjects: [],
      },
    }),
  );

  // useProgressHistory → getProgressHistory → GET /progress/student?limit=...
  // Response must match the backend shape that getProgressHistory maps from.
  await page.route("**/api/v1/progress/student**", (route) =>
    route.fulfill({
      status: 200,
      json: {
        student_id: "test-student-001",
        sessions: [
          {
            session_id: "sess-001",
            unit_id: "G8-SCI-001",
            curriculum_id: "default-2026-g8",
            subject: "Science",
            started_at: "2026-03-25T10:00:00Z",
            ended_at: "2026-03-25T10:15:00Z",
            score: 3,
            total_questions: 3,
            completed: true,
            passed: true,
            attempt_number: 1,
          },
        ],
      },
    }),
  );

  // GET /student/progress/units — registered after the broad /student/progress**
  // stub above, so it takes precedence for this path.
  await page.route("**/api/v1/student/progress/units**", (route) =>
    route.fulfill({
      status: 200,
      json: {
        summary: {
          units_completed: 1,
          units_in_progress: 0,
          first_attempt_pass_rate_pct: 100,
          total_time_spent_s: 900,
        },
        per_unit: [
          {
            unit_id: "G8-SCI-001",
            unit_name: null,
            subject: "Science",
            lesson_viewed: true,
            quiz_attempts: 1,
            best_score: 100,
            passed: true,
            total_duration_s: 900,
            current: true,
          },
        ],
        strongest_subject: "Science",
      },
    }),
  );
}

// ---------------------------------------------------------------------------
// Test 1 — Public landing page (no auth)
// ---------------------------------------------------------------------------

test("public landing page — hero heading and sign-in CTA visible", async ({ page }) => {
  await page.goto("/");
  await page.waitForLoadState("networkidle");

  // Hero heading
  await expect(page.getByRole("heading", { name: HERO.heading })).toBeVisible();

  // Sign in link in nav. exact:true avoids matching the hero's
  // "Already a teacher? Sign in" link, which also contains "Sign in".
  await expect(
    page.getByRole("link", { name: NAV_LINKS[1].text, exact: true }),
  ).toBeVisible();
});

// ---------------------------------------------------------------------------
// Test 2 — Authenticated curriculum map → open lesson
// ---------------------------------------------------------------------------

test("curriculum map → lesson navigation", async ({ page }) => {
  await setupStudentAuth(page);
  await stubCommonApis(page);
  await stubCurriculumApis(page);
  await stubLessonApis(page);

  // Navigate to curriculum map
  await page.goto("/curriculum");
  await page.waitForLoadState("networkidle");

  // Cell Biology unit must be visible. Each BookSpine renders its title twice
  // (visible label + sr-only), so scope to the first match.
  await expect(page.getByText("Cell Biology").first()).toBeVisible();

  // Click the Lesson link for G8-SCI-001 and land on the lesson page.
  // The link href is /lesson/G8-SCI-001; we navigate directly to be
  // resilient to any selector change in the curriculum map component.
  await page.goto("/lesson/G8-SCI-001");
  await page.waitForLoadState("networkidle");

  // Lesson title from mock
  await expect(page.getByText(MOCK_LESSON_WITH_AUDIO.title)).toBeVisible();

  // First section heading
  await expect(page.getByText(MOCK_LESSON_WITH_AUDIO.sections[0].heading)).toBeVisible();

  // Take Quiz CTA must be present
  await expect(
    page.getByRole("link", { name: LESSON_STRINGS.takeQuizBtn }),
  ).toBeVisible();
});

// ---------------------------------------------------------------------------
// Test 3 — Lesson → quiz → result screen → progress history
// ---------------------------------------------------------------------------

test("student learning loop: lesson → quiz → result → progress", async ({ page }) => {
  await setupStudentAuth(page);
  await stubCommonApis(page);
  await stubLessonApis(page);
  await stubQuizApis(page);

  // ── Step 1: open lesson ───────────────────────────────────────────────────
  await page.goto("/lesson/G8-SCI-001");
  await page.waitForLoadState("networkidle");

  await expect(page.getByText(MOCK_LESSON_WITH_AUDIO.title)).toBeVisible();

  // Key Points section
  await expect(page.getByText(MOCK_LESSON_WITH_AUDIO.key_points[0])).toBeVisible();

  // ── Step 2: navigate to quiz ──────────────────────────────────────────────
  await page.getByRole("link", { name: LESSON_STRINGS.takeQuizBtn }).click();
  await page.waitForURL("**/quiz/G8-SCI-001**");
  await page.waitForLoadState("networkidle");

  // Quiz title — getQuiz() constructs "Quiz — Set {n}" from the backend set_number
  await expect(page.getByText(MOCK_QUIZ_DISPLAY_TITLE)).toBeVisible();

  // ── Step 3: answer all 3 questions correctly (#532 defer-results flow) ─────
  // Answers submit as they are picked; no verdict is shown mid-quiz. The student
  // moves with Next, then finishes.
  for (let i = 0; i < MOCK_QUIZ.questions.length; i++) {
    const q = MOCK_QUIZ.questions[i];
    const isLast = i === MOCK_QUIZ.questions.length - 1;

    // Question text visible
    await expect(page.getByText(q.question)).toBeVisible();

    // Select the correct option. The quiz payload no longer carries the answer
    // key, so the fixture supplies it — the page itself cannot know it yet.
    // Picking the option submits it in the background; nothing is revealed.
    await page.getByRole("button", { name: correctOptionText(i) }).click();

    // No verdict mid-quiz: the explanation must NOT appear yet.
    await expect(page.getByText(QUIZ_EXPLANATIONS[i])).toHaveCount(0);

    // Advance (Next) until the last question, then finish. `exact` avoids the
    // Next.js dev-tools button, whose accessible name also contains "Next".
    if (!isLast) {
      await page.getByRole("button", { name: QUIZ_STRINGS.nextBtn, exact: true }).click();
    }
  }
  // All questions answered, so Finish goes straight to the summary (no blank warning).
  await page.getByRole("button", { name: QUIZ_STRINGS.finishBtn }).click();

  // ── Step 4: summary shows a passing score and the withheld verdicts ───────
  // score_label = "Score: {score}/{total} ({pct}%)" → "Score: 3/3 (100%)"
  // Use regex to avoid strict-mode violation from other elements containing "3".
  await expect(page.getByText(/Score: 3\/3/)).toBeVisible();
  await expect(
    page.getByRole("heading", { name: QUIZ_STRINGS.summaryHeading }),
  ).toBeVisible();
  // Explanations, withheld during the quiz, are now revealed on the summary.
  await expect(page.getByText(QUIZ_EXPLANATIONS[0])).toBeVisible();

  // ── Step 5: progress history reflects the completed unit ─────────────────
  await stubProgressApis(page);
  await page.goto("/progress");
  await page.waitForLoadState("networkidle");

  // getProgressHistory maps unit_title from unit_id (backend doesn't return title)
  await expect(page.getByText("G8-SCI-001")).toBeVisible();
});
