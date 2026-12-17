import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import type { ComponentProps, ReactNode } from "react";

const readFile = rs.hoisted(() => rs.fn());
rs.mock("@/core/api/fetcher", () => ({ fetch: readFile }));
rs.mock("@/components/workspace/file-browser/workspace-pdf-preview", () => ({
  default: ({ url }: { url: string }) => <p>File preview for {url}</p>,
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "reader", system_role: "user" } }),
}));
rs.mock("@/core/features", () => ({
  useFeatures: () => ({ data: undefined, isPending: false, isError: false }),
  useBranding: () => ({
    administrator: false,
    providerName: null,
    providerLabel: null,
    supportURL: null,
  }),
}));
rs.mock("next/navigation", () => ({ usePathname: () => "/workspace/files" }));
rs.mock("next/link", () => ({
  default: ({
    scroll: _scroll,
    ...props
  }: ComponentProps<"a"> & { scroll?: boolean }) => <a {...props} />,
}));

import { WorkspaceFileDetail } from "@/components/workspace/file-browser/workspace-file-detail";
import {
  FilesTabs,
  FileRowsLoading,
  WorkspaceFilesList,
} from "@/components/workspace/file-browser/workspace-files-list";
import type { BrowserRow } from "@/core/file-areas/browser";
import { FileActionLifetimeProvider } from "@/core/file-areas/file-action-lifetime";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { workspaceFilesTranslations } from "@/core/i18n/locales/workspace-files";
import { zhCN } from "@/core/i18n/locales/zh-CN";

let queryClient: QueryClient;

beforeEach(() => {
  queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  readFile.mockReset();
  window.history.replaceState(null, "", "/workspace/files");
});

afterEach(() => {
  cleanup();
  queryClient.clear();
});

function mount(children: ReactNode) {
  return render(
    <QueryClientProvider client={queryClient}>
      <I18nContext.Provider
        value={{ t: enUS, locale: "en-US", setLocale: () => undefined }}
      >
        <FileActionLifetimeProvider>{children}</FileActionLifetimeProvider>
      </I18nContext.Provider>
    </QueryClientProvider>,
  );
}

function entry(
  name: string,
  size = 1200,
  modified = 1_730_000_000,
): BrowserRow {
  return { name, path: name, kind: "file", size, modified };
}

const defaults: ComponentProps<typeof WorkspaceFilesList> = {
  place: "personal",
  scope: "fixture-reader",
  files: [],
  folder: "",
  filePath: null,
  limit: null,
  loading: false,
  missing: false,
  openFile: () => undefined,
  retry: () => undefined,
};

function list(props: Partial<ComponentProps<typeof WorkspaceFilesList>> = {}) {
  mount(
    <>
      <FilesTabs place={props.place ?? defaults.place} />
      <WorkspaceFilesList {...defaults} {...props} />
    </>,
  );
}

function detail(name: string) {
  mount(
    <WorkspaceFileDetail
      file={entry(name)}
      place="personal"
      previewHref={`/workspace/files?file=${name}`}
      onClose={() => undefined}
      onGlobalFailure={() => undefined}
    />,
  );
  return screen.getByRole("region", { name: "Contents of the file" });
}

