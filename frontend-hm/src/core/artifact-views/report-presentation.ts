"use client";

import type { Message } from "@langchain/langgraph-sdk";
import { useQueries, useQuery } from "@tanstack/react-query";

import { replyFileKind } from "@/core/artifacts/file-kind";
import { loadArtifactContent } from "@/core/artifacts/loader";
import { useAuth } from "@/core/auth/AuthProvider";
import type { Translations } from "@/core/i18n";
import {
  extractPresentFilesFromMessage,
  type MessageGroup,
} from "@/core/messages/utils";

import {
  eligibleViewExports,
  isArtifactViewPath,
  isArtifactViewContentHash,
  parseArtifactView,
  type ArtifactViewDocument,
  type ArtifactViewExport,
} from "./contract";
import { useLiveArtifactExports } from "./exports";

export type ReportDocument = { view: ArtifactViewDocument; sha256?: string };
type Presentation = { files: string[]; runtime: string[] };
export type ReturnedReport = ReportDocument & { filepath: string };
type ReportTurn = Presentation & { target: number };

export function reportTurns(groups: readonly MessageGroup[]) {
  const byGroup = new Map<number, ReportTurn>();
  const turns: ReportTurn[] = [];
  let groupIndexes: number[] = [];
  let messages: Message[] = [];
  let lastAnswer = -1;

  function completeTurn() {
    if (groupIndexes.length) {
      const presentation = presentedTurnFiles(messages);
      if (presentation.files.some(isArtifactViewPath)) {
        const turn = {
          ...presentation,
          target: lastAnswer >= 0 ? lastAnswer : groupIndexes.at(-1)!,
        };
        turns.push(turn);
        for (const index of groupIndexes) byGroup.set(index, turn);
        byGroup.set(turn.target, turn);
      }
    }
    groupIndexes = [];
    messages = [];
    lastAnswer = -1;
  }

  for (const [index, group] of groups.entries()) {
    if (group.type === "human") {
      completeTurn();
      continue;
    }
    messages.push(...group.messages);
    if (group.type === "assistant") lastAnswer = index;
    if (
      group.type === "assistant:present-files" ||
      group.messages.some(
        (message) =>
          extractPresentFilesFromMessage(message, group.messages).length > 0,
      )
    ) {
      groupIndexes.push(index);
    }
  }
  completeTurn();
  return { byGroup, turns };
}

function presentedTurnFiles(messages: readonly Message[]): Presentation {
  const authored = new Set<string>();
  const runtime = new Set<string>();
  const files = new Set<string>();
  for (const message of messages) {
    const destination =
      message.additional_kwargs?.presented_by === "runtime"
        ? runtime
        : authored;
    for (const path of extractPresentFilesFromMessage(message, messages)) {
      files.add(path);
      destination.add(path);
    }
  }
  return {
    files: [...files],
    runtime: [...runtime].filter((path) => !authored.has(path)),
  };
}

/**
 * A picker only reads named view documents in loaded, presented turns.
 * The query is shared by the card, the conversation index, and the open pane.
 */
function reportQuery(
  viewer: string | undefined,
  threadId: string,
  filepath: string,
  isMock?: boolean,
) {
  return {
    queryKey: [
      "returned-report",
      viewer,
      threadId,
      filepath,
      Boolean(isMock),
    ] as const,
    queryFn: async ({
      signal,
    }: {
      signal: AbortSignal;
    }): Promise<ReportDocument | null> => {
      const loaded = await loadArtifactContent({
        filepath,
        threadId,
        signal,
        isMock,
      });
      const view =
        loaded.truncated || !isArtifactViewContentHash(loaded.sha256)
          ? null
          : parseArtifactView(loaded.content);
      return view ? { view, sha256: loaded.sha256 } : null;
    },
    retry: false,
    gcTime: 0,
    staleTime: 0,
    refetchOnWindowFocus: false,
  };
}

export function useReportDocument(
  threadId: string,
  filepath: string,
  isMock?: boolean,
) {
  const { user } = useAuth();
  return useQuery(reportQuery(user?.id, threadId, filepath, isMock));
}

export function useReportDocuments(
  threadId: string,
  files: readonly string[],
  isMock?: boolean,
) {
  const { user } = useAuth();
  const paths = [...new Set(files.filter(isArtifactViewPath))];
  const queries = useQueries({
    queries: paths.map((filepath) =>
      reportQuery(user?.id, threadId, filepath, isMock),
    ),
  });
  const pendingPaths = new Set(
    paths.filter((_, index) => queries[index]?.isPending),
  );
  const documents = paths.flatMap((filepath, index) => {
    const document = queries[index]?.data;
    return document ? [{ filepath, ...document }] : [];
  });
  return { pending: pendingPaths.size > 0, pendingPaths, documents };
}

export function reportExportCandidates(
  filepath: string,
  view: ArtifactViewDocument,
  presented: readonly string[],
) {
  return eligibleViewExports(view, filepath, presented).filter(
    (file) => !isArtifactViewPath(file.path),
  );
}

export function useReportExportFiles({
  report,
  filepath,
  threadId,
  presented,
  isMock,
  runSettled,
}: {
  report: ReportDocument;
  filepath: string;
  threadId: string;
  presented: readonly string[];
  isMock?: boolean;
  runSettled: boolean;
}) {
  const eligible = reportExportCandidates(filepath, report.view, presented);
  const live = useLiveArtifactExports({
    eligible,
    filepath,
    threadId,
    contentHash: report.sha256,
    isMock,
    runSettled,
  });
  return { ...live, eligible };
}

export function reportKinds(
  files: readonly ArtifactViewExport[],
  t: Translations,
) {
  return [
    ...new Set(
      files.map(({ path }) => {
        const extension = path.split(".").at(-1)?.toLowerCase();
        if (extension === "doc" || extension === "docx")
          return t.report.shortWord;
        if (extension === "xls" || extension === "xlsx")
          return t.report.shortExcel;
        return replyFileKind(path, t.reply);
      }),
    ),
  ].join(t.report.kindSeparator);
}
