import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  render,
  renderHook,
  waitFor,
} from "@testing-library/react";
import type { PropsWithChildren } from "react";

const toast = rs.hoisted(() => ({
  success: rs.fn(),
  error: rs.fn(),
  info: rs.fn(),
  dismiss: rs.fn(),
}));
const router = rs.hoisted(() => ({ push: rs.fn() }));

rs.mock("sonner", () => ({ toast }));
rs.mock("next/navigation", () => ({ useRouter: () => router }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "alice", system_role: "user", permissions: gate.permissions },
  }),
}));
const gate = rs.hoisted(() => ({
  enabled: true,
  permissions: undefined as string[] | undefined,
}));
rs.mock("@/core/file-areas/browser-protocol", () => ({
  usePersonalFileRemoval: () => false,
  useBrowserProtocol: () => ({
    supports: () => gate.enabled,
    refresh: rs.fn(),
  }),
}));
const storageState = rs.hoisted(() => ({ state: "off", own: "ready" }));
rs.mock("@/core/features", () => ({
  useBranding: () => ({ providerName: "Acme", supportURL: null }),
  useStorage: () => storageState,
}));
rs.mock("@/core/shared/api", () => ({
  publishToShared: rs.fn(),
  removeSelectedSharedFile: rs.fn(),
  listSharedFiles: rs.fn(),
}));

import { FileActionLifetimeProvider } from "@/core/file-areas/file-action-lifetime";
import { FileAreaRequestError } from "@/core/file-areas/http";
import { readStorageRefusal } from "@/core/file-areas/storage-state";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { publishToShared, removeSelectedSharedFile } from "@/core/shared/api";
import { useShareWithEveryone } from "@/core/shared/hooks";

const mockedPublish = rs.mocked(publishToShared);
const mockedRemove = rs.mocked(removeSelectedSharedFile);

function createWrapper() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return function Wrapper({ children }: PropsWithChildren) {
    return (
      <QueryClientProvider client={queryClient}>
        <FileActionLifetimeProvider>
          <I18nContext.Provider
            value={{ locale: "en-US", setLocale: () => undefined, t: enUS }}
          >
            {children}
          </I18nContext.Provider>
        </FileActionLifetimeProvider>
      </QueryClientProvider>
    );
  };
}

function published(name: string, alreadyShared = false) {
  return {
    alreadyShared,
    file: {
      path: name,
      name,
      size: 1,
      modified: 0,
      virtual_path: `/mnt/user-data/shared/${name}`,
      url: `/api/shared/${name}`,
      published_by: "alex@example.com",
      published_at: "2026-09-19T10:00:00+00:00",
      from_thread_id: null,
      can_remove: true,
      publication_id: `publication-${name}`,
      revision: "observed-" + name,
    },
  };
}

type ToastOptions = { action: { label: string; onClick: () => void } };