describe("Workspace file lists", () => {
  it("starts with newest and sorts personal files by size with size first", () => {
    list({
      files: [
        entry("Large.txt", 2_900_000),
        entry("New.txt", 1700, 1_740_000_000),
      ],
    });
    const order = screen.getByRole("combobox", { name: "Order" });
    expect((order as HTMLSelectElement).value).toBe("newest");
    const rows = () =>
      within(screen.getByRole("list", { name: "My files" })).getAllByRole(
        "link",
      );
    expect(rows()[0]?.textContent).toContain("New.txt");
    fireEvent.change(order, { target: { value: "largest" } });
    expect(rows()[0]?.textContent).toContain("Large.txt");
    expect(
      within(rows()[0]!).getByText(/^2\.9 MB · Text document · /),
    ).toBeTruthy();
  });

  it("does not offer size sorting in Company shared", () => {
    list({ place: "shared" });
    expect(screen.getByRole("option", { name: "Newest" })).toBeTruthy();
    expect(screen.queryByRole("option", { name: "Largest" })).toBeNull();
  });

  const states: Array<
    [Partial<ComponentProps<typeof WorkspaceFilesList>>, string]
  > = [
    [{}, "Nothing is kept here yet."],
    [{ place: "shared" }, "Nothing is shared yet."],
    [{ missing: true }, "This folder is no longer here."],
    [
      { failure: "Your files could not be loaded." },
      "Your files could not be loaded.",
    ],
    [
      { place: "shared", failure: "Company shared could not be loaded." },
      "Company shared could not be loaded.",
    ],
    [
      { notice: "Your file library is being prepared." },
      "Your file library is being prepared.",
    ],
  ];
  it.each(states)(
    "keeps the tabs with the list state %#",
    (props, sentence) => {
      list(props);
      expect(
        within(screen.getByRole("tablist")).getAllByRole("tab"),
      ).toHaveLength(3);
      expect(screen.getByText(sentence)).toBeTruthy();
    },
  );

  it("shows six rows while the list loads", () => {
    list({ loading: true });
    expect(screen.getByRole("tablist")).toBeTruthy();
    const loading = screen.getByRole("status");
    expect(loading.children).toHaveLength(6);
    expect(loading.textContent).toBe("");
  });

  it("explains a search that matches nothing and clears it", () => {
    list({ files: [entry("Budget.txt")] });
    fireEvent.change(screen.getByRole("searchbox"), {
      target: { value: "spring" },
    });
    expect(screen.getByText("No file here matches “spring”.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Clear the search" }));
    expect(screen.getByRole("link", { name: /Budget.txt/ })).toBeTruthy();
  });
});

describe("Workspace file previews", () => {
  it("uses the passive PDF viewer and retains its download", async () => {
    const preview = detail("Budget.pdf");
    await within(preview).findByText("File preview for /api/files/Budget.pdf");
    expect(preview.querySelector("iframe, object, embed")).toBeNull();
    expect(
      screen.getByRole("link", { name: "Download" }).hasAttribute("download"),
    ).toBe(true);
  });

  it.each([
    ["Budget.txt", "Last year's budget"],
    ["Budget.md", "# Last year's budget"],
  ])("reads %s without opening a new tab", async (name, source) => {
    readFile.mockResolvedValue(new Response(source));
    const preview = detail(name);
    await within(preview).findByText("Last year's budget");
    expect(
      screen.getByRole("link", { name: "Download" }).hasAttribute("download"),
    ).toBe(true);
  });

  it.each([
    ["Chart.png", "img"],
    ["Meeting.mp3", "audio"],
    ["Meeting.mp4", "video"],
  ])("shows the %s preview with its download", (name, element) => {
    const preview = detail(name);
    expect(preview.querySelector(element)?.getAttribute("src")).toContain(name);
    if (element === "iframe")
      expect(preview.querySelector(element)?.getAttribute("sandbox")).toBe("");
    expect(
      screen.getByRole("link", { name: "Download" }).hasAttribute("download"),
    ).toBe(true);
    expect(readFile).not.toHaveBeenCalled();
  });

  it.each([
    ["Summary.docx", "This document cannot be shown here."],
    ["Budget.xlsx", "This spreadsheet cannot be shown here."],
    ["Planning.pptx", "This presentation cannot be shown here."],
    ["Archive.bin", "This file cannot be shown here."],
  ])("offers download when %s cannot be shown", (name, message) => {
    expect(within(detail(name)).getByText(message)).toBeTruthy();
    expect(
      screen.getByRole("link", { name: "Download" }).hasAttribute("download"),
    ).toBe(true);
    expect(readFile).not.toHaveBeenCalled();
  });

  it.each(["Summary.html", "Chart.svg"])(
    "renders active %s source only as text",
    async (name) => {
      const source = '<script type="text/plain">Document marker</script>';
      readFile.mockResolvedValue(new Response(source));
      const preview = detail(name);
      await within(preview).findByText(source);
      expect(preview.querySelector("pre")?.textContent).toBe(source);
      expect(
        preview.querySelector("script, iframe, object, embed, svg"),
      ).toBeNull();
      expect(
        screen.getByRole("link", { name: "Download" }).hasAttribute("download"),
      ).toBe(true);
      expect(readFile).toHaveBeenCalledTimes(1);
    },
  );
});

