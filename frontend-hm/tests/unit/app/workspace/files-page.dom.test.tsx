import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { type ComponentProps, useSyncExternalStore } from "react";

const pluginState = rs.hoisted(() => ({
  data: [] as LoadedContribution[],
  isPending: false,
  isError: false,
}));
rs.mock("@/core/extensions/hooks", () => ({
  useFrontendExtensions: () => pluginState,
}));
const snapshots = rs.hoisted(() => ({
  enabled: false,
  data: undefined as
    | { conversations: SnapshotSummary[]; truncated: boolean }
    | undefined,
}));
rs.mock("@/core/shared-conversations/hooks", () => ({
  useSharing: () => ({ scope: "legacy", can: () => snapshots.enabled }),
  useSnapshotList: () => ({ data: snapshots.data, isError: false }),
}));
const lifetime = rs.hoisted(() => ({
  active: true,
  signal: new AbortController().signal,
  toasts: new Set<string | number>(),
}));
rs.mock("@/core/file-areas/file-action-lifetime", () => ({
  useFileActionLifetime: () => lifetime,
}));

const files = rs.hoisted(() => ({
  data: undefined as
    | {
        files: Array<{
          path: string;
          name: string;
          size: number;
          modified: number;
          virtual_path: string;
          url: string;
          shared?: PersonalFileShare;
        }>;
        count: number;
        truncated: boolean;
      }
    | undefined,
  error: null as Error | null,
  isPending: false,
  refetch: rs.fn(),
  deleteMutate: rs.fn(),
  deletePending: false,
}));

const routerReplace = rs.hoisted(() => rs.fn());
rs.mock("next/link", () => ({
  default: ({
    href,
    onClick,
    scroll: _scroll,
    ...props
  }: ComponentProps<"a"> & { scroll?: boolean }) => (
    <a
      {...props}
      href={href}
      onClick={(event) => {
        onClick?.(event);
        if (event.defaultPrevented) {
          window.dispatchEvent(new PopStateEvent("popstate"));
        } else {
          event.preventDefault();
          routerReplace(href);
        }
      }}
    />
  ),
}));
rs.mock("next/navigation", () => ({
  usePathname: () => "/workspace/files",
  useRouter: () => ({
    push: routerReplace,
    replace: routerReplace,
    prefetch: rs.fn(),
  }),
  useSearchParams: () =>
    new URLSearchParams(
      useSyncExternalStore(
        (onChange) => {
          window.addEventListener("popstate", onChange);
          return () => window.removeEventListener("popstate", onChange);
        },
        () => window.location.search,
      ),
    ),
}));
rs.mock("sonner", () => ({ toast: { success: rs.fn(), error: rs.fn() } }));
// The tab title asks the deployment whose workspace this is; not what this is about.
const storage = rs.hoisted(() => ({
  known: true,
  enabled: false,
  state: "off",
  reason: null as string | null,
  own: "ready",
  userSpaces: false,
  isLoading: false,
  dataUpdatedAt: 0,
}));
const viewer = rs.hoisted(() => ({
  user: {
    id: "default",
    system_role: "user" as "user" | "admin",
    permissions: ["threads:read", "threads:write"],
  },
}));
rs.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => viewer }));
const discovery = rs.hoisted(() => ({
  folders: true,
  legacy: false,
  personalRemove: false,
}));
rs.mock("@/core/features", () => ({
  useFeatures: (select: (response: FeaturesResponse) => unknown) => ({
    refetch: rs.fn(),
    data: discovery.legacy
      ? undefined
      : select({
          agents_api: { enabled: false },
          file_browser: {
            versions: [1],
            storage_mode: "ordinary",
            operations: {
              personal: [
                "select",
                ...(discovery.folders ? ["folder"] : []),
                ...(discovery.personalRemove ? ["remove"] : []),
              ],
              shared: discovery.folders
                ? ["select", "folder", "remove"]
                : ["select", "remove"],
              agent: [],
            },
          },
        }),
    isPending: false,
    isError: false,
  }),
  useAgentInstances: () => ({ known: true, enabled: false }),
  useDocumentTitle: () => undefined,
  useStorage: () => storage,
  useBranding: () => ({
    administrator: viewer.user.system_role === "admin",
    providerName: viewer.user.system_role === "admin" ? "Acme" : null,
    providerLabel: viewer.user.system_role === "admin" ? "Acme" : null,
    supportURL:
      viewer.user.system_role === "admin"
        ? "https://support.example.com/help"
        : null,
  }),
}));
rs.mock("@/components/workspace/workspace-container", () => ({
  WorkspaceContainer: ({ children }: { children: React.ReactNode }) => (
    <div>{children}</div>
  ),
  WorkspaceBody: ({ children }: { children: React.ReactNode }) => (
    <div>{children}</div>
  ),
  WorkspaceHeader: ({ backLink }: { backLink?: React.ReactNode }) => (
    <header>{backLink}</header>
  ),
}));
const shared = rs.hoisted(() => ({
  data: undefined as
    | {
        files: Array<{
          path: string;
          name: string;
          size: number;
          modified: number;
          virtual_path: string;
          url: string;
          published_by: string | null;
          published_by_id?: string | null;
          publication_id?: string | null;
          published_at: string | null;
          from_thread_id: string | null;
          can_remove: boolean;
        }>;
        count: number;
        truncated: boolean;
      }
    | undefined,
  error: null as Error | null,
  isPending: false,
  refetch: rs.fn(),
  removeMutate: rs.fn(),
  removePending: false,
}));

