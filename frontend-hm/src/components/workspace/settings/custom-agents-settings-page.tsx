"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import type { MouseEvent } from "react";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/core/i18n/hooks";

import { leaveSettingsThen } from "./settings-dialog-store";

/** The only way to the custom-agent pages; they have no sidebar entry. */
export function CustomAgentsSettingsPage() {
  const { t } = useI18n();
  const router = useRouter();
  const open = (event: MouseEvent) => {
    // A press for a new tab is the browser's, and Settings stays.
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)
      return;
    event.preventDefault();
    leaveSettingsThen(() => router.push("/workspace/agents"));
  };
  return (
    <section className="space-y-4">
      <h2 className="text-lg font-medium">
        {t.settings.sections.customAgents}
      </h2>
      <p className="text-muted-foreground text-sm">
        {t.settings.customAgents.body}
      </p>
      <Button asChild>
        <Link href="/workspace/agents" onClick={open}>
          {t.settings.customAgents.open}
        </Link>
      </Button>
    </section>
  );
}
