import type { Metadata } from "next";
import { Suspense } from "react";
import { PaidRunsView } from "@/components/labels/PaidRunsView";
import { Skeleton } from "@/components/ui/Skeleton";

export const metadata: Metadata = { title: "What each paid run unlocks" };

export default function PaidRunsPage() {
  return (
    <Suspense fallback={<Skeleton className="h-[480px] rounded-xl" />}>
      <PaidRunsView />
    </Suspense>
  );
}
