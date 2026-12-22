import { ChevronRight } from "lucide-react";
import { useContext, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import type { ChannelProvider } from "@/core/channels/types";
import { cn } from "@/lib/utils";

import { ServiceTile } from "../connections/parts";
import { openChatApp } from "../settings/settings-dialog-store";

import { PictureContext } from "./channel-provider-icon";
import { useAppText } from "./copy";

export const PANEL =
  "bg-card divide-border divide-y overflow-hidden rounded-xl border";

/** A row that leads to a page of its own. */
export function AppRow({
  name,
  summary,
  warn,
  path,
  provider,
}: {
  name: string;
  summary?: string;
  /** The words say that something here does not work. */
  warn?: boolean;
  path: string;
  provider?: Pick<ChannelProvider, "picture_url">;
}) {
  return (
    <button
      type="button"
      data-theme-part="row"
      className="control-target hover:bg-muted flex w-full items-center gap-3 p-3 text-left"
      onClick={() => openChatApp(path)}
    >
      {provider && <ServiceTile name={name} picture={provider.picture_url} />}
      <span className="min-w-0 flex-1">
        <span className="block font-semibold">{name}</span>
        <span
          className={cn(
            "block text-sm",
            warn ? "text-warn" : "text-muted-foreground",
          )}
        >
          {summary}
        </span>
      </span>
      <ChevronRight className="size-4 shrink-0" aria-hidden="true" />
    </button>
  );
}

/** The picture beside the heading of one app's page. */
export function ChannelMark({
  id,
  provider,
}: {
  id: string;
  provider?: ChannelProvider;
}) {
  const pictures = useContext(PictureContext);
  return (
    <ServiceTile
      name={provider?.display_name ?? id}
      picture={provider?.picture_url ?? pictures?.[id]}
    />
  );
}

/** Something a person cannot use now, and what became of their part in it. */
export function Notice({
  title,
  children,
  tone = "warn",
}: {
  title: string;
  children?: ReactNode;
  tone?: "warn" | "ok";
}) {
  return (
    <div
      className={cn(
        "flex gap-2.5 rounded-xl p-3",
        tone === "ok" ? "bg-accent" : "bg-warn-bg",
      )}
    >
      <span
        aria-hidden="true"
        className={cn(
          "mt-1.5 size-2.5 shrink-0 rounded-full",
          tone === "ok" ? "bg-primary" : "bg-warn",
        )}
      />
      <div className="min-w-0 space-y-2">
        <p className="font-semibold">{title}</p>
        {children}
      </div>
    </div>
  );
}

/** Where an administrator can act on what a page says. */
export function CompanyButton() {
  const { company } = useAppText();
  return (
    <Button
      type="button"
      variant="outline"
      className="h-auto max-w-full whitespace-normal"
      onClick={() => openChatApp("company")}
    >
      {company}
    </Button>
  );
}

export function LoadFailed({ again }: { again: () => void }) {
  const { failed, retry } = useAppText();
  return (
    <div role="alert">
      {failed}{" "}
      <Button variant="outline" onClick={again}>
        {retry}
      </Button>
    </div>
  );
}
