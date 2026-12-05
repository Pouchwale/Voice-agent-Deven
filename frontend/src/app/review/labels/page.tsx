import type { Metadata } from "next";
import { Suspense } from "react";
import { LabelsView } from "@/components/labels/LabelsView";
import { Skeleton } from "@/components/ui/Skeleton";

export const metadata: Metadata = { title: "Team labels" };

export default function ReviewLabelsPage() {
  return (
    <Suspense fallback={<Skeleton className="h-[480px] rounded-xl" />}>
      <LabelsView />
    </Suspense>
  );
}
