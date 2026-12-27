import type { Metadata } from "next";
import { FeatureSlides } from "@/components/marketing/FeatureSlides";

export const metadata: Metadata = {
  title: "StudyBuddy OnDemand — Feature guide",
  description:
    "A short slide tour of StudyBuddy OnDemand for teachers and school leaders: adopt, adjust, assign and review lessons, quizzes and class reports.",
};

export default function FeaturesPage() {
  return (
    <div className="min-h-screen bg-gray-50">
      <div className="border-b bg-white px-6 py-14 text-center">
        <p className="mb-2 text-sm font-semibold tracking-widest text-amber-700 uppercase">
          Early access
        </p>
        <h1 className="text-4xl font-bold text-gray-900 sm:text-5xl">Feature guide</h1>
        <p className="mx-auto mt-4 max-w-xl text-base text-gray-500">
          Lessons, always current. Use the arrows or keyboard to move through the slides.
        </p>
      </div>
      <FeatureSlides />
    </div>
  );
}
