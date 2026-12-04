import type { Metadata } from "next";
import { Suspense } from "react";
import { ScorecardView } from "@/components/review/ScorecardView";
import { Skeleton } from "@/components/ui/Skeleton";

export const metadata: Metadata = { title: "Call quality scorecard" };

export default function ReviewScorecardPage() {
  return (
    <Suspense fallback={<Skeleton className="h-[480px] rounded-xl" />}>
      <ScorecardView />
    </Suspense>
  );
}