describe("Files recovery", () => {
  it("keeps the toolbar and its words on a failed search", () => {
    const view = mount(
      <WorkspaceFilesList {...defaults} files={[entry("A.txt")]} />,
    );
    const input = screen.getByRole("searchbox");
    fireEvent.change(input, { target: { value: "orchard" } });
    view.rerender(
      <QueryClientProvider client={queryClient}>
        <I18nContext.Provider
          value={{ t: enUS, locale: "en-US", setLocale: () => undefined }}
        >
          <FileActionLifetimeProvider>
            <WorkspaceFilesList {...defaults} failure="List unavailable" />
          </FileActionLifetimeProvider>
        </I18nContext.Provider>
      </QueryClientProvider>,
    );
    expect(screen.getByRole("searchbox")).toBe(input);
    expect(input.getAttribute("value")).toBe("orchard");
    expect(screen.getByRole("alert").textContent).toContain("List unavailable");
  });
  it("returns focus to the search field on clearing a missing result", () => {
    list({ files: [entry("a.txt")] });
    const input = screen.getByRole("searchbox");
    fireEvent.change(input, { target: { value: "orchard" } });
    fireEvent.click(screen.getByRole("button", { name: "Clear the search" }));
    expect(document.activeElement).toBe(input);
  });
  it("shows the server's folder limit and hides loading words visually", () => {
    list({ files: [entry("North.csv")], limit: 500 });
    expect(
      screen.getByText("Only the first 500 files are listed here."),
    ).toBeTruthy();
    cleanup();
    mount(<FileRowsLoading />);
    expect(screen.getByRole("status").children.length).toBe(6);
    expect(screen.getByRole("status").textContent).toBe("");
  });
  it("marks a partial CSV and reads its end only on demand", async () => {
    const text = "column\n" + "v\n".repeat(800000) + "End of sheet";
    readFile.mockImplementation(() => Promise.resolve(new Response(text)));
    const preview = detail("Forecast.csv");
    await within(preview).findByText(/Showing the first/);
    expect(preview.querySelector("pre")?.textContent?.length).toBe(1024 * 1024);
    fireEvent.click(
      within(preview).getByRole("button", { name: "Load full file" }),
    );
    await within(preview).findByText(/End of sheet$/);
    expect(preview.querySelector("pre")?.textContent).toBe(text);
    expect(readFile).toHaveBeenCalledTimes(2);
  });
  it("uses sentence case for relative days and keeps dates as written", () => {
    const copy = workspaceFilesTranslations("en-US");
    expect(copy.changed("Today", "9:08 AM")).toBe("Changed today, 9:08 AM");
    expect(copy.shareDay("Today")).toBe("Shared since today");
    expect(copy.sharedSince("Yesterday")).toContain("since yesterday.");
    expect(copy.sharedSince("May 2")).toContain("since May 2.");
    expect(enUS.returnedFile.downloadFile).toBe(
      "Download it to open it on this device.",
    );
    expect(zhCN.files.deleteSharedCopyStays).toContain("你");
    expect(workspaceFilesTranslations("zh-CN").factsFailed).toBe(
      "无法加载文件详情。",
    );
  });
});
