import type { ArtifactViewDocument } from "./contract";

export type DraftedReport = {
  filepath: string;
  view: Pick<ArtifactViewDocument, "revision" | "outcome">;
};

export type ReportDraftPosition<T extends DraftedReport> = {
  current: T;
  earlier: T[];
  laterCopy?: T;
};

export function indexReportDrafts<T extends DraftedReport>(
  reports: readonly T[],
) {
  const series = new Map<string, { current: T; drafts: T[] }>();
  for (const report of reports) {
    const { revision, outcome } = report.view;
    if (!revision || outcome === "withheld") continue;

    const existing = series.get(revision.series);
    if (!existing) {
      series.set(revision.series, { current: report, drafts: [report] });
      continue;
    }
    existing.drafts.push(report);
    // Reports arrive in conversation order, so the later copy wins a tie.
    if (revision.number >= existing.current.view.revision!.number) {
      existing.current = report;
    }
  }

  const byPath = new Map<string, ReportDraftPosition<T>>();
  for (const { current, drafts } of series.values()) {
    const earlier = drafts.filter(
      ({ filepath }) => filepath !== current.filepath,
    );
    const latestCopyByNumber = new Map<number, T>();
    for (const draft of drafts) {
      latestCopyByNumber.set(draft.view.revision!.number, draft);
    }
    for (const draft of drafts) {
      const copy = latestCopyByNumber.get(draft.view.revision!.number);
      byPath.set(draft.filepath, {
        current,
        earlier,
        laterCopy: copy?.filepath === draft.filepath ? undefined : copy,
      });
    }
  }
  return byPath;
}
