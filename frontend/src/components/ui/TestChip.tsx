import { FlaskConical } from "lucide-react";
import { Chip } from "@/components/ui/Badge";

/** A team test lead or call (roadmap H-A): left out of the dashboard, reports and exports. */
export function TestChip({ className }: { className?: string }) {
  return (
    <Chip
      color="white"
      size="xs"
      icon={<FlaskConical aria-hidden />}
      title="Test: left out of the dashboard, reports and exports"
      className={className}
    >
      Test
    </Chip>
  );
}
