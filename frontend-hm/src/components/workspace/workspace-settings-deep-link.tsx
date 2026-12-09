"use client";

import { usePathname, useSearchParams } from "next/navigation";
import { useEffect } from "react";

import {
  onSettingsPopState,
  syncSettingsLocation,
} from "./settings/settings-dialog-store";

export function WorkspaceSettingsDeepLink() {
  const search = useSearchParams();
  const pathname = usePathname();
  useEffect(() => {
    syncSettingsLocation();
  }, [pathname, search]);
  useEffect(() => {
    window.addEventListener("popstate", onSettingsPopState);
    return () => window.removeEventListener("popstate", onSettingsPopState);
  }, []);
  return null;
}
