import { afterEach, describe, expect, it, rs } from "@rstest/core";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

const featureState = rs.hoisted(() => ({
  repositoryAvailable: true,
  workerRunning: false,
}));
const batchState = rs.hoisted(() => ({
  batches: [] as Array<Record<string, unknown>>,
  control: rs.fn(),
  retry: rs.fn(),
  itemPages: [] as Array<Array<Record<string, unknown>>>,
  fetchNextPage: rs.fn(),
  hasNextPage: false,
}));

rs.mock("@/core/features", () => ({
  useSubagentBatchesCapability: () => ({
    ...featureState,
    maxRunning: 3,
    isLoading: false,
  }),
}));

rs.mock("@/core/i18n/hooks", () => ({
  useI18n: () => ({
    t: {
      interruptedReply: {
        label: "Interrupted",
        reviewRetry: "Review retry",
        jobEnded: "The job ended before this check finished.",
        retryTitle: (key: string) => `Retry “${key}”?`,
        retryWarning: "Earlier actions may run again.",
        batch: "Includes interrupted items",
        reason: "The actions in that reply did not run.",
      },
      common: { cancel: "Cancel", loading: "Loading", loadMore: "Load more" },
      subagentBatches: {
        jobState: { waiting: "Waiting", working: "Working", ended: "Ended" },
        jobReasons: {
          unavailable: "Unavailable",
          stopped_by_requester: "Stopped by you.",
          stopped_by_manager: "Stopped by a manager.",
        },
        conversationBusy: "This conversation is busy until the large job ends.",
        deadlineSummary: (count: number) =>
          `Time limit reached for ${count} checks.`,
        itemDeadline: "This check did not finish before the time limit.",
        unavailableNotice: (finished: number, total: number) =>
          `${finished} of ${total} checks finished`,
        finishedChecks: (finished: number, total: number) =>
          `${finished} of ${total} finished`,
        askAgain: "Ask again",
        switchedOff: "Off",
        openPanel: "Open Batches",
        dismiss: "Dismiss",
        label: "Batches",
        title: "Subagent batches",
        description: "Durable batch work",
        workerUnavailable:
          "The batch worker is not running. Historical batches are read-only.",
        empty: "No batches",
        emptyHint: "Submit a batch",
        loadFailed: "Load failed",
        pause: "Pause",
        resume: "Resume",
        providerPause: "The model is unavailable.",
        cancel: "Cancel",
        retryItem: "Retry",
        retryNeedsWorker: "You can retry when the batch worker is running.",
        exportResults: "Export JSONL",
        viewItems: "View items",
        hideItems: "Hide items",
        itemsFailed: "Items failed",
        progress: (completed: number, total: number) =>
          `${completed} of ${total}`,
        limits: (live: number, running: number) =>
          `Live ${live} running ${running}`,
        status: {
          queued: "Queued",
          running: "Running",
          paused: "Paused",
          completed: "Completed",
          failed: "Failed",
          cancelled: "Cancelled",
        },
      },
    },
  }),
}));

rs.mock("@/core/subagent-batches", () => ({
  completedSubagentBatchItems: () => 1,
  isActiveSubagentBatch: (batch: { status: string }) =>
    ["queued", "running", "paused"].includes(batch.status),
  subagentBatchProgress: () => 50,
  subagentBatchResultsUrl: () => "/results.jsonl",
  useControlSubagentBatch: () => ({
    isPending: false,
    variables: undefined,
    mutate: batchState.control,
  }),
  useRetrySubagentBatchItem: () => ({
    isPending: false,
    variables: undefined,
    mutate: batchState.retry,
  }),
  useSubagentBatchItems: () => ({
    data: { pages: batchState.itemPages },
    isLoading: false,
    isError: false,
    hasNextPage: batchState.hasNextPage,
    isFetchingNextPage: false,
    fetchNextPage: batchState.fetchNextPage,
  }),
  useSubagentBatches: () => ({
    data: batchState.batches,
    isLoading: false,
    isError: false,
  }),
}));

