/**
 * Unit tests for section 2.8 — Progress Page (`/progress`)
 * Covers TC-IDs: STU-29, STU-30
 *
 * Run with:
 *   npm test -- progress-page
 */

import { describe, it, expect, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import ProgressPage from "@/app/(student)/progress/page";
import { PROGRESS_STRINGS, lessonHref, quizHref } from "../e2e/data/progress-page";

// ---------------------------------------------------------------------------
// Shared mocks
// ---------------------------------------------------------------------------

vi.mock("next-intl", () => ({
  useTranslations: vi.fn(() => (key: string) => key),
}));

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));

vi.mock("@/components/student/OfflineBanner", () => ({
  OfflineBanner: () => null,
}));

const mockUseUnitHistory = vi.fn();

vi.mock("@/lib/hooks/useUnitHistory", () => ({
  useUnitHistory: () => mockUseUnitHistory(),
}));

const HISTORY = {
  summary: {
    units_completed: 1,
    units_in_progress: 1,
    first_attempt_pass_rate_pct: 50,
    total_time_spent_s: 3660,
  },
  per_unit: [
    {
      unit_id: "G8-SCI-001",
      unit_name: "Cells and Life",
      subject: "Science",
      lesson_viewed: true,
      quiz_attempts: 1,
      best_score: 88,
      passed: true,
      total_duration_s: 600,
      current: true,
    },
    {
      unit_id: "G8-MATH-002",
      unit_name: null,
      subject: "Mathematics",
      lesson_viewed: true,
      quiz_attempts: 2,
      best_score: 40,
      passed: false,
      total_duration_s: 60,
      current: true,
    },
    {
      unit_id: "G7-OLD-001",
      unit_name: "Old Stream Unit",
      subject: "Commerce",
      lesson_viewed: false,
      quiz_attempts: 1,
      best_score: 70,
      passed: true,
      total_duration_s: 0,
      current: false,
    },
  ],
  strongest_subject: "Science",
};

const EMPTY = {
  summary: {
    units_completed: 0,
    units_in_progress: 0,
    first_attempt_pass_rate_pct: null,
    total_time_spent_s: 0,
  },
  per_unit: [],
  strongest_subject: null,
};

function withHistory(data: unknown) {
  mockUseUnitHistory.mockReturnValue({ data, isLoading: false });
}

// ---------------------------------------------------------------------------
// STU-29 — Progress history renders: units with their results
// ---------------------------------------------------------------------------

