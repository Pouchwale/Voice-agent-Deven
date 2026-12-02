"use client";

import { useEffect, useLayoutEffect, useRef } from "react";
import { prefersReducedMotion } from "@/lib/anim";

// False until the first render in the browser has finished. A page that is complete in the HTML the server
// sent is already on screen then: playing its entrance would make it vanish and come back.
let hydrated = false;

/** Call once in the app shell. */
export function useEntranceBoot() {
  useEffect(() => {
    hydrated = true;
  }, []);
}

/**
 * Page entrance, once per mount, when `ready` turns true: the page's blocks rise in one after another
 * (the `[data-enter]` rules in app/polish.css). The attribute is taken off again when the entrance is over,
 * so anything that appears later (a notice, a new row) is not delayed by it.
 */
export function useEntrance<T extends HTMLElement = HTMLDivElement>(ready = true) {
  const ref = useRef<T>(null);
  const done = useRef(false);
  useLayoutEffect(() => {
    if (!ready || done.current) return;
    done.current = true;
    const el = ref.current;
    if (!el || !hydrated || prefersReducedMotion()) return;
    el.setAttribute("data-enter", "");
    window.setTimeout(() => el.removeAttribute("data-enter"), 1100);
  }, [ready]);
  return ref;
}