import { ThreadSubagentBatches } from "@/components/workspace/thread-subagent-batches";
import { enUS } from "@/core/i18n/locales/en-US";

const HISTORICAL_BATCH = {
  id: "batch-1",
  title: "Historical records",
  subagent_type: "general-purpose",
  status: "running",
  total_items: 2,
  max_live_items: 2,
  max_running_items: 1,
  max_attempts: 3,
  counts: {
    pending: 0,
    queued: 0,
    leased: 0,
    running: 1,
    succeeded: 1,
    failed: 0,
    cancelled: 0,
  },
  created_at: "2026-08-24T00:00:00Z",
  updated_at: "2026-08-24T00:01:00Z",
  completed_at: null,
};

afterEach(() => {
  cleanup();
  featureState.repositoryAvailable = true;
  featureState.workerRunning = false;
  batchState.batches = [];
  batchState.control.mockReset();
  batchState.retry.mockReset();
  batchState.itemPages = [];
  batchState.fetchNextPage.mockReset();
  batchState.hasNextPage = false;
});

describe("ThreadSubagentBatches capability gating", () => {
  it("keeps a read-only batch readable when the ordinary worker is running", async () => {
    featureState.workerRunning = true;
    batchState.batches = [{ ...HISTORICAL_BATCH, read_only: true }];
    batchState.itemPages = [
      [
        {
          id: "one",
          item_key: "part",
          status: "failed",
          retry_token: "current",
        },
      ],
    ];
    render(<ThreadSubagentBatches threadId="thread-1" />);
    fireEvent.click(screen.getByRole("button", { name: "Batches" }));
    fireEvent.click(await screen.findByRole("button", { name: "View items" }));

    for (const name of ["Pause", "Cancel", "Retry"]) {
      expect(await screen.findByRole("button", { name })).toHaveProperty(
        "disabled",
        true,
      );
    }
    expect(
      screen.getByRole("link", { name: "Export JSONL" }).getAttribute("href"),
    ).toBe("/results.jsonl");
  });

  it("keeps historical batches readable when the worker is stopped", async () => {
    batchState.batches = [HISTORICAL_BATCH];
    render(<ThreadSubagentBatches threadId="thread-1" />);

    fireEvent.click(screen.getByRole("button", { name: "Batches" }));

    expect(
      await screen.findByText(
        "The batch worker is not running. Historical batches are read-only.",
      ),
    ).toBeDefined();
    expect(screen.getByRole("button", { name: "Pause" })).toHaveProperty(
      "disabled",
      true,
    );
    expect(screen.getByRole("button", { name: "Cancel" })).toHaveProperty(
      "disabled",
      true,
    );
    expect(
      screen.getByRole("link", { name: "Export JSONL" }).getAttribute("href"),
    ).toBe("/results.jsonl");
  });

  it("hides an unused batch surface when neither worker nor history exists", () => {
    render(<ThreadSubagentBatches threadId="thread-1" />);
    expect(screen.queryByRole("button", { name: "Batches" })).toBeNull();
  });

  it("loads the next page of batch items", async () => {
    batchState.batches = [HISTORICAL_BATCH];
    batchState.itemPages = [
      [
        {
          id: "item-1",
          item_key: "record-1",
          status: "succeeded",
          result_preview: "done",
        },
      ],
    ];
    batchState.hasNextPage = true;
    render(<ThreadSubagentBatches threadId="thread-1" />);

    fireEvent.click(screen.getByRole("button", { name: "Batches" }));
    fireEvent.click(screen.getByRole("button", { name: "View items" }));
    fireEvent.click(await screen.findByRole("button", { name: "Load more" }));

    expect(batchState.fetchNextPage).toHaveBeenCalledTimes(1);
  });
});