const publishToShared = rs.hoisted(() => rs.fn());
const personalRead = rs.hoisted(() => rs.fn());
const selection = rs.hoisted(() => ({
  success: true,
  shared: undefined as PersonalFileShare | undefined,
}));
const sharedRead = rs.hoisted(() => rs.fn());
const stopSharing = rs.hoisted(() => rs.fn());
const selectShared = rs.hoisted(() => rs.fn());
rs.mock("@/core/shared/api", () => ({
  ...rs.requireActual<typeof SharedFileAPI>("@/core/shared/api"),
  removeSharedFile: stopSharing,
  selectSharedFile: selectShared,
}));
rs.mock("@/core/people/hooks", () => ({
  usePeople: (ids: readonly string[]) =>
    new Map(
      ids.map((id) => [
        id,
        {
          status: "ready",
          person:
            id === "former"
              ? null
              : {
                  id,
                  name: "Casey Turner",
                  email: "casey@example.test",
                  active: true,
                },
        },
      ]),
    ),
}));
// Only the hooks are stood in for. Where a file is addressed and which
// folder it belongs in are the module's own rules and stay real, so this
// page's tests read the folder the product would share into. (The backend
// base URL is empty in a test, so the real address is the one asserted.)
rs.mock("@/core/shared/hooks", () => ({
  useSharedFiles: (path?: string) => {
    sharedRead(path);
    return {
      data: shared.data,
      error: shared.error,
      isPending: shared.isPending,
      refetch: shared.refetch,
    };
  },
  useRemoveSharedFile: () => ({
    mutateAsync: shared.removeMutate,
    isPending: shared.removePending,
    enabled: false,
  }),
  usePublishToShared: () => ({
    mutateAsync: publishToShared,
    isPending: false,
  }),
}));
rs.mock("@/core/files/hooks", () => ({
  useMyFiles: (path?: string) => {
    personalRead(path);
    return {
      data: files.data,
      error: files.error,
      isPending: files.isPending,
      refetch: files.refetch,
    };
  },
  usePersonalFileSelection: (path?: string) => ({
    isSuccess: !!path && selection.success,
    data:
      path && selection.success
        ? { shared: selection.shared, revision: "c".repeat(64) }
        : undefined,
  }),
  MY_FILES_QUERY_KEY: ["files", "mine"],
  useDeleteMyFile: () => ({
    mutateAsync: files.deleteMutate,
    isPending: files.deletePending,
  }),
}));

import FilesPage from "@/app/workspace/files/page";
import type { LoadedContribution } from "@/core/extensions/registry";
import type { FeaturesResponse } from "@/core/features/api";
import { readStorageRefusal } from "@/core/file-areas/storage-state";
import { MyFilesRequestError } from "@/core/files/api";
import type { PersonalFileShare } from "@/core/files/api";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { workspaceFilesEnUS } from "@/core/i18n/locales/workspace-files";
import type * as SharedFileAPI from "@/core/shared/api";
import { SharedRequestError } from "@/core/shared/api";
import type { SnapshotSummary } from "@/core/shared-conversations/protocol";

import { legacyReportContribution } from "../../../helpers/legacy-report";

const clients: QueryClient[] = [];
function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  return render(<FilesPage />, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>
        <I18nContext.Provider
          value={{ locale: "en-US", setLocale: () => undefined, t: enUS }}
        >
          {children}
        </I18nContext.Provider>
      </QueryClientProvider>
    ),
  });
}

const AUGUST = {
  path: "Reports/august.pdf",
  name: "august.pdf",
  size: 48_213,
  modified: Date.now() / 1000 - 3600,
  virtual_path: "/mnt/user-data/files/Reports/august.pdf",
  url: "/api/files/Reports/august.pdf",
};
const NOTES = {
  path: "notes.txt",
  name: "notes.txt",
  size: 12,
  modified: Date.now() / 1000 - 86_400,
  virtual_path: "/mnt/user-data/files/notes.txt",
  url: "/api/files/notes.txt",
};

const PUBLISHED = {
  path: "Reports/august.pdf",
  name: "august.pdf",
  size: 48_213,
  modified: Date.now() / 1000 - 3600,
  virtual_path: "/mnt/user-data/shared/Reports/august.pdf",
  url: "/api/shared/Reports/august.pdf",
  published_by: "owner-1",
  published_by_id: "colleague-1",
  publication_id: "publication-owned-1",
  published_at: new Date(Date.now() - 3600_000).toISOString(),
  from_thread_id: "11111111-1111-1111-1111-111111111111",
  can_remove: true,
};
const PLACED = {
  path: "Exports/jobs.xlsx",
  name: "jobs.xlsx",
  size: 1024,
  modified: Date.now() / 1000 - 86_400,
  virtual_path: "/mnt/user-data/shared/Exports/jobs.xlsx",
  url: "/api/shared/Exports/jobs.xlsx",
  published_by: null,
  published_by_id: null,
  publication_id: null,
  published_at: null,
  from_thread_id: null,
  can_remove: false,
};

function openLocation(name: string) {
  fireEvent.click(screen.getByRole("tab", { name }));
}

function openSharedTab() {
  openLocation("Company shared");
}

function enterFolder(name: string) {
  fireEvent.click(screen.getByRole("link", { name: `${name} Folder` }));
}

function fileRow(name: string) {
  return screen.getByText(name, { exact: true }).closest("a")!;
}

function openFile(name: string) {
  fireEvent.click(fileRow(name));
  return within(screen.getByRole("region", { name }));
}

