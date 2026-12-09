import { afterEach, describe, expect, it, rs } from "@rstest/core";
import { cleanup, render, screen } from "@testing-library/react";

import { ReportReplyFiles } from "@/components/workspace/artifacts/report-cards";
import { createEnUS } from "@/core/i18n/locales/en-US";

const documentPath = "/mnt/user-data/outputs/summary.view.json";
const exportPath = "/mnt/user-data/outputs/summary.pdf";

rs.mock("@/core/i18n/hooks", () => ({
  useI18n: () => ({ t: createEnUS("HartMesh") }),
}));
rs.mock("@/components/workspace/messages/context", () => ({
  useThread: () => ({ isMock: false, thread: { messages: [] } }),
}));
rs.mock("@/components/workspace/artifacts/context", () => ({
  useArtifacts: () => ({ openPreviewFrom: () => undefined }),
}));
rs.mock("@/components/workspace/artifacts/artifact-file-list", () => ({
  ArtifactFileList: ({ files }: { files: string[] }) => (
    <ul>
      {files.map((file) => (
        <li key={file}>{file}</li>
      ))}
    </ul>
  ),
}));

describe("files returned with a view document", () => {
  afterEach(cleanup);

  it("defers the other cards and never draws the unreadable view document", () => {
    const props = {
      threadId: "thread-1",
      files: [documentPath, exportPath],
      runtime: [],
      documents: [],
      drafts: new Map(),
    };
    const { rerender } = render(
      <ReportReplyFiles {...props} pendingPaths={new Set([documentPath])} />,
    );
    expect(screen.getByRole("status").textContent).toBe("Getting the report…");
    expect(screen.queryByText(exportPath)).toBeNull();

    rerender(<ReportReplyFiles {...props} pendingPaths={new Set()} />);
    expect(screen.getByRole("status").textContent).toContain(
      "This report cannot be shown on screen",
    );
    expect(screen.getByText(exportPath)).toBeTruthy();
    expect(screen.queryByText(documentPath)).toBeNull();
  });
});
