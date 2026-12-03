"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef } from "react";

import {
  openSettingsDialog,
  type SettingsSectionId,
  useSettingsDialog,
} from "./settings";
import { getSettingsDialogSnapshot } from "./settings/settings-dialog-store";

const SETTINGS_SECTIONS = new Set<SettingsSectionId>([
  "account",
  "appearance",
  "channels",
  "integrations",
  "memory",
  "connections",
  "subagents",
  "skills",
  "notification",
  "customAgents",
  "about",
]);

function asSettingsSection(value: string | null): SettingsSectionId | null {
  if (!value) return null;
  if (value === "tools") return "connections";
  return SETTINGS_SECTIONS.has(value as SettingsSectionId)
    ? (value as SettingsSectionId)
    : null;
}

/**
 * Bridges the `?settings=<section>` query param to the shared settings dialog
 * store. It does not mount its own dialog — a single {@link SettingsDialogHost}
 * renders the one dialog — so a deep link can never race a second dialog opened
 * from the nav menu or command palette.
 */
export function WorkspaceSettingsDeepLink() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const { open } = useSettingsDialog();
  const openedFromDeepLinkRef = useRef(false);

  useEffect(() => {
    const nextSection = asSettingsSection(searchParams.get("settings"));
    if (nextSection) {
      openedFromDeepLinkRef.current = true;
      openSettingsDialog(nextSection);
    }
  }, [searchParams]);

  useEffect(() => {
    // The live store, not `open`: in the first commit `open` is still false, and
    // stripping then would take a Telegram target from a section not yet mounted.
    if (getSettingsDialogSnapshot().open || !openedFromDeepLinkRef.current) {
      return;
    }
    openedFromDeepLinkRef.current = false;
    if (searchParams.has("settings")) {
      const next = new URLSearchParams(searchParams);
      next.delete("settings");
      next.delete("telegram");
      const suffix = next.toString();
      router.replace(suffix ? `${pathname}?${suffix}` : pathname, {
        scroll: false,
      });
    }
  }, [open, pathname, router, searchParams]);

  return null;
}
