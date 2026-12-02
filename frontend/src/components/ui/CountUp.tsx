"use client";

import { useEffect, useRef } from "react";
import { countUp, DUR } from "@/lib/anim";

/** Animated number (anime.js). Animates from the previously shown value to the new one. */
export function CountUp({
  value,
  format = (n) => Math.round(n).toLocaleString("en-IN"),
  className,
}: {
  value: number;
  format?: (n: number) => string;
  className?: string;
}) {
  const ref = useRef<HTMLSpanElement>(null);
  const prev = useRef(0);
  const shown = useRef(false);
  const fmt = useRef(format);
  fmt.current = format;

  useEffect(() => {
    if (!ref.current) return;
    // first show: the number rolls up from zero; later changes are a short step from the old value
    const cancel = countUp(ref.current, prev.current, value, (n) => fmt.current(n), shown.current ? 450 : DUR.figure);
    prev.current = value;
    shown.current = true;
    return cancel;
  }, [value]);

  return (
    <span ref={ref} className={className}>
      {format(0)}
    </span>
  );
}
