import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

const myFilesSave = rs.hoisted(() =>
  rs.fn<(paths: readonly string[], folder?: string) => Promise<unknown[]>>(),
);
const shareWithEveryone = rs.hoisted(() =>
  rs.fn<(paths: readonly string[], folder?: string) => Promise<unknown[]>>(),
);
const artifacts = rs.hoisted(() => ({
  list: [] as string[],
  recorded: [] as string[],
  messages: [] as object[],
}));
const extensionState = rs.hoisted(() => ({
  entries: [] as LoadedContribution[],
  content: undefined as string | undefined,
  projected: false,
  truncated: false,
  loadFull: rs.fn(),
  error: null as Error | null,
  retry: rs.fn(),
}));

rs.mock("sonner", () => ({ toast: { success: rs.fn(), error: rs.fn() } }));
rs.mock("@/core/extensions/hooks", () => ({
  useFrontendExtensions: () => ({ data: extensionState.entries }),
  useFrontendServices: () => ({
    conversationText: rs.fn(),
    showMessage: rs.fn(),
  }),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "viewer-1", system_role: "user" } }),
}));
// The hooks are stood in for; the filing rules stay real, so what the panel
// passes is what the product would pass.
rs.mock("@/core/files/hooks", () => ({
  useSaveToMyFiles: () => ({
    save: myFilesSave,
    isPending: false,
    available: true,
  }),
}));
rs.mock("@/core/shared/hooks", () => ({
  useConversationShareRemoval: () => ({
    canRemove: () => false,
    isPending: false,
  }),
  useShareWithEveryone: () => ({
    available: true,
    share: shareWithEveryone,
    isPending: false,
    openShared: rs.fn(),
  }),
}));
rs.mock("@/core/artifacts/hooks", () => ({
  useArtifactContent: () => ({
    content: extensionState.content,
    sha256: "a".repeat(64),
    projected: extensionState.projected,
    truncated: extensionState.truncated,
    loadFullContent: extensionState.loadFull,
    isLoading: false,
    data: { content: "", size: 12, is_binary: true },
    isPending: false,
    error: extensionState.error,
    retryPreview: extensionState.retry,
  }),
}));
rs.mock("@/components/workspace/artifacts/context", () => ({
  useArtifacts: () => ({
    artifacts: artifacts.list,
    setOpen: rs.fn(),
    select: rs.fn(),
    drafts: {},
    setDrafts: rs.fn(),
    editingPath: null,
    setEditingPath: rs.fn(),
  }),
}));
rs.mock("@/components/workspace/messages/context", () => ({
  useThread: () => ({
    thread: {
      isLoading: false,
      messages: [
        {
          type: "tool",
          additional_kwargs: { presented_files: artifacts.recorded },
        },
        ...artifacts.messages,
      ],
    },
    isMock: false,
  }),
}));

import { ArtifactFileDetail } from "@/components/workspace/artifacts/artifact-file-detail";
import { PreviewBusyError } from "@/core/artifacts/loader";
import type { LoadedContribution } from "@/core/extensions/registry";
import { FileActionLifetimeProvider } from "@/core/file-areas/file-action-lifetime";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";

import { legacyReportContribution } from "../../../../helpers/legacy-report";

const DIRECTORY = "/mnt/user-data/outputs/reports/2026-08-business-review";
const REPORT = `${DIRECTORY}/2026-08-business-review.report.json`;
const RENDER = `${DIRECTORY}/2026-08-business-review.pdf`;

function renderPanel(filepath: string) {
  return render(
    <QueryClientProvider
      client={
        new QueryClient({
          defaultOptions: { queries: { retry: false, gcTime: 0 } },
        })
      }
    >
      <I18nContext.Provider
        value={{ locale: "en-US", setLocale: () => undefined, t: enUS }}
      >
        <FileActionLifetimeProvider>
          <ArtifactFileDetail filepath={filepath} threadId="thread-1" />
        </FileActionLifetimeProvider>
      </I18nContext.Provider>
    </QueryClientProvider>,
  );
}

