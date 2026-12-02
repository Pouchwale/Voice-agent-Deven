import { Trash2 } from "lucide-react";
import { Chip } from "@/components/ui/Badge";

const WHY = "The customer asked us to delete their recording or number. Heer said she would pass it to our team; a person decides.";

/** Red chip: the customer asked us to delete their recording / number (the team's rule, 2026-11-30: a person decides). */
export function DeletionChip({ size = "xs" }: { size?: "xs" | "sm" }) {
  return (
    <Chip size={size} color="danger" icon={<Trash2 aria-hidden />} title={WHY}>
      Deletion request
    </Chip>
  );
}

/** The same flag as a banner on the call's own page. */
export function DeletionBanner() {
  return (
    <div className="mb-5 rounded-xl border border-danger-line bg-danger-tint px-4 py-3 text-sm text-danger" role="alert">
      <span className="font-semibold">Deletion request: </span>
      the customer asked us to delete their recording or number. Heer told them she would pass the request to our team. A
      person decides what to do; the Delete button above removes this call with its recording and transcript.
    </div>
  );
}