describe("agent conversation jobs", () => {
  it("keeps a colleague's empty drawer private when the worker is active", () => {
    featureState.workerRunning = true;
    render(<ThreadSubagentBatches threadId="other-chat" hideWhenEmpty />);
    expect(screen.queryByRole("button", { name: "Batches" })).toBeNull();
  });

  it("shows only the advertised Cancel and keeps item failures readable", async () => {
    featureState.workerRunning = true;
    batchState.batches = [
      {
        ...HISTORICAL_BATCH,
        read_only: true,
        follow_up: { state: "working", finished: 1, total: 2 },
        controls: ["cancel"],
      },
    ];
    batchState.itemPages = [
      [
        {
          id: "one",
          item_key: "part",
          status: "failed",
          retry_token: "current",
        },
      ],
    ];
    render(<ThreadSubagentBatches threadId="thread-1" />);
    fireEvent.click(screen.getByRole("button", { name: "Batches" }));
    fireEvent.click(await screen.findByRole("button", { name: "View items" }));
    expect(screen.queryByRole("button", { name: "Pause" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(batchState.control).toHaveBeenCalledWith({
      batchId: "batch-1",
      action: "cancel",
    });
  });

  it.each([
    ["stopped_by_requester", "Stopped by you."],
    ["stopped_by_manager", "Stopped by a manager."],
  ])(
    "shows the deadline and stop actor when a large job ends (%s)",
    async (reason, copy) => {
      const mount = document.createElement("div");
      document.body.appendChild(mount);
      featureState.workerRunning = true;
      const working = {
        ...HISTORICAL_BATCH,
        follow_up: { state: "waiting", finished: 0, total: 2 },
      };
      batchState.batches = [working];
      const component = (
        <ThreadSubagentBatches
          accountId="starter"
          threadId="thread-1"
          noticeContainer={mount}
        />
      );
      const view = render(component);
      expect(mount.textContent).toContain("This conversation is busy");
      batchState.batches = [
        {
          ...working,
          status: "cancelled",
          follow_up: {
            state: "ended",
            reason,
            finished: 1,
            total: 2,
            timed_out: 1,
          },
        },
      ];
      view.rerender(
        <ThreadSubagentBatches
          accountId="starter"
          threadId="thread-1"
          noticeContainer={mount}
        />,
      );
      expect(mount.textContent).toBe("");
      fireEvent.click(screen.getByRole("button", { name: "Batches" }));
      expect(
        await screen.findByText(/Time limit reached for 1 checks/),
      ).toBeDefined();
      expect(screen.getByText(copy, { exact: false })).toBeDefined();
      mount.remove();
    },
  );

  it("shows only the newest unavailable job above the composer and remembers dismissal per account", async () => {
    const mount = document.createElement("div");
    document.body.appendChild(mount);
    const job = {
      ...HISTORICAL_BATCH,
      read_only: true,
      status: "cancelled",
      controls: [],
      follow_up: {
        state: "ended",
        reason: "unavailable",
        finished: 1,
        total: 2,
      },
    };
    batchState.batches = [job];
    const view = render(
      <ThreadSubagentBatches
        accountId="starter"
        threadId="thread-1"
        noticeContainer={mount}
      />,
    );
    expect(mount.textContent).toContain("1 of 2 checks finished");
    fireEvent.click(screen.getByRole("button", { name: "Open Batches" }));
    expect(await screen.findByRole("dialog")).toBeDefined();
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    fireEvent.click(await screen.findByRole("button", { name: "Dismiss" }));
    view.unmount();
    const again = render(
      <ThreadSubagentBatches
        accountId="starter"
        threadId="thread-1"
        noticeContainer={mount}
      />,
    );
    expect(mount.textContent).toBe("");
    again.rerender(
      <ThreadSubagentBatches
        accountId="other"
        threadId="thread-1"
        noticeContainer={mount}
      />,
    );
    expect(mount.textContent).toContain("1 of 2 checks finished");
    for (const reason of ["cancelled", "interrupted", "future"]) {
      batchState.batches = [
        { ...job, follow_up: { ...job.follow_up, reason } },
        job,
      ];
      again.rerender(
        <ThreadSubagentBatches
          accountId="other"
          threadId="thread-1"
          noticeContainer={mount}
        />,
      );
      expect(mount.textContent).toBe("");
    }
    mount.remove();
  });
});

const failure = {
  id: "item-1",
  item_key: "Receipt",
  status: "failed",
  retry_token: "current",
};

it.each([
  ["Retry", failure],
  ["Review retry", { ...failure, stop_reason: "model_stream_interrupted" }],
])(
  "explains why %s is unavailable while the worker is stopped",
  async (name, item) => {
    const reason = "You can retry when the batch worker is running.";
    batchState.batches = [HISTORICAL_BATCH];
    batchState.itemPages = [[item]];
    const { rerender } = render(<ThreadSubagentBatches threadId="thread-1" />);
    fireEvent.click(screen.getByRole("button", { name: "Batches" }));
    fireEvent.click(await screen.findByRole("button", { name: "View items" }));
    const retry = await screen.findByRole("button", { name });
    expect(retry).toHaveProperty("disabled", true);
    const described = document.getElementById(
      retry.getAttribute("aria-describedby") ?? "",
    );
    expect(described?.textContent).toBe(reason);

    featureState.workerRunning = true;
    rerender(<ThreadSubagentBatches threadId="thread-1" />);
    expect(screen.getByRole("button", { name })).toHaveProperty(
      "disabled",
      false,
    );
    expect(screen.queryByText(reason)).toBeNull();

    // The worker is not what holds this one back.
    featureState.workerRunning = false;
    batchState.batches = [{ ...HISTORICAL_BATCH, read_only: true }];
    rerender(<ThreadSubagentBatches threadId="thread-1" />);
    expect(screen.queryByText(reason)).toBeNull();
  },
);

it("closes an open confirmation when the worker stops", async () => {
  featureState.workerRunning = true;
  batchState.batches = [HISTORICAL_BATCH];
  batchState.itemPages = [
    [{ ...failure, stop_reason: "model_stream_interrupted" }],
  ];
  const { rerender } = render(<ThreadSubagentBatches threadId="thread-1" />);
  fireEvent.click(screen.getByRole("button", { name: "Batches" }));
  fireEvent.click(await screen.findByRole("button", { name: "View items" }));
  fireEvent.click(await screen.findByRole("button", { name: "Review retry" }));
  const dialog = { name: "Retry “Receipt”?" };
  expect(await screen.findByRole("dialog", dialog)).toBeDefined();
  featureState.workerRunning = false;
  rerender(<ThreadSubagentBatches threadId="thread-1" />);
  expect(screen.queryByRole("dialog", dialog)).toBeNull();
  expect(batchState.retry).not.toHaveBeenCalled();
});

it.each(["succeeded", "failed", "cancelled"])(
  "keeps the partial result with no direct retry for an interrupted %s item",
  async (status) => {
    batchState.batches = [
      status === "cancelled"
        ? {
            ...HISTORICAL_BATCH,
            follow_up: {
              state: "working",
              finished: 0,
              total: 1,
              timed_out: 1,
            },
          }
        : HISTORICAL_BATCH,
    ];
    batchState.itemPages = [
      [
        {
          id: "item-1",
          item_key: "First check",
          status,
          retry_token: "current",
          result_preview:
            "First receipt matched.\n\nThis reply was interrupted. Its planned actions did not run. Check earlier results before continuing.",
          stop_reason: "model_stream_interrupted",
        },
      ],
    ];
    render(<ThreadSubagentBatches threadId="thread-1" />);
    fireEvent.click(screen.getByRole("button", { name: "Batches" }));
    fireEvent.click(await screen.findByRole("button", { name: "View items" }));
    expect(screen.getByText("First receipt matched.")).toBeDefined();
    expect(screen.queryByText(status)).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    // The worker is stopped, so a failed item can only be reviewed later.
    expect(
      screen.queryByRole("button", { name: "Review retry" }) !== null,
    ).toBe(status === "failed");
    expect(screen.getByText("Interrupted")).toBeDefined();
    if (status === "cancelled") {
      expect(
        screen.getByText("This check did not finish before the time limit."),
      ).toBeDefined();
    }
    expect(screen.queryByText(/Its planned actions/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Hide items" }));
    expect(screen.getByText("Includes interrupted items")).toBeDefined();
  },
);

it("uses neutral progress because the summary counts interrupted partials among successes", () => {
  expect(enUS.subagentBatches.status.completed).toBe("Ended");
  expect(enUS.subagentBatches.progress(1, 1)).toBe("1 of 1 ended");
  expect(enUS.subagentBatches.limits(3, 1)).toBe(
    "Up to 3 active · up to 1 running",
  );
});
it("does not label a new attempt with an earlier stop reason", async () => {
  batchState.batches = [HISTORICAL_BATCH];
  batchState.itemPages = [
    [
      {
        id: "item-1",
        item_key: "Trial",
        status: "running",
        stop_reason: "model_stream_interrupted",
      },
    ],
  ];
  render(<ThreadSubagentBatches threadId="thread-1" />);
  fireEvent.click(screen.getByRole("button", { name: "Batches" }));
  fireEvent.click(await screen.findByRole("button", { name: "View items" }));
  expect(screen.queryByText("Interrupted")).toBeNull();
});

it("requires confirmation before retrying just the selected interrupted item", async () => {
  featureState.workerRunning = true;
  batchState.batches = [HISTORICAL_BATCH];
  batchState.itemPages = [
    ["First", "Second"].map((item_key) => ({
      id: "id-" + item_key,
      retry_token: "failure-" + item_key,
      item_key,
      status: "failed",
      stop_reason: "model_stream_interrupted",
      result_preview: "Partial result",
    })),
  ];
  render(<ThreadSubagentBatches threadId="thread-1" />);
  fireEvent.click(screen.getByRole("button", { name: "Batches" }));
  fireEvent.click(await screen.findByRole("button", { name: "View items" }));
  const open = () =>
    fireEvent.click(
      screen.getAllByRole("button", { name: "Review retry" })[1]!,
    );
  open();
  expect(
    await screen.findByRole("dialog", { name: "Retry “Second”?" }),
  ).toBeDefined();
  expect(screen.getByText("Earlier actions may run again.")).toBeDefined();
  expect(batchState.retry).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(batchState.retry).not.toHaveBeenCalled();
  open();
  fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
  expect(batchState.retry).toHaveBeenCalledTimes(1);
  expect(batchState.retry).toHaveBeenCalledWith({
    itemId: "id-Second",
    retryToken: "failure-Second",
    confirmInterruption: true,
  });
});

it.each([
  { status: "succeeded" },
  { status: "failed", read_only: true },
  { status: "failed", follow_up: { state: "working", finished: 0, total: 1 } },
  { status: "cancelled" },
])(
  "keeps interrupted results outside ordinary writable failures read-only: %o",
  async ({ status, ...batch }) => {
    featureState.workerRunning = true;
    batchState.batches = [{ ...HISTORICAL_BATCH, ...batch }];
    batchState.itemPages = [
      [
        {
          id: "item",
          item_key: "Receipt",
          status,
          retry_token: "current",
          stop_reason: "model_stream_interrupted",
        },
      ],
    ];
    render(<ThreadSubagentBatches threadId="thread-1" />);
    fireEvent.click(screen.getByRole("button", { name: "Batches" }));
    fireEvent.click(await screen.findByRole("button", { name: "View items" }));
    expect(screen.getByText("Receipt")).toBeDefined();
    expect(screen.queryByRole("button", { name: "Review retry" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  },
);

it.each([true, false])(
  "distinguishes an interrupted job's deadline from shutdown (timed out %s)",
  async (timed_out) => {
    batchState.batches = [
      {
        ...HISTORICAL_BATCH,
        follow_up: {
          state: "working",
          finished: 0,
          total: 1,
          timed_out: timed_out ? 1 : 0,
        },
      },
    ];
    batchState.itemPages = [
      [
        {
          id: "item",
          item_key: "Receipt",
          status: "cancelled",
          timed_out,
          error: "raw cancellation",
          stop_reason: "model_stream_interrupted",
          result_preview: "One receipt matched.",
        },
      ],
    ];
    render(<ThreadSubagentBatches threadId="thread-1" />);
    fireEvent.click(screen.getByRole("button", { name: "Batches" }));
    fireEvent.click(await screen.findByRole("button", { name: "View items" }));
    expect(screen.getByText("Interrupted")).toBeDefined();
    expect(screen.getByText("One receipt matched.")).toBeDefined();
    expect(screen.queryByText("raw cancellation")).toBeNull();
    expect(
      !!screen.queryByText("This check did not finish before the time limit."),
    ).toBe(timed_out);
    expect(
      !!screen.queryByText("The job ended before this check finished."),
    ).toBe(!timed_out);
  },
);

it("keeps a failed item's evidence without retry after batch cancellation", async () => {
  featureState.workerRunning = true;
  batchState.batches = [{ ...HISTORICAL_BATCH, status: "cancelled" }];
  batchState.itemPages = [
    [
      {
        id: "item",
        item_key: "Receipt",
        status: "failed",
        retry_token: "current",
        stop_reason: "model_stream_interrupted",
        result_preview: "One receipt matched.",
      },
      { id: "other", item_key: "Other", status: "cancelled" },
    ],
  ];
  render(<ThreadSubagentBatches threadId="thread-1" />);
  fireEvent.click(screen.getByRole("button", { name: "Batches" }));
  fireEvent.click(await screen.findByRole("button", { name: "View items" }));
  expect(screen.getByText("Interrupted")).toBeDefined();
  expect(screen.getByText("One receipt matched.")).toBeDefined();
  expect(screen.queryByRole("button", { name: "Review retry" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
});

it("closes an open confirmation when polling replaces a failure with the same timestamp", async () => {
  featureState.workerRunning = true;
  batchState.batches = [HISTORICAL_BATCH];
  const failure = {
    id: "same-item",
    item_key: "Second",
    status: "failed",
    stop_reason: "model_stream_interrupted",
    updated_at: "2026-08-24T00:01:00Z",
    retry_token: "old",
  };
  batchState.itemPages = [[failure]];
  const { rerender } = render(<ThreadSubagentBatches threadId="thread-1" />);
  fireEvent.click(screen.getByRole("button", { name: "Batches" }));
  fireEvent.click(await screen.findByRole("button", { name: "View items" }));
  fireEvent.click(await screen.findByRole("button", { name: "Review retry" }));
  const dialog = { name: "Retry “Second”?" };
  expect(await screen.findByRole("dialog", dialog)).toBeDefined();
  batchState.itemPages = [[{ ...failure, retry_token: "new" }]];
  rerender(<ThreadSubagentBatches threadId="thread-1" />);
  expect(screen.queryByRole("dialog", dialog)).toBeNull();
  expect(batchState.retry).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByRole("button", { name: "Review retry" }));
  fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
  expect(batchState.retry).toHaveBeenCalledWith({
    itemId: "same-item",
    retryToken: "new",
    confirmInterruption: true,
  });
});

it.each([
  ["paused", "provider_unavailable", true],
  ["paused", undefined, false],
  ["paused", "future", false],
  ["running", "provider_unavailable", false],
] as const)(
  "explains a provider pause only while active (%s, %s)",
  async (status, code, visible) => {
    featureState.workerRunning = true;
    batchState.batches = [
      {
        ...HISTORICAL_BATCH,
        status,
        pause_reason_code: code,
        pause_reason: "Raw provider response",
      },
    ];
    render(<ThreadSubagentBatches threadId="thread-1" />);
    fireEvent.click(screen.getByRole("button", { name: "Batches" }));
    await screen.findByText(HISTORICAL_BATCH.title);
    expect(Boolean(screen.queryByText("The model is unavailable."))).toBe(
      visible,
    );
    expect(screen.queryByText("Raw provider response")).toBeNull();
    if (visible) {
      fireEvent.click(screen.getByRole("button", { name: "Resume" }));
      expect(batchState.control).toHaveBeenCalledOnce();
    }
  },
);