describe("STU-29 — Progress history renders", () => {
  it("renders the page heading", () => {
    withHistory(HISTORY);
    render(<ProgressPage />);
    expect(
      screen.getByRole("heading", { name: PROGRESS_STRINGS.pageHeading }),
    ).toBeInTheDocument();
  });

  it("renders the summary tiles with their values", () => {
    withHistory(HISTORY);
    render(<ProgressPage />);
    expect(screen.getByText("Units completed")).toBeInTheDocument();
    expect(screen.getByText("In progress")).toBeInTheDocument();
    expect(screen.getByText("50%")).toBeInTheDocument();
    expect(screen.getByText("1h 1m")).toBeInTheDocument();
  });

  it("renders the unit name when the record has one", () => {
    withHistory(HISTORY);
    render(<ProgressPage />);
    expect(screen.getByText("Cells and Life")).toBeInTheDocument();
  });

  it("renders the subject for each current unit", () => {
    withHistory(HISTORY);
    render(<ProgressPage />);
    const scienceRow = screen.getByText("Cells and Life").closest("tr");
    expect(scienceRow?.querySelectorAll("td")[1]?.textContent).toBe("Science");
    const mathRow = screen.getByText("G8-MATH-002").closest("tr");
    expect(mathRow?.querySelectorAll("td")[1]?.textContent).toBe("Mathematics");
  });

  it("renders the best score as a percentage", () => {
    withHistory(HISTORY);
    render(<ProgressPage />);
    expect(screen.getByText("88%")).toBeInTheDocument();
    expect(screen.getByText("40%")).toBeInTheDocument();
  });

  it("renders the attempt count for each unit", () => {
    withHistory(HISTORY);
    render(<ProgressPage />);
    const row = screen.getByText("G8-MATH-002").closest("tr");
    expect(row?.querySelectorAll("td")[3]?.textContent).toBe("2");
  });

  it("passed unit renders its score in the green pass style", () => {
    withHistory(HISTORY);
    const { container } = render(<ProgressPage />);
    expect(container.querySelector("span.text-green-600")).toBeTruthy();
  });

  it("not-passed unit renders the Not passed yet marker", () => {
    withHistory(HISTORY);
    render(<ProgressPage />);
    expect(screen.getByLabelText("Not passed yet")).toBeInTheDocument();
  });

  it("each current unit has a Lesson link with the correct href", () => {
    withHistory(HISTORY);
    render(<ProgressPage />);
    const links = screen.getAllByRole("link", { name: PROGRESS_STRINGS.lessonBtn });
    for (const unit of HISTORY.per_unit.filter((u) => u.current)) {
      expect(
        links.find((el) => el.getAttribute("href") === lessonHref(unit.unit_id)),
      ).toBeTruthy();
    }
  });

  it("each current unit has a Retry quiz link with the correct href", () => {
    withHistory(HISTORY);
    render(<ProgressPage />);
    const links = screen.getAllByRole("link", { name: PROGRESS_STRINGS.retryQuizBtn });
    for (const unit of HISTORY.per_unit.filter((u) => u.current)) {
      expect(
        links.find((el) => el.getAttribute("href") === quizHref(unit.unit_id)),
      ).toBeTruthy();
    }
  });

  it("falls back to the unit id when no name is available", () => {
    withHistory(HISTORY);
    render(<ProgressPage />);
    expect(screen.getByText("G8-MATH-002")).toBeInTheDocument();
  });

  it("units from an earlier curriculum are hidden until the group is opened", () => {
    withHistory(HISTORY);
    render(<ProgressPage />);
    expect(screen.queryByText("Old Stream Unit")).toBeNull();
    const toggle = screen.getByRole("button", {
      name: /From earlier curricula \(1 unit\)/,
    });
    expect(toggle).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(toggle);
    expect(screen.getByText("Old Stream Unit")).toBeInTheDocument();
    expect(toggle).toHaveAttribute("aria-expanded", "true");
  });

  it("shows loading skeletons while fetching", () => {
    mockUseUnitHistory.mockReturnValue({ data: undefined, isLoading: true });
    const { container } = render(<ProgressPage />);
    expect(container.querySelector("[data-slot='skeleton']")).toBeTruthy();
  });
});

// ---------------------------------------------------------------------------
// STU-30 — Empty state: no activity
// ---------------------------------------------------------------------------

describe("STU-30 — Empty state when no history", () => {
  it("renders empty state message when there are no units", () => {
    withHistory(EMPTY);
    render(<ProgressPage />);
    expect(screen.getByText(PROGRESS_STRINGS.emptyMessage)).toBeInTheDocument();
  });

  it("renders Browse Subjects link in empty state", () => {
    withHistory(EMPTY);
    render(<ProgressPage />);
    const link = screen.getByRole("link", { name: PROGRESS_STRINGS.browseSubjects });
    expect(link.getAttribute("href")).toBe("/subjects");
  });

  it("renders Clock icon (svg) in empty state", () => {
    withHistory(EMPTY);
    const { container } = render(<ProgressPage />);
    expect(container.querySelector("svg")).toBeTruthy();
  });

  it("does not render the unit table in empty state", () => {
    withHistory(EMPTY);
    render(<ProgressPage />);
    expect(screen.queryByText("Unit progress")).toBeNull();
  });

  it("first attempt pass rate is absent, not 0%, before any quiz", () => {
    withHistory({
      ...HISTORY,
      summary: { ...HISTORY.summary, first_attempt_pass_rate_pct: null },
    });
    render(<ProgressPage />);
    expect(screen.getByText("—", { selector: "p.text-xl" })).toBeInTheDocument();
  });

  it("empty state string is correct", () => {
    expect(PROGRESS_STRINGS.emptyMessage).toBe(
      "No sessions yet. Start learning to track progress.",
    );
  });
});

// ---------------------------------------------------------------------------
// Href helpers
// ---------------------------------------------------------------------------

describe("Progress page href helpers", () => {
  it("lessonHref returns /lesson/[unit_id]", () => {
    expect(lessonHref("G8-SCI-001")).toBe("/lesson/G8-SCI-001");
  });

  it("quizHref returns /quiz/[unit_id]", () => {
    expect(quizHref("G8-SCI-001")).toBe("/quiz/G8-SCI-001");
  });
});
