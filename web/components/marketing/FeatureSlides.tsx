"use client";

import { useCallback, useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, Download } from "lucide-react";
import deck from "@/content/features/slides.json";

const SLIDES = deck.slides;

export function FeatureSlides() {
  const [index, setIndex] = useState(0);
  const total = SLIDES.length;

  const prev = useCallback(() => setIndex((i) => Math.max(0, i - 1)), []);
  const next = useCallback(() => setIndex((i) => Math.min(total - 1, i + 1)), [total]);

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
        <div
          className="h-2 w-full"
          style={{ backgroundColor: slide.accent }}
          aria-hidden="true"
        />
        <div className="min-h-[340px] p-8 sm:p-12">
          <p
            className="mb-2 text-sm font-semibold tracking-widest uppercase"
            style={{ color: slide.kickerColor }}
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
