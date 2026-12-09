import type { useArtifactFileReceipts } from "../artifacts/file-receipts";

import type { ArtifactViewExport } from "./contract";
import {
  reportExportCandidates,
  type ReturnedReport,
} from "./report-presentation";

type Receipts = ReturnType<typeof useArtifactFileReceipts>;

export function sharedEarlierDraft(
  earlier: readonly ReturnedReport[],
  current: readonly ArtifactViewExport[],
  presented: readonly string[],
  receipts: Receipts,
) {
  if (current.some(({ path }) => receipts[path]?.published)) return;
  for (const { filepath, view } of [...earlier].reverse()) {
    const files = reportExportCandidates(filepath, view, presented).filter(
      ({ path }) => receipts[path]?.published,
    );
    if (view.revision && files.length)
      return { number: view.revision.number, files };
  }
}
