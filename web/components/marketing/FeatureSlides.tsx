"use client";

import { useCallback, useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, Download } from "lucide-react";

type Slide = {
  kicker: string;
  title: string;
  accent: string; // Tailwind background class for the accent bar
  text: string; // Tailwind text class for the kicker
  points: string[];
};

// Content mirrors studybuddy_feature_deck.pptx (12 slides).
const SLIDES: Slide[] = [
  {
    kicker: "StudyBuddy OnDemand · Feature guide",
    title: "Lessons, always current.",
    accent: "bg-green-700",
    text: "text-amber-300",
    points: [
      "AI-powered lessons, quizzes and tutorials, scoped to your curriculum.",
      "You stay in control of every unit that reaches students.",
      "Early access · For teachers and school leaders.",
    ],
  },
  {
    kicker: "What it is",
    title: "A bridge from the classroom to the world students live in",
    accent: "bg-teal-600",
    text: "text-teal-700",
    points: [
      "Each draft is scoped by six dimensions: curriculum, grade, language, prior coverage, format and real-world framing.",
      "Teachers approve every unit before a student sees it.",
    ],
  },
  {
    kicker: "Your workflow",
    title: "Adopt, adjust, assign, review",
    accent: "bg-amber-600",
    text: "text-amber-700",
    points: [
      "Adopt a curriculum your school has adopted.",
      "Adjust any unit's content where your school allows it.",
      "Assign the unit to your class.",
      "Review how students are doing on lessons and quizzes.",
    ],
  },
  {
    kicker: "Curriculum catalog",
    title: "Start from a unit that already fits your course",
    accent: "bg-sky-600",
    text: "text-sky-700",
    points: [
      "Units are organised by grade, subject and unit.",
      "Each unit lists its sections, key points and quiz sets.",
      "Your school controls which units reach which class.",
    ],
  },
  {
    kicker: "Review and control",
    title: "You review first. Every unit shows its status.",
    accent: "bg-green-700",
    text: "text-green-700",
    points: [
      "Statuses run draft, pending, approved, published.",
      "Students see a unit only after it is published.",
      "Approval and publishing are recorded.",
    ],
  },
  {
    kicker: "Lessons",
    title: "Each lesson has the structure students need",
    accent: "bg-teal-600",
    text: "text-teal-700",
    points: [
      "Introduction, core concepts, worked examples, real-world applications, summary.",
      "Examples students recognise, chosen for the topic.",
      "Reading level and depth follow the grade you set.",
    ],
  },
  {
    kicker: "Tutorials and experiments",
    title: "Step-by-step help when a student is stuck",
    accent: "bg-violet-600",
    text: "text-violet-700",
    points: [
      "Step-by-step walkthroughs with visuals.",
      "Hands-on experiments with clear steps and questions.",
    ],
  },
  {
    kicker: "Quizzes",
    title: "Quizzes that check understanding right away",
    accent: "bg-rose-500",
    text: "text-rose-600",
    points: [
      "Three quiz sets per unit, drawn from a larger pool.",
      "Per-question feedback as students answer.",
      "Grading happens on the server, not in the browser.",
    ],
  },
  {
    kicker: "Class view and reports",
    title: "See how each class and student is doing",
    accent: "bg-sky-600",
    text: "text-sky-700",
    points: [
      "Lessons viewed and quizzes completed, by class.",
      "Reports flag students who may need help.",
      "Students can rate a lesson and leave a note. You decide the follow-up.",
    ],
  },
  {
    kicker: "Languages and access",
    title: "English by default, with more languages and accessible design",
    accent: "bg-violet-600",
    text: "text-violet-700",
    points: [
      "English, French and Spanish content is pre-generated and ready when students open it.",
      "Designed toward WCAG 2.1 AA; accessibility work is ongoing.",
      "Audio lessons come with text alternatives.",
    ],
  },
  {
    kicker: "Privacy and trust",
    title: "Built for schools, with AI labelled on every piece",
    accent: "bg-green-700",
    text: "text-green-700",
    points: [
      "Accounts are provisioned by the school; no parental-consent step for students.",
      "Only name, email, grade and language are collected. No advertising trackers.",
      "Every lesson, quiz and tutorial is labelled as AI-generated.",
    ],
  },
  {
    kicker: "Try it",
    title: "See it working in the live demo",
    accent: "bg-amber-600",
    text: "text-amber-700",
    points: [
      "Teacher demo: demo.usestudybuddy.com",
      "Walk the curriculum catalog, then a classroom view.",
    ],
  },
];