function details(name: string) {
  const file = openFile(name);
  const more = file.queryByRole("button", { name: "More" });
  if (!more) return file;
  fireEvent.click(more);
  return within(screen.getByRole("dialog", { name }));
}

function search(value: string) {
  fireEvent.change(screen.getByRole("searchbox"), { target: { value } });
}

describe("FilesPage", () => {
  beforeEach(() => {
    Object.assign(storage, {
      known: true,
      enabled: false,
      state: "off",
      reason: null,
      own: "ready",
      userSpaces: false,
      isLoading: false,
      dataUpdatedAt: 0,
    });
    discovery.legacy = false;
    discovery.folders = false;
    personalRead.mockClear();
    sharedRead.mockClear();
    publishToShared.mockReset();
    publishToShared.mockResolvedValue({
      file: PUBLISHED,
      alreadyShared: false,
    });
    stopSharing.mockReset();
    selectShared.mockReset();
    Object.assign(selection, { success: true, shared: undefined });
    viewer.user.permissions = ["threads:read", "threads:write"];
    viewer.user.id = "default";
    viewer.user.system_role = "user";
    pluginState.data = [legacyReportContribution()];
    pluginState.isPending = false;
    pluginState.isError = false;
    routerReplace.mockImplementation((url: string) => {
      window.history.replaceState(null, "", url);
      window.dispatchEvent(new PopStateEvent("popstate"));
    });
    files.data = { files: [AUGUST, NOTES], count: 2, truncated: false };
    files.error = null;
    files.isPending = false;
    discovery.personalRemove = false;
    files.deleteMutate.mockReset();
    files.refetch.mockReset();
    shared.data = { files: [PUBLISHED, PLACED], count: 2, truncated: false };
    shared.error = null;
    shared.isPending = false;
    shared.removeMutate.mockReset();
    shared.refetch.mockReset();
    snapshots.enabled = false;
    snapshots.data = undefined;
    window.history.replaceState(null, "", "/workspace/files");
  });

  afterEach(() => {
    cleanup();
    clients.splice(0).forEach((client) => client.clear());
    rs.restoreAllMocks();
  });

  function reportedShare(current = true): PersonalFileShare {
    return {
      path: PUBLISHED.path,
      publication_id: PUBLISHED.publication_id,
      published_at: PUBLISHED.published_at,
      current,
      can_remove: true,
    };
  }

  it("shows no sharing label for an unshared file or after the server removes its copy", () => {
    files.data = {
      files: [{ ...NOTES, shared: reportedShare() }, AUGUST],
      count: 2,
      truncated: false,
    };
    const rendered = renderPage();
    expect(fileRow("notes.txt").textContent).toContain("Shared with everyone");
    expect(
      screen.queryByRole("link", { name: /Reports.*Shared with everyone/ }),
    ).toBeNull();
    files.data = { files: [NOTES, AUGUST], count: 2, truncated: false };
    rendered.rerender(<FilesPage />);
    expect(
      screen.queryByText("Shared with everyone", { exact: true }),
    ).toBeNull();
  });

  it("does not show a retained sharing label while the file list is pending or after it fails", () => {
    files.data = {
      files: [{ ...NOTES, shared: reportedShare() }],
      count: 1,
      truncated: false,
    };
    files.isPending = true;
    const rendered = renderPage();
    expect(screen.getByRole("status", { name: /Loading/ })).toBeTruthy();
    expect(
      screen.queryByText("Shared with everyone", { exact: true }),
    ).toBeNull();
    files.isPending = false;
    files.error = new MyFilesRequestError(500, "fixture failure");
    rendered.rerender(<FilesPage />);
    expect(screen.getByRole("alert").textContent).toContain(
      "Your files could not be loaded.",
    );
    expect(
      screen.queryByText("Shared with everyone", { exact: true }),
    ).toBeNull();
  });

  it("names the colleague who already shares the same bytes and offers no stop action", async () => {
    publishToShared.mockResolvedValueOnce({
      file: { ...PUBLISHED, published_by_id: "colleague-1" },
      alreadyShared: true,
    });
    renderPage();
    const menu = details("notes.txt");
    fireEvent.click(menu.getByRole("button", { name: /^Share with everyone/ }));
    const notice = await screen.findByText(
      "Casey Turner already shares this same file with everyone. Nothing was added.",
    );
    expect(notice.closest('[role="status"]')).toBeTruthy();
    expect(
      screen.getByRole("link", { name: "Open it in Company shared" }),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /^More$/ }));
    expect(screen.queryByRole("button", { name: /Stop sharing/ })).toBeNull();
  });

  it("keeps the earlier-version block and announces fixed text after a failed stop", async () => {
    viewer.user.permissions = [
      "threads:read",
      "threads:write",
      "threads:delete",
    ];
    const fixture = reportedShare(false);
    selection.shared = fixture;
    files.data = {
      files: [{ ...NOTES, shared: fixture }],
      count: 1,
      truncated: false,
    };
    stopSharing.mockRejectedValueOnce(new Error("fixture diagnostic"));
    renderPage();
    const rowMark = screen.getByText(
      "An earlier version is shared with everyone",
      { exact: true },
    );
    expect(
      rowMark.parentElement?.querySelector('svg[aria-hidden="true"]'),
    ).toBeTruthy();
    const item = openFile("notes.txt");
    const status = () =>
      item
        .getByText(/This file has changed since\./)
        .closest('[role="status"]');
    const notice = status()?.textContent;
    expect(notice).toContain("This file has changed since.");
    fireEvent.click(item.getByRole("button", { name: /^Stop sharing$/ }));
    expect(await item.findByRole("alert")).toHaveProperty(
      "textContent",
      "Sharing could not be stopped. Try again.",
    );
    expect(status()?.textContent).toBe(notice);
    expect(item.queryByText("fixture diagnostic")).toBeNull();
  });

  it.each(["not-assigned", "no-seat", "unverified", "fault"])(
    "keeps Shared usable when personal files are %s",
    (own) => {
      Object.assign(storage, { enabled: true, state: "incomplete", own });
      renderPage();
      const text =
        own === "not-assigned"
          ? enUS.chat.filesPreparing("an administrator")
          : own === "no-seat"
            ? enUS.chat.filesNoSeat(false, "Acme")
            : own === "fault"
              ? enUS.chat.filesFault("an administrator")
              : enUS.chat.myFilesUnchecked;
      expect(screen.getByText(text)).toBeTruthy();
      expect(screen.queryByRole("list", { name: "My files" })).toBeNull();
      openSharedTab();
      expect(screen.getByRole("list", { name: "Company shared" })).toBeTruthy();
    },
  );

  it("replaces both lists for deployment storage failure without hiding the tabs", () => {
    Object.assign(storage, {
      enabled: true,
      state: "unavailable",
      reason: "storage-pool-missing",
    });
    renderPage();
    expect(
      screen.getByText(enUS.agentInstances.unavailable.storageMissing(null)),
    ).toBeTruthy();
    expect(screen.queryByRole("list", { name: "My files" })).toBeNull();
    openSharedTab();
    expect(
      screen.getByText(enUS.agentInstances.unavailable.storageMissing(null)),
    ).toBeTruthy();
    expect(screen.queryByRole("list", { name: "Company shared" })).toBeNull();
    expect(
      within(screen.getByRole("tablist")).getAllByRole("tab"),
    ).toHaveLength(3);
    expect(screen.queryByRole("link", { name: /support/ })).toBeNull();
  });

  it("gives an administrator the provider and safe reference in place of raw list error text", () => {
    viewer.user.system_role = "admin";
    const refusal = readStorageRefusal({
      status: 503,
      code: "storage-unavailable",
      reason: "storage-pool-missing",
      message: "raw pool geometry",
    });
    files.error = new MyFilesRequestError(503, "raw pool geometry", refusal);
    renderPage();
    expect(
      screen.getByText(enUS.agentInstances.unavailable.storageMissing("Acme")),
    ).toBeTruthy();
    expect(
      screen.getByText(
        enUS.agentInstances.unavailable.reference("storage-missing"),
      ),
    ).toBeTruthy();
    expect(screen.queryByText("raw pool geometry")).toBeNull();
  });

  it("retains a deployment-wide list refusal across tabs until fresh discovery", () => {
    files.error = new MyFilesRequestError(
      503,
      "raw",
      readStorageRefusal({
        status: 503,
        code: "storage-unavailable",
        reason: "disk-too-small",
      }),
    );
    renderPage();
    expect(
      screen.getByText(enUS.agentInstances.unavailable.diskTooSmall(null)),
    ).toBeTruthy();
    openSharedTab();
    expect(screen.queryByRole("list", { name: "Company shared" })).toBeNull();
    expect(
      screen.getByText(enUS.agentInstances.unavailable.diskTooSmall(null)),
    ).toBeTruthy();
  });

  it("clears a retained deployment refusal after fresh discovery", () => {
    files.error = new MyFilesRequestError(
      503,
      "raw",
      readStorageRefusal({
        status: 503,
        code: "storage-unavailable",
        reason: "disk-too-small",
      }),
    );
    const view = renderPage();
    openSharedTab();
    expect(screen.queryByRole("list", { name: "Company shared" })).toBeNull();
    storage.dataUpdatedAt = 1;
    view.rerender(<FilesPage />);
    expect(screen.getByRole("list", { name: "Company shared" })).toBeTruthy();
  });

  it("clears a deployment refusal when the account changes without inheriting its cached files", () => {
    files.error = new MyFilesRequestError(
      503,
      "raw",
      readStorageRefusal({
        status: 503,
        code: "storage-unavailable",
        reason: "disk-too-small",
      }),
    );
    const view = renderPage();
    openSharedTab();
    expect(screen.queryByRole("list", { name: "Company shared" })).toBeNull();
    viewer.user.id = "another-account";
    shared.data = { files: [], count: 0, truncated: false };
    view.rerender(<FilesPage />);
    expect(screen.getByText(workspaceFilesEnUS.sharedEmptyHint)).toBeTruthy();
    expect(screen.queryByText(enUS.chat.filesUnavailable)).toBeNull();
  });

  it("retries a retained preparing list after newer readiness and bounds retries when discovery disagrees", () => {
    Object.assign(storage, {
      enabled: true,
      state: "incomplete",
      own: "not-assigned",
    });
    files.error = new MyFilesRequestError(
      503,
      "preparing",
      readStorageRefusal({
        status: 503,
        code: "storage-unavailable",
        reason: "space-not-assigned",
      }),
    );
    const view = renderPage();
    files.refetch.mockClear();
    Object.assign(storage, { state: "ready", own: "ready", dataUpdatedAt: 1 });
    view.rerender(<FilesPage />);
    expect(files.refetch).toHaveBeenCalledTimes(1);
    for (let revision = 2; revision < 8; revision++) {
      storage.dataUpdatedAt = revision;
      files.error = new MyFilesRequestError(
        503,
        "still refused",
        readStorageRefusal({
          status: 503,
          code: "storage-unavailable",
          reason: "disk-too-small",
        }),
      );
      view.rerender(<FilesPage />);
    }
    expect(files.refetch).toHaveBeenCalledTimes(1);
    fireEvent.click(
      screen.getByRole("button", { name: workspaceFilesEnUS.tryAgain }),
    );
    expect(files.refetch).toHaveBeenCalledTimes(2);
    files.error = null;
    storage.dataUpdatedAt = 8;
    view.rerender(<FilesPage />);
    expect(screen.getByRole("list", { name: "My files" })).toBeTruthy();
  });

  it("schedules five-second busy retries and clears the actual timer on tab retirement", () => {
    const scheduled = rs.spyOn(globalThis, "setInterval");
    const cleared = rs.spyOn(globalThis, "clearInterval");
    files.error = new MyFilesRequestError(
      409,
      "raw",
      readStorageRefusal({ status: 409, code: "storage-busy" }),
    );
    renderPage();
    const index = scheduled.mock.calls.findIndex((call) => call[1] === 5_000);
    expect(index).toBeGreaterThanOrEqual(0);
    const callback = scheduled.mock.calls[index]![0] as () => void;
    act(() => callback());
    expect(files.refetch).toHaveBeenCalledTimes(1);
    openSharedTab();
    expect(cleared).toHaveBeenCalledWith(scheduled.mock.results[index]!.value);
  });

  it("keeps Shared unverified and busy errors local to their tab", () => {
    const refusal = readStorageRefusal({
      status: 503,
      code: "storage-unavailable",
      reason: "space-unverified",
    });
    shared.error = new SharedRequestError(503, "raw", refusal);
    renderPage();
    expect(screen.getByRole("list", { name: "My files" })).toBeTruthy();
    openSharedTab();
    expect(screen.getByText(enUS.shared.unchecked)).toBeTruthy();
    expect(screen.queryByRole("list", { name: "Company shared" })).toBeNull();
  });

  it("shows busy and Retry in place of the affected personal list", () => {
    files.error = new MyFilesRequestError(
      409,
      "raw",
      readStorageRefusal({ status: 409, code: "storage-busy" }),
    );
    renderPage();
    expect(screen.getByText(enUS.files.busy)).toBeTruthy();
    fireEvent.click(
      screen.getByRole("button", { name: workspaceFilesEnUS.tryAgain }),
    );
    expect(files.refetch).toHaveBeenCalledTimes(1);
    openSharedTab();
    expect(screen.getByRole("list", { name: "Company shared" })).toBeTruthy();
  });

  it.each(["", "?view=classic", "?view=browser"])(
    "opens the same personal browser for a saved URL %s on an older Gateway",
    (query) => {
      discovery.legacy = true;
      window.history.replaceState(null, "", "/workspace/files" + query);
      renderPage();
      expect(screen.getByRole("list", { name: "My files" })).toBeTruthy();
      expect(
        within(screen.getByRole("tablist")).getAllByRole("tab"),
      ).toHaveLength(3);
      expect(
        screen.queryByRole("link", {
          name: /Use classic file view|Use file browser/i,
        }),
      ).toBeNull();
      expect(personalRead).toHaveBeenCalledWith(undefined);
      enterFolder("Reports");
      expect(fileRow("august.pdf").getAttribute("href")).toBe(
        "/workspace/files?folder=Reports&file=Reports%2Faugust.pdf",
      );
    },
  );

  it.each(["", "?tab=shared&view=classic"])(
    "does not list either location without thread read access at %s",
    (query) => {
      viewer.user.permissions = ["threads:write"];
      window.history.replaceState(null, "", "/workspace/files" + query);
      renderPage();
      expect(screen.getByRole("alert")).toBeTruthy();
      expect(screen.queryByRole("list")).toBeNull();
      expect(personalRead).not.toHaveBeenCalled();
      expect(sharedRead).not.toHaveBeenCalled();
    },
  );

  it("uses the advertised direct folder read on normal entry and the bounded collection for a search", () => {
    discovery.folders = true;
    files.data = { files: [NOTES], count: 1, truncated: false };
    renderPage();
    expect(personalRead).toHaveBeenCalledWith("");
    expect(personalRead).not.toHaveBeenCalledWith(undefined);
    search("notes");
    expect(personalRead).toHaveBeenCalledWith(undefined);
    expect(screen.getByRole("link", { name: /^notes\.txt/ })).toBeTruthy();
    openSharedTab();
    expect(sharedRead).toHaveBeenCalledWith("");
  });

  it("follows the saved location and reacts to history changes without remounting", () => {
    renderPage();
    for (const [query, name] of [
      ["?tab=shared", "Company shared"],
      ["", "My files"],
      ["?tab=shared&view=classic", "Company shared"],
      ["?tab=unknown", "My files"],
    ] as const) {
      act(() => {
        window.history.replaceState(null, "", "/workspace/files" + query);
        window.dispatchEvent(new PopStateEvent("popstate"));
      });
      expect(screen.getByRole("list", { name })).toBeTruthy();
    }
    openSharedTab();
    expect(window.location.search).toBe("?tab=shared");
    openLocation("My files");
    expect(window.location.pathname + window.location.search).toBe(
      "/workspace/files",
    );
  });

  it("shows the original publication and the publisher in the selected file’s actions", () => {
    window.history.replaceState(
      null,
      "",
      "/workspace/files?tab=shared&folder=Reports",
    );
    renderPage();
    expect(fileRow("august.pdf").getAttribute("href")).toBe(
      "/workspace/files?tab=shared&folder=Reports&file=Reports%2Faugust.pdf",
    );
    const item = openFile("august.pdf");
    expect(item.getByRole("heading", { name: "august.pdf" })).toBeTruthy();
    expect(item.getByText(/Shared by Casey Turner/)).toBeTruthy();
    expect(item.queryByText(/owner-1/)).toBeNull();
    expect(
      item.getByRole("link", { name: "Download" }).getAttribute("href"),
    ).toBe("/api/shared/Reports/august.pdf?download=true");
    // A published file still needs an authorized physical selection to be removable.
    expect(item.queryByRole("button", { name: /Remove/ })).toBeNull();
    expect(shared.removeMutate).not.toHaveBeenCalled();
  });

  it("identifies an unrecorded Shared file and withholds removal", () => {
    window.history.replaceState(
      null,
      "",
      "/workspace/files?tab=shared&folder=Exports&view=classic",
    );
    discovery.legacy = true;
    renderPage();
    const item = openFile("jobs.xlsx");
    expect(
      item.getByText(/Nobody is recorded as having shared this file/),
    ).toBeTruthy();
    expect(item.queryByRole("button", { name: /Remove/ })).toBeNull();
  });

  it.each(["pending", "discovery failure", "module failure"])(
    "withholds publishing when filing is %s",
    (failure) => {
      if (failure === "pending") pluginState.isPending = true;
      else if (failure === "discovery failure") pluginState.isError = true;
      else
        pluginState.data = [
          {
            ...legacyReportContribution(),
            extension: undefined,
            error: "Unavailable",
          },
        ];
      renderPage();
      enterFolder("Reports");
      const item = details("august.pdf");
      expect(
        item.queryByRole("button", { name: /^Share with everyone/ }),
      ).toBeNull();
      expect(publishToShared).not.toHaveBeenCalled();
    },
  );

  it.each([true, false])(
    "publishes a selected file to the installed collection when enabled=%s",
    (installed) => {
      if (!installed) pluginState.data = [];
      renderPage();
      enterFolder("Reports");
      const item = details("august.pdf");
      expect(
        item.getByText(/Everyone at the company can open a copy/),
      ).toBeTruthy();
      fireEvent.click(
        item.getByRole("button", { name: /^Share with everyone/ }),
      );
      expect(publishToShared).toHaveBeenCalledWith({
        path: AUGUST.virtual_path,
        folder: installed ? "Reports" : undefined,
      });
    },
  );

  it("shares a file without disclosing the name of the person's private folder", () => {
    const path = "Acme-acquisition/terms.pdf";
    files.data = {
      files: [
        {
          ...AUGUST,
          name: "terms.pdf",
          path,
          url: "/api/files/" + path,
          virtual_path: "/mnt/user-data/files/" + path,
        },
      ],
      count: 1,
      truncated: false,
    };
    renderPage();
    enterFolder("Acme-acquisition");
    fireEvent.click(
      details("terms.pdf").getByRole("button", {
        name: /^Share with everyone/,
      }),
    );
    expect(publishToShared).toHaveBeenCalledWith({
      path: "/mnt/user-data/files/" + path,
      folder: undefined,
    });
  });

  it("keeps sharing live across a round trip to Shared", async () => {
    renderPage();
    for (let attempt = 0; attempt < 2; attempt++) {
      enterFolder("Reports");
      const item = details("august.pdf");
      fireEvent.click(
        item.getByRole("button", { name: /^Share with everyone/ }),
      );
      await waitFor(() =>
        expect(publishToShared).toHaveBeenCalledTimes(attempt + 1),
      );
      await screen.findByText("Shared with everyone at the company.");
      openSharedTab();
      openLocation("My files");
    }
    expect(publishToShared).toHaveBeenCalledTimes(2);
    expect(publishToShared).toHaveBeenNthCalledWith(2, {
      path: AUGUST.virtual_path,
      folder: "Reports",
    });
  });

  it.each([true, false])(
    "offers personal deletion only when the feature advertises it (%s)",
    (offered) => {
      discovery.personalRemove = offered;
      viewer.user.permissions.push("threads:delete");
      renderPage();
      openFile("notes.txt");
      fireEvent.click(screen.getByRole("button", { name: "More" }));
      expect(!!screen.queryByRole("button", { name: "Delete…" })).toBe(offered);
    },
  );

  it.each([true, false])(
    "names the personal file and describes the shared copy only when present (%s)",
    (isShared) => {
      discovery.personalRemove = true;
      viewer.user.permissions.push("threads:delete");
      if (isShared) selection.shared = reportedShare();
      renderPage();
      openFile("notes.txt");
      fireEvent.click(screen.getByRole("button", { name: "More" }));
      fireEvent.click(screen.getByRole("button", { name: "Delete…" }));
      const question = screen.getByRole("dialog", {
        name: "Delete this file?",
      });
      expect(within(question).getByText("notes.txt")).toBeTruthy();
      expect(
        !!within(question).queryByText(
          "The copy shared with everyone stays in Company shared until you remove it there.",
        ),
      ).toBe(isShared);
    },
  );

  it("keeps the deletion question and shows fixed words when a delete fails", async () => {
    discovery.personalRemove = true;
    viewer.user.permissions.push("threads:delete");
    files.deleteMutate.mockRejectedValue(new Error("private diagnostic"));
    renderPage();
    openFile("notes.txt");
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete…" }));
    fireEvent.click(screen.getByRole("button", { name: /^Delete$/ }));
    expect(
      await screen.findByText("The file could not be deleted. Try again."),
    ).toBeTruthy();
    expect(
      screen.getByRole("dialog", { name: "Delete this file?" }),
    ).toBeTruthy();
    expect(screen.queryByText("private diagnostic")).toBeNull();
    expect(files.deleteMutate).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["colleague-1", "unlisted-address@example.test", "Casey Turner"],
    ["default", "unlisted-address@example.test", "you"],
    ["former", null, "a former colleague"],
  ] as const)(
    "resolves the file sharer by identity (%s)",
    async (id, address, name) => {
      shared.data = {
        files: [
          {
            ...PUBLISHED,
            path: "overview.pdf",
            name: "overview.pdf",
            published_by_id: id,
            published_by: address,
            published_at: "2026-12-01T12:00:00Z",
          },
        ],
        count: 1,
        truncated: false,
      };
      renderPage();
      openSharedTab();
      expect(fileRow("overview.pdf").textContent).toContain(
        `Shared by ${name}`,
      );
      const file = openFile("overview.pdf");
      expect(
        file.getByText(new RegExp(`Shared by ${name} on`, "i")),
      ).toBeTruthy();
      expect(
        screen.queryByText(/unlisted-address@example.test|@released\./),
      ).toBeNull();
    },
  );

  it.each(["user", "admin"] as const)(
    "only an administrator can remove a file without a publisher (%s)",
    (role) => {
      viewer.user.system_role = role;
      viewer.user.permissions.push("threads:delete");
      shared.data = {
        files: [{ ...PLACED, path: "jobs.xlsx", can_remove: role === "admin" }],
        count: 1,
        truncated: false,
      };
      renderPage();
      openSharedTab();
      expect(fileRow("jobs.xlsx").textContent).not.toMatch(/shared by|nobody/i);
      const file = openFile("jobs.xlsx");
      expect(
        file.getByText(/Nobody is recorded as having shared this file/),
      ).toBeTruthy();
      const more = file.queryByRole("button", { name: "More" });
      if (role === "admin") {
        expect(more).toBeTruthy();
        fireEvent.click(more!);
        expect(
          screen.getByRole("button", { name: "Remove from Company shared…" }),
        ).toBeTruthy();
      } else {
        expect(more).toBeNull();
      }
    },
  );

  it("names the owner and day in the one removal question and focuses Cancel", async () => {
    viewer.user.permissions.push("threads:delete");
    const own = {
      ...PUBLISHED,
      path: "ledger.pdf",
      name: "ledger.pdf",
      published_by_id: "default",
      published_at: "2026-12-01T12:00:00Z",
    };
    shared.data = { files: [own], count: 1, truncated: false };
    selectShared.mockResolvedValue({ ...own, revision: "a".repeat(64) });
    renderPage();
    openSharedTab();
    const file = openFile(own.name);
    fireEvent.click(file.getByRole("button", { name: "More" }));
    fireEvent.click(
      screen.getByRole("button", { name: /Remove from Company shared/ }),
    );
    const question = await screen.findByRole("dialog", {
      name: "Remove this file from Company shared?",
    });
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    expect(within(question).getByText(own.name)).toBeTruthy();
    expect(question.textContent).toContain("You shared it on Dec 1");
    expect(question.textContent).toContain(
      "Nobody at the company will be able to open it in Company shared, and synths will no longer find it.",
    );
    expect(
      within(question).getByText("Your own copy stays in My files."),
    ).toBeTruthy();
    expect(document.activeElement).toBe(
      within(question).getByRole("button", { name: "Cancel" }),
    );
  });

  it("offers a separate shared-conversations list even with no files", () => {
    snapshots.enabled = true;
    snapshots.data = {
      conversations: [
        {
          publication_id: "example-publication",
          title: "Winter inspection schedule",
          publisher: null,
          published_at: "2026-12-01T12:00:00Z",
        },
      ],
      truncated: false,
    };
    shared.data = { files: [], count: 0, truncated: false };
    renderPage();
    openSharedTab();
    const link = screen.getByRole("link", {
      name: /Shared conversations.*1 conversation/,
    });
    expect(link.getAttribute("href")).toBe("/workspace/files/conversations");
    expect(screen.getByText("No file is shared yet.")).toBeTruthy();
    expect(
      screen.queryByRole("link", { name: /Winter inspection schedule/ }),
    ).toBeNull();
  });

  it("finds shared conversation titles using the list already loaded", () => {
    snapshots.enabled = true;
    snapshots.data = {
      conversations: [
        {
          publication_id: "example-publication",
          title: "Winter inspection schedule",
          publisher: null,
          published_at: "2026-12-01T12:00:00Z",
        },
      ],
      truncated: false,
    };
    renderPage();
    openSharedTab();
    search("winter");
    expect(
      screen.getByRole("heading", { name: "Shared conversations" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("link", { name: /Winter inspection schedule/ }),
    ).toBeTruthy();
    expect(screen.queryByText(/No file here matches/)).toBeNull();
  });

  it("allows readers to download and withholds file mutations", () => {
    viewer.user.permissions = ["threads:read"];
    renderPage();
    enterFolder("Reports");
    expect(fileRow("august.pdf").getAttribute("href")).toBe(
      "/workspace/files?folder=Reports&file=Reports%2Faugust.pdf",
    );
    const item = openFile("august.pdf");
    expect(item.getByRole("heading", { name: "august.pdf" })).toBeTruthy();
    expect(item.getByText(/PDF · 48 KB/)).toBeTruthy();
    expect(
      item.getByRole("link", { name: "Download" }).getAttribute("href"),
    ).toBe("/api/files/Reports/august.pdf?download=true");
    expect(
      item.queryByRole("button", { name: /Share with everyone|Delete/ }),
    ).toBeNull();
    expect(files.deleteMutate).not.toHaveBeenCalled();
    expect(publishToShared).not.toHaveBeenCalled();
  });

  it.each(["personal", "shared"] as const)(
    "shows the empty and failed states for %s",
    (area) => {
      const location = area === "shared" ? shared : files;
      location.data = { files: [], count: 0, truncated: false };
      if (area === "shared")
        window.history.replaceState(null, "", "/workspace/files?tab=shared");
      const view = renderPage();
      const words = workspaceFilesEnUS;
      expect(
        screen.getByText(
          area === "shared" ? words.sharedEmptyHint : words.personalEmptyHint,
        ),
      ).toBeTruthy();
      location.data = undefined;
      location.error = new Error("private diagnostic");
      view.rerender(<FilesPage />);
      expect(screen.getByRole("alert").textContent).toContain(
        area === "shared" ? words.sharedFailed : words.personalFailed,
      );
      expect(screen.queryByText("private diagnostic")).toBeNull();
      fireEvent.click(
        screen.getByRole("button", { name: workspaceFilesEnUS.tryAgain }),
      );
      expect(location.refetch).toHaveBeenCalled();
    },
  );

  it("searches the bounded file paths, reports no results, and restores the folder on clearing", () => {
    files.data = { files: [AUGUST, NOTES], count: 2, truncated: true };
    renderPage();
    expect(
      screen.getByText("Only the first 2 files are listed here."),
    ).toBeTruthy();
    search("REPORTS/");
    expect(screen.getByRole("link", { name: /^august\.pdf/ })).toBeTruthy();
    expect(screen.queryByRole("link", { name: /^notes\.txt/ })).toBeNull();
    search("absent");
    expect(screen.getByText(/No file here matches/)).toBeTruthy();
    expect(screen.queryByText(workspaceFilesEnUS.personalEmptyHint)).toBeNull();
    expect(
      screen.getByText("Only the first 2 files are listed here."),
    ).toBeTruthy();
    fireEvent.click(
      screen.getByRole("button", { name: workspaceFilesEnUS.clearSearch }),
    );
    expect(screen.getByRole("link", { name: "Reports Folder" })).toBeTruthy();
    expect(screen.getByRole("link", { name: /^notes\.txt/ })).toBeTruthy();
  });

  it.each(["personal", "shared"])(
    "links results to their containing folder and restores siblings on clearing in %s",
    (area) => {
      const params = new URLSearchParams({ folder: "Reports" });
      if (area === "shared") params.set("tab", area);
      window.history.replaceState(
        null,
        "",
        "/workspace/files?" + params.toString(),
      );
      const sibling = { name: "sibling.txt", path: "Reports/sibling.txt" };
      files.data = {
        files: [AUGUST, { ...AUGUST, ...sibling }],
        count: 2,
        truncated: false,
      };
      shared.data = {
        files: [PUBLISHED, { ...PLACED, ...sibling }],
        count: 2,
        truncated: false,
      };
      renderPage();
      search("august");
      expect(screen.queryByText("sibling.txt")).toBeNull();
      expect(fileRow("august.pdf").getAttribute("href")).toContain(
        "folder=Reports",
      );
      search("");
      expect(screen.getByRole<HTMLInputElement>("searchbox").value).toBe("");
      expect(screen.getByText("sibling.txt")).toBeTruthy();
    },
  );

  it("sorts duplicate names by newest without losing the original paths", () => {
    files.data = {
      files: [
        { ...AUGUST, path: "A/report.pdf", name: "report.pdf", modified: 1 },
        { ...AUGUST, path: "B/report.pdf", name: "report.pdf", modified: 3 },
      ],
      count: 2,
      truncated: false,
    };
    renderPage();
    search("report.pdf");
    const links = () =>
      screen
        .getAllByRole("link", { name: /^report\.pdf/ })
        .map((el) => el.getAttribute("href"));
    expect(links()).toEqual([
      "/workspace/files?folder=B&file=B%2Freport.pdf",
      "/workspace/files?folder=A&file=A%2Freport.pdf",
    ]);
    fireEvent.change(
      screen.getByRole("combobox", { name: workspaceFilesEnUS.order }),
      { target: { value: "name" } },
    );
    expect(links()).toEqual([
      "/workspace/files?folder=A&file=A%2Freport.pdf",
      "/workspace/files?folder=B&file=B%2Freport.pdf",
    ]);
  });

  it("matches canonically equivalent Unicode without carrying a private filter into Shared", () => {
    files.data = {
      files: [{ ...NOTES, path: "Résumé.txt", name: "Résumé.txt" }],
      count: 1,
      truncated: false,
    };
    renderPage();
    search("RE\u0301SUME\u0301");
    expect(screen.getByRole("link", { name: /^Résumé\.txt/ })).toBeTruthy();
    openSharedTab();
    expect(screen.getByRole<HTMLInputElement>("searchbox").value).toBe("");
    search("Exports");
    expect(screen.getByRole("link", { name: /^jobs\.xlsx/ })).toBeTruthy();
    expect(screen.queryByRole("link", { name: /^august\.pdf/ })).toBeNull();
  });
});
