import type { Metadata } from "next";
import { Suspense } from "react";
import { ValidationView } from "@/components/review/ValidationView";
import { Skeleton } from "@/components/ui/Skeleton";

export const metadata: Metadata = { title: "Is the review agent right?" };

export default function ReviewValidationPage() {
  return (
    <Suspense fallback={<Skeleton className="h-[480px] rounded-xl" />}>
      <ValidationView />
    </Suspense>
  );
}