describe("ArtifactFileDetail filing", () => {
  beforeEach(() => {
    myFilesSave.mockReset();
    myFilesSave.mockResolvedValue([]);
    shareWithEveryone.mockReset();
    shareWithEveryone.mockResolvedValue([]);
    artifacts.list = [REPORT, RENDER];
    extensionState.entries = [];
    extensionState.content = undefined;
    extensionState.projected = false;
    extensionState.truncated = false;
    extensionState.loadFull.mockReset();
    extensionState.error = null;
    extensionState.retry.mockReset();
    artifacts.recorded = [];
    artifacts.messages = [];
  });

  afterEach(() => {
    cleanup();
    rs.restoreAllMocks();
  });

  it("offers an explicit retry and the original download while the preview worker is busy", () => {
    extensionState.entries = [legacyReportContribution()];
    extensionState.error = new PreviewBusyError();
    renderPanel(REPORT);
    expect(
      screen.getByText("Previews are busy. Try again in a moment."),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(extensionState.retry).toHaveBeenCalledTimes(1);
    const download = within(
      screen.getByTestId("returned-file-actions"),
    ).getByRole("link", { name: "Download" });
    expect(download.getAttribute("href")).toContain("download=true");
  });

  it("explains a write that did not run instead of showing an empty document", () => {
    artifacts.messages = [
      { id: "ai-1", type: "ai", content: "Writing it now.", tool_calls: [] },
    ];
    extensionState.content = "";
    renderPanel(
      "write-file:/mnt/user-data/outputs/report.md?message_id=ai-1&tool_call_id=call-1",
    );
    expect(screen.getByRole("heading", { name: "report.md" })).toBeTruthy();
    expect(screen.getByRole("status").textContent).toContain(
      "This file was not written.",
    );
    expect(
      screen.queryByRole("region", { name: enUS.returnedFile.contents }),
    ).toBeNull();
  });

  it("files a report's download with the reports, as the report card does", () => {
    // Same file, another way in: the panel must not put a second copy of one
    // report at the root while the card files it under Reports.
    extensionState.entries = [legacyReportContribution()];
    artifacts.recorded = [REPORT, RENDER];
    renderPanel(RENDER);

    fireEvent.click(screen.getByRole("button", { name: "Save to My files" }));
    expect(myFilesSave).toHaveBeenCalledWith([RENDER], "Reports");

    fireEvent.click(
      screen.getByRole("button", { name: enUS.returnedFile.more }),
    );
    fireEvent.click(
      screen.getByRole("button", { name: /^Share with everyone/ }),
    );
    expect(shareWithEveryone).toHaveBeenCalledWith([RENDER], "Reports");
  });

  it("leaves an ordinary file of the conversation at the root", () => {
    const notes = "/mnt/user-data/outputs/notes.txt";
    artifacts.list = [notes];
    renderPanel(notes);

    fireEvent.click(
      screen.getByRole("button", { name: enUS.returnedFile.more }),
    );
    fireEvent.click(
      screen.getByRole("button", { name: /^Share with everyone/ }),
    );
    expect(shareWithEveryone).toHaveBeenCalledWith([notes], undefined);
  });

  it.each([
    [".pdf", true],
    [".opaque", true],
    [".pdf", false],
  ] as const)(
    "preserves the binary source without a raw fetch for %s (renderer available: %s)",
    async (suffix, available) => {
      const source = `/mnt/user-data/outputs/sample${suffix}`;
      artifacts.list = [source];
      extensionState.content = '{"summary":"Projected binary summary"}';
      extensionState.projected = true;
      extensionState.entries = [
        {
          namespace: "example.summary",
          viewer_id: "viewer-1",
          module: "summary.v1",
          entry: "installed-entry",
          title: "Summary",
          description: "",
          settings: { enabled: true },
          artifact_presentations: [
            {
              id: "summary",
              suffixes: [suffix],
              source_max_bytes: 4096,
              preview_max_bytes: 1024,
              projection_marker: "example-summary-v1",
            },
          ],
          extension: {
            apiVersion: 1,
            module: "summary.v1",
            artifactApiVersion: 1,
            artifacts: [
              {
                id: "summary",
                title: "Summary",
                kind: "native",
                mount(root, context) {
                  if (!available) throw new Error("Renderer unavailable");
                  root.textContent = (
                    JSON.parse(context.artifact.content) as { summary: string }
                  ).summary;
                  return {
                    dispose() {
                      root.replaceChildren();
                    },
                  };
                },
              },
            ],
          },
        },
      ];
      const { container } = renderPanel(source);
      if (!available) {
        await screen.findByText(enUS.artifactPreview.previewFailed);
        expect(container.querySelector("iframe")).toBeNull();
        expect(
          within(screen.getByTestId("returned-file-actions"))
            .getByRole("link", { name: "Download" })
            .getAttribute("href"),
        ).toContain("download=true");
        return;
      }
      expect(
        screen.getByTestId("plugin-artifact-presentation").firstElementChild
          ?.shadowRoot?.textContent,
      ).toBe("Projected binary summary");
      expect(container.querySelectorAll("iframe")).toHaveLength(0);
      expect(screen.queryAllByRole("radio")).toHaveLength(0);
      expect(screen.queryByText(enUS.returnedFile.unshowableFile)).toBeNull();
    },
  );
  it("opens a unique recorded sibling view from the source and preserves canonical source controls", async () => {
    const source = "/mnt/user-data/outputs/results/source.json";
    const viewPath = "/mnt/user-data/outputs/results/result.view.json";
    artifacts.list = [source, viewPath];
    artifacts.recorded = [source, viewPath];
    extensionState.content = '{"source":"Original source"}';
    rs.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          format: "hartmesh.artifact-view",
          version: 1,
          title: "Preferred result",
          primary_source: { path: "source.json" },
          blocks: [],
          exports: [],
        }),
        { headers: { ETag: `"${"b".repeat(64)}"` } },
      ),
    );
    renderPanel(source);
    await waitFor(() =>
      expect(
        screen.getByRole("heading", { name: "Preferred result" }),
      ).toBeDefined(),
    );
    const actions = within(screen.getByTestId("returned-file-actions"));
    expect(
      actions.getByRole("link", { name: "Download" }).getAttribute("href"),
    ).toContain(`${source}?download=true`);
    fireEvent.click(actions.getByRole("button", { name: "Save to My files" }));
    expect(myFilesSave).toHaveBeenCalledWith([source], undefined);
    fireEvent.click(
      actions.getByRole("button", { name: enUS.returnedFile.more }),
    );
    fireEvent.click(
      screen.getByRole("button", { name: /^Share with everyone/ }),
    );
    expect(shareWithEveryone).toHaveBeenCalledWith([source], undefined);
    fireEvent.click(
      screen.getByRole("button", { name: enUS.artifactPreview.viewSource }),
    );
    expect(extensionState.loadFull).toHaveBeenCalledTimes(1);
    expect(
      screen.queryByRole("heading", { name: "Preferred result" }),
    ).toBeNull();
  });
  it("renders a complete related view independently of a truncated HTML source", async () => {
    const source = "/mnt/user-data/outputs/results/source.html";
    const viewPath = "/mnt/user-data/outputs/results/result.view.json";
    artifacts.list = [source, viewPath];
    artifacts.recorded = [source, viewPath];
    extensionState.content = "<html><body>Raw source prefix";
    extensionState.truncated = true;
    rs.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          format: "hartmesh.artifact-view",
          version: 1,
          title: "Complete related view",
          primary_source: { path: "source.html" },
          blocks: [],
          exports: [],
        }),
        { headers: { ETag: `"${"b".repeat(64)}"` } },
      ),
    );
    renderPanel(source);
    await waitFor(() =>
      expect(
        screen.getByRole("heading", { name: "Complete related view" }),
      ).toBeDefined(),
    );
    expect(screen.queryByText(/Showing the first/)).toBeNull();
    fireEvent.click(
      screen.getByRole("button", { name: enUS.artifactPreview.viewSource }),
    );
    expect(extensionState.loadFull).toHaveBeenCalledTimes(1);
    expect(
      screen.queryByRole("heading", { name: "Complete related view" }),
    ).toBeNull();
  });
});
