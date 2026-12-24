"use client";

import { useEffect } from "react";

import { sweepKeptDrafts } from "@/core/threads/kept-draft";

/**
 * At the start of every page, the sign-in page included: what has run out does
 * not stay on the disk until a message box happens to open.
 */
export function KeptDraftSweep() {
  useEffect(() => {
    void sweepKeptDrafts();
  }, []);
  return null;
}
