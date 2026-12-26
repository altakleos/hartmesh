"use client";

import { useEffect } from "react";

import { sweepKeptDrafts } from "@/core/threads/kept-draft";

const EVERY_MS = 60_000;

/**
 * In every page, the sign-in page included: what has run out does not stay on
 * the disk until a message box happens to open. Also while a page stays open,
 * and when one comes back after the computer slept.
 */
export function KeptDraftSweep() {
  useEffect(() => {
    const sweep = () => void sweepKeptDrafts();
    sweep();
    const every = window.setInterval(sweep, EVERY_MS);
    document.addEventListener("visibilitychange", sweep);
    window.addEventListener("pageshow", sweep);
    return () => {
      window.clearInterval(every);
      document.removeEventListener("visibilitychange", sweep);
      window.removeEventListener("pageshow", sweep);
    };
  }, []);
  return null;
}