describe("useShareWithEveryone", () => {
  beforeEach(() => {
    gate.enabled = true;
    gate.permissions = undefined;
    storageState.state = "off";
    storageState.own = "ready";
    mockedPublish.mockReset();
    mockedRemove.mockReset();
    toast.success.mockReset();
    toast.error.mockReset();
    toast.info.mockReset();
    toast.dismiss.mockReset();
    router.push.mockReset();
  });

  afterEach(cleanup);

  it("a publisher with write-only permission can publish but cannot undo", async () => {
    gate.permissions = ["threads:read", "threads:write"];
    mockedPublish.mockResolvedValueOnce(published("report.txt"));
    const { result } = renderHook(() => useShareWithEveryone(), {
      wrapper: createWrapper(),
    });
    await act(async () => {
      await result.current.share(["/mnt/user-data/files/report.txt"]);
    });
    expect(mockedPublish).toHaveBeenCalledTimes(1);
    expect(toast.success.mock.calls[0]?.[1]).toMatchObject({
      action: undefined,
    });
  });
  it.each([
    "old gateway",
    "missing revision",
    "ineligible row",
    "absent identity",
  ])("suppresses Undo for %s", async (reason) => {
    const reply = published("report.txt");
    if (reason === "old gateway") gate.enabled = false;
    if (reason === "missing revision") reply.file.revision = "";
    if (reason === "ineligible row") reply.file.can_remove = false;
    if (reason === "absent identity") reply.file.publication_id = "";
    mockedPublish.mockResolvedValue(reply);
    const { result } = renderHook(() => useShareWithEveryone(), {
      wrapper: createWrapper(),
    });
    await act(async () => {
      await result.current.share(["/mnt/user-data/files/report.txt"]);
    });
    expect(toast.success.mock.calls[0]?.[1]).toMatchObject({
      action: undefined,
    });
    expect(mockedRemove).not.toHaveBeenCalled();
  });
  it("explains company capacity and busy refusals without exposing server text", async () => {
    const { result } = renderHook(() => useShareWithEveryone("thread-1"), {
      wrapper: createWrapper(),
    });
    mockedPublish.mockRejectedValueOnce(
      new FileAreaRequestError(
        507,
        "raw",
        "fixture",
        readStorageRefusal({ status: 507, code: "files-full" }),
      ),
    );
    await act(async () => {
      await result.current.share(["/mnt/user-data/outputs/file.pdf"]);
    });
    expect(toast.error).toHaveBeenLastCalledWith(
      enUS.shared.full("an administrator"),
    );
    mockedPublish.mockRejectedValueOnce(
      new FileAreaRequestError(
        409,
        "raw",
        "fixture",
        readStorageRefusal({ status: 409, code: "storage-busy" }),
      ),
    );
    await act(async () => {
      await result.current.share(["/mnt/user-data/outputs/file.pdf"]);
    });
    expect(toast.error).toHaveBeenLastCalledWith(enUS.shared.busy);
  });

  it("finishes sharing and keeps Undo during same-account navigation away from its card", async () => {
    let resolve!: (value: ReturnType<typeof published>) => void;
    mockedPublish
      .mockReturnValueOnce(
        new Promise((done) => {
          resolve = done;
        }),
      )
      .mockResolvedValue(published("second.pdf"));
    mockedRemove.mockResolvedValue(undefined);
    const Wrapper = createWrapper();
    let share!: ReturnType<typeof useShareWithEveryone>["share"];
    function Card() {
      share = useShareWithEveryone("alice-thread").share;
      return null;
    }
    const mounted = render(
      <Wrapper>
        <Card />
      </Wrapper>,
    );
    let sharing!: Promise<unknown[]>;
    act(() => {
      sharing = share([
        "/mnt/user-data/outputs/first.pdf",
        "/mnt/user-data/outputs/second.pdf",
      ]);
    });
    await waitFor(() => expect(mockedPublish).toHaveBeenCalledTimes(1));
    mounted.rerender(
      <Wrapper>
        <div>Files page</div>
      </Wrapper>,
    );
    await act(async () => {
      resolve(published("first.pdf"));
      await sharing;
    });
    expect(mockedPublish).toHaveBeenCalledTimes(2);
    expect(toast.success).toHaveBeenCalledTimes(1);
    const options = toast.success.mock.calls[0]![1] as ToastOptions;
    await act(async () => options.action.onClick());
    expect(mockedRemove).toHaveBeenCalledTimes(2);
    expect(toast.dismiss).not.toHaveBeenCalled();
  });

  it.each(["success", "failure"])(
    "stops a retired account's share batch after a pending %s",
    async (outcome) => {
      let resolve!: (value: ReturnType<typeof published>) => void;
      let reject!: (error: Error) => void;
      const response = new Promise<ReturnType<typeof published>>(
        (done, fail) => {
          resolve = done;
          reject = fail;
        },
      );
      mockedPublish
        .mockReturnValueOnce(response)
        .mockResolvedValue(published("second.pdf"));
      const { result, unmount } = renderHook(
        () => useShareWithEveryone("alice-thread"),
        { wrapper: createWrapper() },
      );
      let sharing!: Promise<unknown[]>;
      act(() => {
        sharing = result.current.share([
          "/mnt/user-data/outputs/alice.pdf",
          "/mnt/user-data/outputs/second.pdf",
        ]);
      });
      await waitFor(() => expect(mockedPublish).toHaveBeenCalledTimes(1));
      unmount();
      await act(async () => {
        if (outcome === "success") resolve(published("alice.pdf"));
        else reject(new Error("old account request failed"));
        await sharing;
      });
      expect(mockedPublish).toHaveBeenCalledTimes(1);
      expect(toast.success).not.toHaveBeenCalled();
      expect(toast.info).not.toHaveBeenCalled();
      expect(toast.error).not.toHaveBeenCalled();
    },
  );

  it("dismisses its toast and refuses an old account's Undo action after unmount", async () => {
    mockedPublish.mockResolvedValue(published("alice-private.pdf"));
    toast.success.mockReturnValue("shared-toast");
    const { result, unmount } = renderHook(
      () => useShareWithEveryone("alice-thread"),
      { wrapper: createWrapper() },
    );
    await act(async () => {
      await result.current.share(["/mnt/user-data/outputs/alice-private.pdf"]);
    });
    const options = toast.success.mock.calls[0]![1] as ToastOptions;
    unmount();
    await act(async () => options.action.onClick());
    expect(mockedRemove).not.toHaveBeenCalled();
    expect(toast.dismiss).toHaveBeenCalledWith("shared-toast");
    expect(toast.success).toHaveBeenCalledTimes(1);
  });

  it("shares each path and offers to take back what it put there", async () => {
    mockedPublish.mockImplementation(async ({ path, folder }) => {
      const reply = published(path.split("/").pop()!);
      if (folder) reply.file.path = folder + "/" + reply.file.name;
      return reply;
    });
    mockedRemove.mockResolvedValue(undefined);
    const { result } = renderHook(() => useShareWithEveryone("thread-1"), {
      wrapper: createWrapper(),
    });

    await act(async () => {
      await result.current.share(
        ["/mnt/user-data/outputs/a.pdf", "/mnt/user-data/outputs/a.xlsx"],
        "Reports",
      );
    });

    expect(mockedPublish).toHaveBeenCalledWith({
      path: "/mnt/user-data/outputs/a.pdf",
      thread_id: "thread-1",
      folder: "Reports",
    });
    expect(toast.success).toHaveBeenCalledTimes(1);
    const [message, options] = toast.success.mock.calls[0]!;
    expect(message).toBe(
      "Shared 2 files with everyone at the company, in Reports",
    );
    expect((options as ToastOptions).action.label).toBe("Undo");
    expect(toast.info).not.toHaveBeenCalled();
    await act(async () => {
      (options as ToastOptions).action.onClick();
    });
    expect(mockedRemove).toHaveBeenNthCalledWith(
      1,
      expect.objectContaining({
        path: "Reports/a.pdf",
        publication_id: "publication-a.pdf",
        revision: "observed-a.pdf",
      }),
      expect.stringMatching(/^[a-f0-9]{32}$/),
      expect.any(AbortSignal),
    );
    expect(mockedRemove).toHaveBeenNthCalledWith(
      2,
      expect.objectContaining({
        path: "Reports/a.xlsx",
        publication_id: "publication-a.xlsx",
        revision: "observed-a.xlsx",
      }),
      expect.stringMatching(/^[a-f0-9]{32}$/),
      expect.any(AbortSignal),
    );
  });

  it("says which folder it went into, because the person did not choose it", async () => {
    const actual = published("august.pdf");
    actual.file.path = "Accepted/august.pdf";
    mockedPublish.mockResolvedValue(actual);
    const { result } = renderHook(() => useShareWithEveryone("thread-1"), {
      wrapper: createWrapper(),
    });

    await act(async () => {
      await result.current.share(
        ["/mnt/user-data/outputs/august.pdf"],
        "Reports",
      );
    });

    expect(toast.success).toHaveBeenCalledWith(
      "Shared august.pdf with everyone at the company, in Accepted",
      expect.anything(),
    );
  });

  it("says which name the same bytes already carry when it is not the one clicked", async () => {
    mockedPublish.mockResolvedValue(published("august.pdf", true));
    const { result } = renderHook(() => useShareWithEveryone(), {
      wrapper: createWrapper(),
    });

    await act(async () => {
      await result.current.share(["/mnt/user-data/files/august-final.pdf"]);
    });

    expect(toast.info).toHaveBeenCalledWith(
      "august-final.pdf is already shared with everyone, as august.pdf",
      expect.anything(),
    );
  });

  it("counts a whole batch that was already there", async () => {
    mockedPublish
      .mockResolvedValueOnce(published("a.pdf", true))
      .mockResolvedValueOnce(published("b.xlsx", true));
    const { result } = renderHook(() => useShareWithEveryone("thread-1"), {
      wrapper: createWrapper(),
    });

    await act(async () => {
      await result.current.share([
        "/mnt/user-data/outputs/a.pdf",
        "/mnt/user-data/outputs/b.xlsx",
      ]);
    });

    expect(toast.success).not.toHaveBeenCalled();
    expect(toast.info).toHaveBeenCalledWith(
      "All 2 files are already shared with everyone",
      expect.anything(),
    );
  });

  it("says a file was already shared, on the server's word, and takes nothing back", async () => {
    // The page keeps no memory of its own clicks: a second share from any
    // tab or session is the server answering with what is already there.
    mockedPublish.mockResolvedValue(published("august.pdf", true));
    const { result } = renderHook(() => useShareWithEveryone(), {
      wrapper: createWrapper(),
    });

    let shared: unknown[] = [];
    await act(async () => {
      shared = await result.current.share(["/mnt/user-data/files/august.pdf"]);
    });

    expect(shared).toHaveLength(1);
    expect(toast.success).not.toHaveBeenCalled();
    expect(toast.info).toHaveBeenCalledTimes(1);
    const [message, options] = toast.info.mock.calls[0]!;
    expect(message).toBe("august.pdf is already shared with everyone");
    expect((options as ToastOptions).action.label).toBe("Open Company shared");
    (options as ToastOptions).action.onClick();
    expect(router.push).toHaveBeenCalledWith("/workspace/files?tab=shared");
    expect(mockedRemove).not.toHaveBeenCalled();
  });

  it("undoes only what this click put there when some were already shared", async () => {
    mockedPublish
      .mockResolvedValueOnce(published("a.pdf", true))
      .mockResolvedValueOnce(published("b.xlsx"));
    mockedRemove.mockResolvedValue(undefined);
    const { result } = renderHook(() => useShareWithEveryone("thread-1"), {
      wrapper: createWrapper(),
    });

    await act(async () => {
      await result.current.share([
        "/mnt/user-data/outputs/a.pdf",
        "/mnt/user-data/outputs/b.xlsx",
      ]);
    });

    expect(toast.info).not.toHaveBeenCalled();
    const [message, options] = toast.success.mock.calls[0]!;
    expect(message).toBe("Shared b.xlsx with everyone at the company");
    await act(async () => {
      (options as ToastOptions).action.onClick();
    });
    expect(mockedRemove).toHaveBeenCalledTimes(1);
    expect(mockedRemove).toHaveBeenCalledWith(
      expect.objectContaining({
        path: "b.xlsx",
        publication_id: "publication-b.xlsx",
        revision: "observed-b.xlsx",
      }),
      expect.any(String),
      expect.any(AbortSignal),
    );
  });

  it("reports a failure in the person's words and keeps what landed", async () => {
    mockedPublish
      .mockResolvedValueOnce(published("a.pdf"))
      .mockRejectedValueOnce(new Error("File not found: b.xlsx"));
    const { result } = renderHook(() => useShareWithEveryone("thread-1"), {
      wrapper: createWrapper(),
    });

    let shared: unknown[] = [];
    await act(async () => {
      shared = await result.current.share([
        "/mnt/user-data/outputs/a.pdf",
        "/mnt/user-data/outputs/b.xlsx",
      ]);
    });

    expect(shared).toHaveLength(1);
    expect(toast.error).toHaveBeenCalledWith(
      "Shared 1 of 2. Couldn't share the rest. Try again.",
    );
    expect(toast.success).not.toHaveBeenCalled();
  });
});
