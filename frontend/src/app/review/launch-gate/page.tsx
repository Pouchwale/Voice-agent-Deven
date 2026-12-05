import type { Metadata } from "next";
import { Suspense } from "react";
import { LaunchGateView } from "@/components/review/LaunchGateView";
import { Skeleton } from "@/components/ui/Skeleton";

export const metadata: Metadata = { title: "Launch gate" };

export default function ReviewLaunchGatePage() {
  return (
    <Suspense fallback={<Skeleton className="h-[480px] rounded-xl" />}>
      <LaunchGateView />
    </Suspense>
  );
}
