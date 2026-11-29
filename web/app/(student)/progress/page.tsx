"use client";

import { useState } from "react";
import {
  Award,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  XCircle,
} from "lucide-react";

import { useUnitHistory } from "@/lib/hooks/useUnitHistory";
import type { UnitHistoryItem, UnitHistorySummary } from "@/lib/types/api";
import { OfflineBanner } from "@/components/student/OfflineBanner";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { LinkButton } from "@/components/ui/link-button";

function formatReadingTime(seconds: number): string {
  if (seconds <= 0) return "0m";
  if (seconds < 60) return "<1m";
  const totalMinutes = Math.round(seconds / 60);
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  return hours > 0 ? `${hours}h ${minutes}m` : `${minutes}m`;
}

function SummaryCards({ summary }: { summary: UnitHistorySummary }) {
  const tiles = [
    {
      label: "Units completed",
      value: String(summary.units_completed),
      hint: "Quiz passed",
    },
    {
      label: "In progress",
      value: String(summary.units_in_progress),
      hint: "Reached, not yet passed",
    },
    {
      label: "Pass rate",
      value:
        summary.first_attempt_pass_rate_pct === null
          ? "—"
          : `${Math.round(summary.first_attempt_pass_rate_pct)}%`,
      hint: "First attempt only",
    },
    {
      label: "Reading time",
      value: formatReadingTime(summary.total_time_spent_s),
      hint: "Total of the table below",
    },
  ];

  return (
    <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
      {tiles.map(({ label, value, hint }) => (
        <Card key={label} className="border shadow-sm">
          <CardContent className="p-4">
            <p className="text-xs font-medium tracking-wide text-gray-400 uppercase">
              {label}
            </p>
            <p className="mt-1 text-xl font-bold text-gray-900">{value}</p>
            <p className="mt-0.5 text-[11px] text-gray-400">{hint}</p>
          </CardContent>
        </Card>
      ))}
    </div>
  );
}

function UnitRow({ unit }: { unit: UnitHistoryItem }) {
  const title = unit.unit_name ?? unit.unit_id;
  return (
    <tr className="hover:bg-gray-50">
      <td className="px-4 py-3 font-medium text-gray-800">{title}</td>
      <td className="px-4 py-3 text-gray-500 capitalize">{unit.subject}</td>
      <td className="px-4 py-3">
        {unit.lesson_viewed ? (
          <CheckCircle2 className="h-4 w-4 text-green-500" aria-label="Lesson opened">
            <title>Lesson opened</title>
          </CheckCircle2>
        ) : (
          <Clock className="h-4 w-4 text-gray-300" aria-label="Lesson not opened">
            <title>Lesson not opened</title>
          </Clock>
        )}
      </td>
      <td className="px-4 py-3 text-gray-600">{unit.quiz_attempts}</td>
      <td className="px-4 py-3">
        {unit.best_score !== null ? (
          <span
            className={
              unit.passed
                ? "font-medium text-green-600"
                : "inline-flex items-center gap-1.5 font-medium text-orange-700"
            }
          >
            {!unit.passed && (
              <XCircle className="h-3.5 w-3.5 shrink-0" aria-label="Not passed yet">
                <title>Not passed yet</title>
              </XCircle>
            )}
            {unit.best_score.toFixed(0)}%
          </span>
        ) : (
          <span className="text-gray-300">—</span>
        )}
      </td>
      <td className="px-4 py-3 text-xs text-gray-400">
        {formatReadingTime(unit.total_duration_s)}
      </td>
      <td className="px-4 py-3">
        <div className="flex items-center gap-1">
          <LinkButton
            href={`/lesson/${unit.unit_id}`}
            variant="ghost"
            size="sm"
            className="h-7 text-xs"
          >
            Lesson
          </LinkButton>
          <LinkButton
            href={`/quiz/${unit.unit_id}`}
            variant="ghost"
            size="sm"
            className="h-7 text-xs"
          >
            Retry quiz
          </LinkButton>
        </div>
      </td>
    </tr>
  );
}

export default function ProgressPage() {
  const { data, isLoading } = useUnitHistory();
  const [showEarlier, setShowEarlier] = useState(false);

  const currentUnits = data?.per_unit.filter((u) => u.current) ?? [];
  const earlierUnits = data?.per_unit.filter((u) => !u.current) ?? [];
  const hasActivity = (data?.per_unit.length ?? 0) > 0;

  return (
    <div className="flex flex-col">
      <OfflineBanner />
      <div className="max-w-5xl space-y-6 p-6">
        <div className="flex items-center justify-between gap-3">
          <h1 className="text-2xl font-bold text-gray-900">Progress History</h1>
          {data?.strongest_subject && (
            <div className="flex items-center gap-1.5 rounded-lg border border-green-100 bg-green-50 px-3 py-1.5 text-sm text-green-700">
              <Award className="h-4 w-4" aria-hidden="true" />
              Strongest: <span className="font-medium">{data.strongest_subject}</span>
            </div>
          )}
        </div>

        {isLoading ? (
          <div className="space-y-3">
            <Skeleton className="h-24 rounded-lg" />
            <Skeleton className="h-64 rounded-lg" />
          </div>
        ) : !hasActivity ? (
          <div className="space-y-3 py-16 text-center">
            <Clock className="mx-auto h-10 w-10 text-gray-300" />
            <p className="text-gray-400">
              No sessions yet. Start learning to track progress.
            </p>
            <LinkButton href="/subjects">Browse Subjects</LinkButton>
          </div>
        ) : (
          <>
            {data && <SummaryCards summary={data.summary} />}

            <Card className="border shadow-sm">
              <CardHeader className="pb-2">
                <CardTitle className="text-base">Unit progress</CardTitle>
              </CardHeader>
              <CardContent className="p-0">
                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="border-b bg-gray-50">
                        {[
                          "Unit",
                          "Subject",
                          "Lesson",
                          "Attempts",
                          "Best score",
                          "Reading time",
                          "",
                        ].map((h, i) => (
                          <th
                            key={i}
                            className="px-4 py-2.5 text-left text-xs font-medium text-gray-500"
                          >
                            {h}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-gray-50">
                      {currentUnits.map((u) => (
                        <UnitRow key={u.unit_id} unit={u} />
                      ))}
                    </tbody>
                    {earlierUnits.length > 0 && (
                      <tbody className="divide-y divide-gray-50 border-t">
                        <tr>
                          <td colSpan={7} className="bg-gray-50 px-4 py-2.5">
                            <button
                              type="button"
                              onClick={() => setShowEarlier((v) => !v)}
                              aria-expanded={showEarlier}
                              className="inline-flex items-center gap-1.5 text-xs font-medium text-gray-600 hover:text-gray-900"
                            >
                              {showEarlier ? (
                                <ChevronDown className="h-3.5 w-3.5" aria-hidden />
                              ) : (
                                <ChevronRight className="h-3.5 w-3.5" aria-hidden />
                              )}
                              From earlier curricula ({earlierUnits.length}{" "}
                              {earlierUnits.length === 1 ? "unit" : "units"})
                            </button>
                            <p className="mt-0.5 text-xs text-gray-400">
                              Work on curricula you are no longer assigned.
                            </p>
                          </td>
                        </tr>
                        {showEarlier &&
                          earlierUnits.map((u) => <UnitRow key={u.unit_id} unit={u} />)}
                      </tbody>
                    )}
                  </table>
                </div>
              </CardContent>
            </Card>
          </>
        )}
      </div>
    </div>
  );
}
