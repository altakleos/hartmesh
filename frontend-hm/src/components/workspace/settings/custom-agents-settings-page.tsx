"use client";

import Link from "next/link";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/core/i18n/hooks";

/** The only way to the custom-agent pages; they have no sidebar entry. */
export function CustomAgentsSettingsPage({ onClose }: { onClose: () => void }) {
  const { t } = useI18n();
  return (
    <section className="space-y-4">
      <h2 className="text-lg font-medium">
        {t.settings.sections.customAgents}
      </h2>
      <p className="text-muted-foreground text-sm">
        {t.settings.customAgents.body}
      </p>
      <Button asChild>
        <Link href="/workspace/agents" onClick={onClose}>
          {t.settings.customAgents.open}
        </Link>
      </Button>
    </section>
  );
}