export function FeatureSlides() {
  const [index, setIndex] = useState(0);
  const total = SLIDES.length;

  const prev = useCallback(() => setIndex((i) => Math.max(0, i - 1)), []);
  const next = useCallback(() => setIndex((i) => Math.min(total - 1, i + 1)), [total]);

  // Keyboard navigation: arrow keys and Home/End. Ignored while typing in a field.
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA") return;
      if (e.key === "ArrowRight" || e.key === "PageDown") next();
      else if (e.key === "ArrowLeft" || e.key === "PageUp") prev();
      else if (e.key === "Home") setIndex(0);
      else if (e.key === "End") setIndex(total - 1);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [next, prev, total]);

  const slide = SLIDES[index];

  return (
    <section
      aria-roledescription="carousel"
      aria-label="StudyBuddy feature slides"
      className="mx-auto max-w-4xl px-6 py-10"
    >
      <div className="overflow-hidden rounded-2xl border bg-white shadow-sm">
        <div className={`h-2 w-full ${slide.accent}`} aria-hidden="true" />
        <div className="min-h-[340px] p-8 sm:p-12">
          <p
            className={`mb-2 text-sm font-semibold tracking-widest uppercase ${slide.text}`}
          >
            {slide.kicker}
          </p>
          <h2 className="mb-6 text-3xl font-bold text-gray-900 sm:text-4xl">
            {slide.title}
          </h2>
          <ul className="space-y-3 text-lg leading-relaxed text-gray-700">
            {slide.points.map((p) => (
              <li key={p} className="flex gap-3">
                <span
                  aria-hidden="true"
                  className="mt-2 h-2 w-2 shrink-0 rounded-full bg-gray-400"
                />
                <span>{p}</span>
              </li>
            ))}
          </ul>
        </div>
        <div className="flex items-center justify-between gap-4 border-t px-6 py-4">
          <button
            type="button"
            onClick={prev}
            disabled={index === 0}
            aria-label="Previous slide"
            className="inline-flex items-center gap-1 rounded-lg px-3 py-2 text-sm font-semibold text-gray-700 hover:bg-gray-100 disabled:opacity-40"
          >
            <ChevronLeft className="h-4 w-4" aria-hidden="true" /> Previous
          </button>
          <div
            className="flex items-center gap-2"
            role="group"
            aria-label="Choose a slide"
          >
            {SLIDES.map((s, i) => (
              <button
                key={s.title}
                type="button"
                onClick={() => setIndex(i)}
                aria-label={`Go to slide ${i + 1}`}
                aria-current={i === index ? "step" : undefined}
                className={`h-2.5 w-2.5 rounded-full ${i === index ? "bg-gray-900" : "bg-gray-300 hover:bg-gray-400"}`}
              />
            ))}
          </div>
          <button
            type="button"
            onClick={next}
            disabled={index === total - 1}
            aria-label="Next slide"
            className="inline-flex items-center gap-1 rounded-lg px-3 py-2 text-sm font-semibold text-gray-700 hover:bg-gray-100 disabled:opacity-40"
          >
            Next <ChevronRight className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      </div>
      <p aria-live="polite" className="mt-3 text-center text-sm text-gray-500">
        Slide {index + 1} of {total}
      </p>
      <div className="mt-8 text-center">
        <a
          href="/downloads/studybuddy_feature_deck.pptx"
          className="inline-flex items-center gap-2 rounded-lg border px-4 py-2.5 text-sm font-semibold text-gray-800 hover:bg-gray-50"
        >
          <Download className="h-4 w-4" aria-hidden="true" /> Download the slides (PPTX)
        </a>
      </div>
    </section>
  );
}
