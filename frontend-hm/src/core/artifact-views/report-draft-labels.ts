import type { Translations } from "@/core/i18n";

import type { ArtifactViewDocument } from "./contract";

export function reportKindLine(
  view: ArtifactViewDocument,
  kinds: string,
  t: Translations,
) {
  if (view.outcome === "withheld") return t.report.withheldKind;
  return view.revision
    ? t.report.draftKind(view.revision.number, kinds)
    : t.report.kindLine(kinds);
}

export function earlierDraftCopy(
  number: number,
  newest: number,
  title: string,
  t: Translations,
) {
  return number === newest
    ? {
        title: t.report.earlierCopy(number),
        detail: t.report.copyFurtherDown,
        open: t.report.openEarlierCopy(number, title),
        intro: t.report.earlierCopyIntro,
        bannerDetail: t.report.earlierCopyDetail,
        sheet: t.report.earlierCopySheet,
        newest: t.report.openLaterCopy,
      }
    : {
        title: t.report.earlierDraft(number),
        detail: t.report.draftFurtherDown(newest),
        open: t.report.openEarlierDraft(number, title),
        intro: t.report.earlierDraftIntro(number),
        bannerDetail: t.report.newestDraftSentence(newest),
        sheet: t.report.earlierDraftSheet(number, newest),
        newest: t.report.openNewestDraft(newest),
      };
}
