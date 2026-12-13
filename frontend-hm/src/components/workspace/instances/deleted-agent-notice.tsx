"use client";

import { useQueryClient } from "@tanstack/react-query";
import { Check } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useEffect, useRef } from "react";

import { useI18n } from "@/core/i18n/hooks";

export function DeletedAgentNotice() {
  const search = useSearchParams();
  const client = useQueryClient();
  const { t } = useI18n();
  const value = search.get("deleted");
  const notice = useRef<HTMLDivElement>(null);
  const name = value && Array.from(value).length <= 128 ? value : null;
  const clearing = search.get("clearing") === "1";
  useEffect(() => {
    if (name) notice.current?.focus({ preventScroll: true });
  }, [name]);
  useEffect(() => {
    if (!name) return;
    void client.invalidateQueries({ queryKey: ["features"] });
    if (!clearing) return;
    let polls = 0;
    const timer = setInterval(() => {
      void client.invalidateQueries({ queryKey: ["features"] });
      if (++polls >= 12) clearInterval(timer);
    }, 15_000);
    return () => clearInterval(timer);
  }, [name, clearing, client]);
  return name ? (
    <div
      ref={notice}
      role="status"
      tabIndex={-1}
      className="bg-ok-bg flex items-start gap-3 rounded-xl p-3 text-sm"
    >
      <Check className="text-ok mt-0.5 size-4 shrink-0" aria-hidden />
      <p className="min-w-0 wrap-anywhere">
        <strong className="font-semibold">{t.synths.list.deleted(name)}</strong>
        {clearing && t.synths.list.filesClearing}
      </p>
    </div>
  ) : null;
}
