"use client";

import Image from "next/image";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  BookOpen,
  ChartColumn,
  ClipboardCheck,
  History,
  LayoutDashboard,
  Megaphone,
  PhoneCall,
  PhoneIncoming,
  Radio,
  Settings,
  SquareKanban,
  Users,
  X,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { useEffect, type CSSProperties } from "react";
import useSWR from "swr";
import { isInboundPhone } from "@/components/inbound/caller";
import { useLive } from "@/components/providers/LiveProvider";
import { SignOutButton } from "./SignOutButton";
import { keys } from "@/lib/api";
import { cn } from "@/lib/cn";
import type { ReviewStatus } from "@/lib/types";

const NAV: { href: string; label: string; icon: LucideIcon }[] = [
  { href: "/", label: "Dashboard", icon: LayoutDashboard },
  { href: "/analytics", label: "Analytics", icon: ChartColumn },
  { href: "/leads", label: "Leads", icon: Users },
  { href: "/board", label: "Lead board", icon: SquareKanban },
  { href: "/campaigns", label: "Campaigns", icon: Megaphone },
  { href: "/calls", label: "Calls", icon: PhoneCall },
  { href: "/inbound", label: "Inbound", icon: PhoneIncoming },
  { href: "/live", label: "Live", icon: Radio },
  { href: "/review", label: "Call review", icon: ClipboardCheck },
  { href: "/activity", label: "Activity log", icon: History },
  { href: "/knowledge", label: "Knowledge base", icon: BookOpen },
  { href: "/settings", label: "Settings", icon: Settings },
];

function isActive(pathname: string, href: string) {
  if (href === "/") return pathname === "/";
  return pathname === href || pathname.startsWith(`${href}/`);
}

export function Sidebar({ open, onClose }: { open: boolean; onClose: () => void }) {
  const pathname = usePathname();
  const live = useLive();
  const liveCount = live.active.length;
  // The row of the open page (-1 on a page that is not in the menu): the marker slides to it (.nav-glider).
  const activeIndex = NAV.findIndex((n) => isActive(pathname, n.href));
  // Customers on the line with the agent right now (browser rehearsals don't count).
  const inboundCount = live.active.filter((lc) => isInboundPhone(lc.call)).length;
  // Suggestions from the call-review agent waiting for a decision (kept fresh by review.update events).
  const { data: review } = useSWR<ReviewStatus>(keys.reviewStatus, { revalidateOnFocus: false });
  const badges: Record<string, { count: number; label: string }> = {
    "/live": { count: liveCount, label: "live calls" },
    "/inbound": { count: inboundCount, label: "live inbound calls" },
    "/review": { count: review?.pending_suggestions ?? 0, label: "suggestions waiting for a decision" },
  };

  // Esc closes the mobile menu.
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  return (
    <>
      <div
        className={cn(
          "fixed inset-0 z-40 bg-fg/30 transition-opacity duration-200 lg:hidden",
          open ? "opacity-100" : "pointer-events-none opacity-0",
        )}
        onClick={onClose}
        aria-hidden
      />
      <aside
        id="app-sidebar"
        className={cn(
          "fixed inset-y-0 left-0 z-50 flex w-[var(--sidebar-w)] flex-col border-r border-line bg-white transition-[translate,visibility] duration-200 ease-out lg:visible lg:translate-x-0",
          // `invisible` when closed on small screens: off-screen links must not stay in the Tab order.
          open ? "translate-x-0" : "invisible -translate-x-full",
        )}
        aria-label="Main navigation"
      >
        <div className="flex items-start gap-2 border-b border-line px-4 py-4">
          <div className="min-w-0 flex-1">
            {/* Brand logo: white wordmark (transparent PNG-style webp, 1136x480) on its logo-blue tile.
                Shown at 120px wide with its natural aspect ratio - never stretched, recoloured, cropped or rounded. */}
            <div className="inline-block bg-brand px-3 py-2.5">
              <Image
                src="/pouchwale_logo.webp"
                alt="PouchWale"
                width={1136}
                height={480}
                priority
                style={{ width: 120, height: "auto", display: "block" }}
              />
            </div>
            <p className="mt-2 font-heading text-sm font-semibold text-fg">Voice Agent</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-md p-1.5 text-muted hover:bg-subtle lg:hidden [&_svg]:size-4"
            aria-label="Close menu"
          >
            <X aria-hidden />
          </button>
        </div>

        <nav className="flex-1 overflow-y-auto p-3">
          <ul className="relative space-y-0.5" style={{ "--nav-i": activeIndex } as CSSProperties}>
            {/* One marker for the whole menu (app/polish.css; the PouchWale design restyles it as its white pill). */}
            {activeIndex >= 0 ? <li className="nav-glider" aria-hidden /> : null}
            {NAV.map(({ href, label, icon: Icon }) => {
              const active = isActive(pathname, href);
              const badge = badges[href];
              return (
                <li key={href}>
                  <Link
                    href={href}
                    onClick={onClose}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      "relative flex h-9 items-center gap-3 rounded-lg px-3 text-sm transition-colors",
                      active ? "font-medium text-primary" : "text-subtle-fg hover:bg-canvas hover:text-fg",
                    )}
                  >
                    <Icon className="size-4" aria-hidden />
                    <span className="flex-1">{label}</span>
                    {badge && badge.count > 0 ? (
                      <span
                        key={badge.count}
                        className="badge-pop tabular inline-flex min-w-5 items-center justify-center rounded-full bg-brand px-1.5 text-xs font-medium text-white"
                      >
                        {badge.count}
                        <span className="sr-only"> {badge.label}</span>
                      </span>
                    ) : null}
                  </Link>
                </li>
              );
            })}
          </ul>
        </nav>
        <SignOutButton />
      </aside>
    </>
  );
}
