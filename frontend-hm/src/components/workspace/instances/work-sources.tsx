import { FileIcon } from "lucide-react";

import type { VisibleWorkSource } from "@/core/agent-instances/api";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import { areaContentURL } from "@/core/agent-instances/synth-files";
import type { SynthView } from "@/core/agent-instances/synths";
import { agentBrowserURL } from "@/core/file-areas/browser-protocol";
import { useI18n } from "@/core/i18n/hooks";
import { spaceFileURL } from "@/core/spaces/api";

type SourceSynth = Pick<SynthView, "id" | "home_id">;
type FileSource = Extract<VisibleWorkSource, { kind: "space_file" }>;

/** Where a source opens: a place of the synth through its own routes, or Shared. */
export function sourceURL(
  synth: SourceSynth,
  source: FileSource,
): string | null {
  if (source.space_id !== synth.home_id)
    return spaceFileURL(source.space_id, source.path);
  if (source.before_upgrade)
    return areaContentURL(
      { kind: "before-upgrade", instance: synth.id },
      source.path,
    );
  const [place, ...rest] = source.path.split("/");
  if (place === "library")
    return agentBrowserURL(synth.id, "content", rest.join("/"));
  const work = rest.shift();
  return place === "assignments" && work
    ? areaContentURL(
        { kind: "assignment", instance: synth.id, work },
        rest.join("/"),
      )
    : null;
}

export function WorkSources({
  standalone = false,
  sources,
  instance,
  reader,
}: {
  standalone?: boolean;
  sources: VisibleWorkSource[];
  instance: SourceSynth;
  reader: RefusalReader;
}) {
  const { t } = useI18n();
  return (
    <ul className="space-y-2">
      {sources.map((source, index) => {
        if (source.kind !== "space_file")
          return <li key={index}>{t.agentWork.unavailableSource}</li>;
        const closed = source.before_upgrade && !reader.isOwner;
        const href = closed ? null : sourceURL(instance, source);
        const name = source.path.split("/").at(-1) ?? "";
        return (
          <li
            data-theme-part={standalone ? "card" : undefined}
            key={index}
            className="border-border bg-card min-w-0 rounded-lg border"
          >
            {href ? (
              <a
                className="control-target flex min-w-0 items-center gap-2 rounded-lg p-2 hover:underline"
                href={href}
              >
                <FileIcon
                  aria-hidden
                  className="text-muted-foreground size-5 shrink-0"
                />
                <span className="min-w-0 wrap-anywhere">{name}</span>
              </a>
            ) : (
              <p className="flex min-w-0 items-center gap-2 p-2">
                <FileIcon
                  aria-hidden
                  className="text-muted-foreground size-5 shrink-0"
                />
                <span className="min-w-0 wrap-anywhere">{name}</span>
              </p>
            )}
            {closed && (
              <span className="text-muted-foreground block px-2 pb-2 text-sm wrap-anywhere">
                {reader.owner === null
                  ? t.synths.work.sourceBeforeUpgradeOwnerless(reader.name)
                  : t.synths.work.sourceBeforeUpgrade(reader.owner)}
              </span>
            )}
          </li>
        );
      })}
    </ul>
  );
}
