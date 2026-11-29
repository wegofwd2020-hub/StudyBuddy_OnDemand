// ─── Curriculum ──────────────────────────────────────────────────────────────

export interface Unit {
  unit_id: string;
  title: string;
  subject: string;
  grade: number;
  sort_order: number;
  has_lab: boolean;
  /**
   * Whether generated content exists for this unit. Absent (undefined) is
   * treated as available — only an explicit `false` greys out / disables
   * selection so the click doesn't dead-end on a "Could not load" 404
   * (#468/#469).
   */
  has_content?: boolean;
}

export interface Subject {
  subject: string;
  units: Unit[];
}

export interface CurriculumTree {
  curriculum_id: string;
  grade: number;
  subjects: Subject[];
}

// ─── Content ─────────────────────────────────────────────────────────────────

export interface LessonSection {
  heading: string;
  body: string;
}

export interface VisualHint {
  query: string;
  caption: string;
  placement: string;
}

export interface WikimediaImage {
  url: string;
  thumbnail_url: string;
  title: string;
  attribution: string;
  license: string;
}

export interface LessonContent {
  unit_id: string;
  title: string;
  grade: number;
  subject: string;
  lang: string;
  sections: LessonSection[];
  key_points: string[];
  visual_hints?: VisualHint[];
  has_audio: boolean;
}

export interface AudioUrlResponse {
  url: string;
  expires_in: number;
}

export interface QuizQuestion {
  index: number;
  /** The content's own question id (`q1`…`qN`) — what the server grades against. */
  question_id: string;
  question: string;
  options: string[];
  // No correct_index / explanation: the answer key is not sent to the browser
  // at all during the attempt. It arrives with the SUMMARY (#684) — see
  // `QuestionReveal` on SessionEndResponse.
}

export interface QuizContent {
  unit_id: string;
  title: string;
  pass_threshold: number;
  questions: QuizQuestion[];
  subject?: string;
  /** The unit's own title, shown on the result screen beside the subject.
   *  "MATHEMATICS" alone does not say WHICH unit the score belongs to
   *  (reported 2026-08-31). Optional: absent for a unit not in
   *  curriculum_units, where the screen simply omits it. */
  unit_title?: string | null;
}

export interface VisualItem {
  src: string;
  alt: string;
  caption?: string;
  poster?: string; // for kind="video"
  duration?: string; // for kind="video"
}

export interface VisualBlock {
  kind: "image" | "image-grid" | "animated-svg" | "video";
  heading?: string;
  items: VisualItem[];
}

export interface TutorialSection {
  section_id: string;
  title: string;
  content: string;
  visuals?: VisualBlock[];
  examples: string[];
  practice_question: string;
}

export interface TutorialContent {
  unit_id: string;
  title: string;
  sections: TutorialSection[];
  common_mistakes: string[];
}

export interface ExperimentStep {
  step: number;
  instruction: string;
}

export interface ExperimentContent {
  unit_id: string;
  title: string;
  materials: string[];
  steps: ExperimentStep[];
  safety_notes: string[];
  expected_outcome: string;
}

// ─── Progress ────────────────────────────────────────────────────────────────

export interface SessionStartResponse {
  session_id: string;
}

/**
 * Acknowledgement that an answer was recorded. Carries no verdict (#684):
 * returning the key here let a student read the right option and re-answer for
 * a perfect score, since re-answering overwrites the verdict.
 */
export interface AnswerResponse {
  recorded: boolean;
}

export interface QuestionReveal {
  question_id: string;
  correct_index: number;
  explanation: string;
  /** What the student picked; null if left blank or recorded pre-#667. */
  your_answer: number | null;
  correct: boolean;
}

export interface SessionEndResponse {
  score: number;
  total: number;
  passed: boolean;
  attempt_number: number;
  /** The answer key, released only once the attempt is closed (#684). */
  reveal?: QuestionReveal[];
}

export type UnitStatus = "completed" | "needs_retry" | "in_progress" | "not_started";

export interface ProgressSession {
  session_id: string;
  unit_id: string;
  unit_title: string;
  subject: string;
  started_at: string;
  ended_at: string | null;
  score: number | null;
  total: number | null;
  passed: boolean | null;
  attempt_number: number;
}

/** Per-unit progress as the SERVER reports it (see `useProgressMap`). */
export interface UnitProgress {
  unit_id: string;
  status: UnitStatus;
  best_score: number | null;
  attempts: number;
  last_attempted_at: string | null;
}

export interface ProgressHistory {
  sessions: ProgressSession[];
}

// ─── Analytics ───────────────────────────────────────────────────────────────

export interface LessonViewStartResponse {
  view_id: string;
}

export interface StudentStats {
  streak_days: number;
  lessons_viewed: number;
  quizzes_completed: number;
  pass_rate: number;
  avg_score: number;
  audio_sessions: number;
  session_dates: string[];
  /** `current` is false for a subject the student only has history in (#758). */
  subject_breakdown: {
    subject: string;
    attempts: number;
    pass_rate: number;
    current: boolean;
  }[];
}

// ─── Feedback ────────────────────────────────────────────────────────────────

export type FeedbackRating = "up" | "down";

export interface FeedbackPayload {
  unit_id: string;
  content_type: "lesson" | "quiz" | "experiment" | "tutorial";
  rating: FeedbackRating;
  comment?: string;
}

// ─── Student dashboard (#640) ────────────────────────────────────────────────

export interface SubjectProgress {
  subject: string;
  units_total: number;
  units_completed: number;
  pct: number;
  /** null — not 0 — when nothing has been answered in the subject yet. */
  avg_score: number | null;
}

export interface Standing {
  you: number;
  cohort: number;
  cohort_size: number;
  grade: number;
}

export interface NextUnit {
  unit_id: string;
  title: string;
  subject: string;
  /** null when the lesson can't be read or is too thin to estimate from —
   *  the card omits the line rather than printing a guess. */
  estimated_minutes: number | null;
}

export interface StudentDashboard {
  summary: {
    units_completed: number;
    units_total: number;
    quizzes_passed: number;
    current_streak_days: number;
    total_time_minutes: number;
    avg_quiz_score: number;
  };
  subject_progress: SubjectProgress[];
  next_unit: NextUnit | null;
  /** Absent when the cohort is too small to aggregate without disclosure. */
  standing: Standing | null;
  recent_activity: {
    type: string;
    unit_id: string;
    title: string;
    score: number | null;
    at: string;
  }[];
}

// ─── Student progress history ────────────────────────────────────────────────

export interface UnitHistorySummary {
  units_completed: number;
  units_in_progress: number;
  /** null — not 0 — before the student has taken any first attempt. */
  first_attempt_pass_rate_pct: number | null;
  total_time_spent_s: number;
}

export interface UnitHistoryItem {
  unit_id: string;
  unit_name: string | null;
  subject: string;
  lesson_viewed: boolean;
  quiz_attempts: number;
  best_score: number | null;
  passed: boolean;
  total_duration_s: number;
  /** false for a unit from a curriculum the student is no longer served (#758). */
  current: boolean;
}

export interface UnitHistoryResponse {
  summary: UnitHistorySummary;
  per_unit: UnitHistoryItem[];
  strongest_subject: string | null;
}
