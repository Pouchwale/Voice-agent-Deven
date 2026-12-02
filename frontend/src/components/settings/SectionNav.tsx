"use client";

import type { LucideIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { cn } from "@/lib/cn";

export interface NavItem {
  id: string;
  label: string;
  icon: LucideIcon;
  /** A heading shown above the first item of each group (wide screens only). */
  group?: string;
}

/** Anchor list: horizontal scroller on small screens, sticky vertical list on wide screens. */
export function SectionNav({ items, label = "Settings sections" }: { items: NavItem[]; label?: string }) {
  const [active, setActive] = useState(items[0]?.id);

  useEffect(() => {
    const els = items.map((i) => document.getElementById(i.id)).filter((el): el is HTMLElement => !!el);
    if (!els.length) return;
    const io = new IntersectionObserver(
      (entries) => {
        const visible = entries.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
        if (visible[0]) setActive(visible[0].target.id);
      },
      { rootMargin: "-20% 0px -65% 0px" },
    );
    els.forEach((el) => io.observe(el));
    return () => io.disconnect();
  }, [items]);

  return (
    <nav aria-label={label} className="lg:sticky lg:top-24">
      <ul className="scroll-thin -mx-1 flex gap-1.5 overflow-x-auto px-1 pb-2 lg:mx-0 lg:flex-col lg:overflow-visible lg:px-0 lg:pb-0">
        {items.map(({ id, label, icon: Icon, group }, i) => {
          const on = active === id;
          const heading = group && group !== items[i - 1]?.group ? group : null;
          return (
            <li key={id} className="shrink-0">
              {heading ? (
                <p className={cn("hidden px-3 pb-1 text-[11px] font-semibold tracking-wide text-muted uppercase lg:block", i > 0 && "pt-3")}>
                  {heading}
                </p>
              ) : null}
              <a
                href={`#${id}`}
                onClick={() => setActive(id)}
                aria-current={on ? "location" : undefined}
                className={cn(
                  "flex items-center gap-2 rounded-full border px-3 py-1.5 text-[12px] font-semibold whitespace-nowrap transition-colors",
                  on ? "border-line bg-canvas shadow-sm" : "border-transparent hover:border-line hover:bg-canvas",
                )}
              >
                <Icon className="size-4" aria-hidden />
                {label}
              </a>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
