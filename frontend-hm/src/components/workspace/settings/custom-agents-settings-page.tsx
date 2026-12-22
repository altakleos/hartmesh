"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/core/i18n/hooks";

import { leaveSettingsThen } from "./settings-dialog-store";

/** The only way to the custom-agent pages; they have no sidebar entry. */
export function CustomAgentsSettingsPage() {
  const { t } = useI18n();
  const router = useRouter();
  return (
    <section className="space-y-4">
      <h2 className="text-lg font-medium">
        {t.settings.sections.customAgents}
      </h2>
      <p className="text-muted-foreground text-sm">
        {t.settings.customAgents.body}
      </p>
      <Button asChild>
        {/* Not for a press that opens a new tab: Settings then stays. */}
        <Link
          href="/workspace/agents"
          onNavigate={(event) => {
            event.preventDefault();
            leaveSettingsThen(() => router.push("/workspace/agents"));
          }}
        >
          {t.settings.customAgents.open}
        </Link>
      </Button>
    </section>
  );
}
