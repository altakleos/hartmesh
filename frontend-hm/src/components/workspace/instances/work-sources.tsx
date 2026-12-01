import type { VisibleWorkSource, WorkSource } from "@/core/agent-instances/api";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import { areaContentURL } from "@/core/agent-instances/synth-files";
import type { SynthView } from "@/core/agent-instances/synths";
import { agentBrowserURL } from "@/core/file-areas/browser-protocol";
import { useI18n } from "@/core/i18n/hooks";
import { spaceFileURL, type StorageSpace } from "@/core/spaces/api";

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
      source.path.replace(/^before-upgrade\//, ""),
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

/** The places a source may be chosen from: the synth's library and assignments, and Shared. */
export function SourcePlaceOptions({
  homeId,
  spaces,
}: {
  homeId: string | null;
  spaces: readonly Pick<StorageSpace, "id" | "name" | "custody">[];
}) {
  const { t } = useI18n();
  return (
    <>
      <option value="">—</option>
      {homeId && (
        <>
          <option value={`${homeId}:library`}>{t.synths.library.switch}</option>
          <option value={`${homeId}:assignments`}>{t.agentWork.title}</option>
        </>
      )}
      {spaces
        .filter(
          (space) => space.custody.kind === "company" && space.id !== homeId,
        )
        .map((space) => (
          <option key={space.id} value={space.id}>
            {space.name}
          </option>
        ))}
    </>
  );
}

/** The source at a path of a chosen place; a place of the synth is the first folder of the path. */
export function sourceAt(choice: string, path: string): WorkSource {
  const [space_id = "", place] = choice.split(":");
  return {
    kind: "space_file",
    space_id,
    path: place ? `${place}/${path}` : path,
  };
}

export function WorkSources({
  sources,
  instance,
  reader,
}: {
  sources: VisibleWorkSource[];
  instance: SourceSynth;
  reader: RefusalReader;
}) {
  const { t } = useI18n();
  return (
    <ul>
      {sources.map((source, index) => {
        if (source.kind !== "space_file")
          return <li key={index}>{t.agentWork.unavailableSource}</li>;
        const closed = source.before_upgrade && !reader.isOwner;
        const href = closed ? null : sourceURL(instance, source);
        return (
          <li key={index}>
            {href ? <a href={href}>{source.path}</a> : source.path}
            {closed && (
              <span className="text-muted-foreground block text-sm">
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
