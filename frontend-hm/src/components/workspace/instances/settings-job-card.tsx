"use client";

import { useRef, useState } from "react";

import { isOwner, type SynthDetail } from "@/core/agent-instances/synths";
import { useI18n } from "@/core/i18n/hooks";

import {
  CardFrame,
  FileRow,
  LibraryFile,
  useKeptFiles,
  type CardUploads,
} from "./job-files";
import { ServiceReturn, ServiceRows, useServiceNeeds } from "./job-services";
import { useRefusalReader } from "./refusal-reader";
import { useSynthStartCopy } from "./use-synth-start-copy";

/** What the job of a synth needs for good, for its owner: it stays also when all is there. */
export function SettingsJobCard({
  synth,
  uploads,
  refresh,
}: {
  synth: SynthDetail;
  uploads: CardUploads;
  refresh: () => void;
}) {
  return isOwner(synth) && synth.job ? (
    <Card synth={synth} job={synth.job} uploads={uploads} refresh={refresh} />
  ) : null;
}

function Card({
  synth,
  job,
  uploads,
  refresh,
}: {
  synth: SynthDetail;
  job: NonNullable<SynthDetail["job"]>;
  uploads: CardUploads;
  refresh: () => void;
}) {
  const copy = useSynthStartCopy().card;
  const { locale } = useI18n();
  const reader = useRefusalReader(synth);
  const services = useServiceNeeds(
    synth,
    job.needs.flatMap((need) => ("service" in need ? [need] : [])),
  );
  // What was given is counted over all files, also those for a message.
  const files = job.needs.flatMap((need) => ("file" in need ? [need] : []));
  const there = useKeptFiles(synth.id, files, job.given);
  const rows = useRef<(HTMLLIElement | null)[]>([]);
  const [failed, setFailed] = useState(false);
  const save = (change: Promise<unknown>) => {
    setFailed(false);
    void change.then(refresh, () => setFailed(true));
  };

  const kept = files.flatMap((need, number) => {
    if (need.for !== "library") return [];
    const name = job.given[number];
    const known = name ? there(number) : false;
    return [{ need, number, name, known }];
  });
  const looking =
    services.state === "looking" ||
    kept.some(({ known }) => known === undefined);
  // Once it is there it stays, also while something is looked for anew.
  const shown = useRef(false);
  if (looking && !shown.current) return null;
  if (!kept.length && services.state === "none") return null;
  shown.current = true;
  const done =
    !looking &&
    services.state !== "missing" &&
    kept.every(({ known }) => known);

  return (
    <CardFrame place={`settings:${synth.id}`} done={done} heading="h2">
      <ul className="@container divide-y">
        {kept.map(({ need, number, name, known }) => {
          const title = need.file[locale === "zh-CN" ? "zh" : "en"];
          const missing = !name || known === false;
          return (
            <FileRow
              key={number}
              ref={(element) => {
                rows.current[number] = element;
              }}
              title={title}
              status={missing ? copy.keeps : copy.kept(name)}
            >
              <LibraryFile
                synth={synth}
                reader={reader}
                uploads={uploads}
                number={number}
                title={title}
                name={name}
                missing={missing}
                save={save}
                settle={() => rows.current[number]?.focus()}
              />
            </FileRow>
          );
        })}
        <ServiceRows services={services} uploads={uploads} reader={reader} />
      </ul>
      <ServiceReturn services={services} />
      {(failed || uploads.failed) && (
        <p role="alert" className="text-destructive mb-2">
          {copy.failed}
        </p>
      )}
    </CardFrame>
  );
}
