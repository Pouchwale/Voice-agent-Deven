"use client";

import { RefreshCw, WifiOff } from "lucide-react";
import { useState } from "react";
import useSWR from "swr";
import { keys } from "@/lib/api";
import { API_BASE } from "@/lib/config";
import { formatShortDateTime, formatTime, ymdIST } from "@/lib/format";

/** When this browser last heard from the backend (kept across reloads, so "down since" survives a refresh). */
const LAST_UP_KEY = "heer-last-up";

function readLastUp(): Date | null {
  try {
    const v = localStorage.getItem(LAST_UP_KEY);
    const d = v ? new Date(v) : null;
    return d && !Number.isNaN(d.getTime()) ? d : null;
  } catch {
    return null;
  }
}

/** Shows when GET /api/health fails: "Tara is down since HH:MM" (W3-3.3), the time this browser last heard from the
 *  backend, else when it first failed to. Polls every 10s so it clears itself when the backend returns. */
export function OfflineBanner() {
  const [since, setSince] = useState<Date | null>(null);
  const { error, isValidating, mutate } = useSWR<{ status: string }>(keys.health, {
    refreshInterval: 10_000,
    shouldRetryOnError: false,
    revalidateOnFocus: true,
    dedupingInterval: 2000,
    onSuccess: () => {
      setSince(null);
      try {
        localStorage.setItem(LAST_UP_KEY, new Date().toISOString());
      } catch {
        /* private mode: "since" falls back to the first failed check */
      }
    },
    onError: () => setSince((prev) => prev ?? readLastUp() ?? new Date()),
  });

  if (!error) return null;
  const sinceText = since ? (ymdIST(since) === ymdIST() ? formatTime(since) : formatShortDateTime(since)) : null;

  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 bg-navy px-4 py-2 text-white sm:px-6">
      <WifiOff className="size-4 shrink-0" aria-hidden />
      <p className="min-w-0 flex-1 text-[13px]">
        <span className="font-semibold">{sinceText ? `Tara is down since ${sinceText}.` : "Tara is down."}</span> Phone
        calls can&apos;t be made or answered until her backend (<code className="font-mono text-xs">{API_BASE}</code>)
        answers again. This page may be out of date; retrying every 10 seconds.
      </p>
      <button
        type="button"
        onClick={() => void mutate()}
        className="inline-flex h-7 items-center gap-1.5 rounded-md border border-white/40 px-2 text-[13px] font-medium hover:bg-white/10"
        disabled={isValidating}
      >
        <RefreshCw className={isValidating ? "spin size-3.5" : "size-3.5"} aria-hidden />
        Retry now
      </button>
    </div>
  );
}
