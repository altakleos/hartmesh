import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { act, screen } from "@testing-library/react";

import { SynthTaskRow } from "@/components/workspace/tasks/task-row";
import type { SynthTask } from "@/core/synth-tasks/api";

import { synthTask, taskTime } from "../../../../fixtures/synth-tasks";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

beforeEach(() => {
  rs.useFakeTimers({ toFake: ["Date"] });
  rs.setSystemTime(new Date("2026-12-22T16:00:00Z"));
});
afterEach(() => {
  cleanSynth();
  rs.useRealTimers();
});

type Locale = "en-US" | "zh-CN";
async function row(
  task: Partial<SynthTask>,
  {
    mine = true,
    owner = "Casey Hall",
    locale = "en-US",
    ...rest
  }: {
    mine?: boolean;
    owner?: string | null;
    locale?: Locale;
    named?: boolean;
    schedulerRunning?: boolean;
  } = {},
) {
  const zone = new Intl.DateTimeFormat().resolvedOptions().timeZone;
  const content = (
    <SynthTaskRow
      task={synthTask({
        timezone: zone,
        next_run_at: new Date(2026, 11, 28, 8).toISOString(),
        ...task,
      })}
      mine={mine}
      owner={owner}
      open={rs.fn()}
      {...rest}
    />
  );
  // The texts are loaded when they are first needed.
  await act(async () => void renderSynth(content, locale));
  const button = await screen.findByRole("button");
  const lines = [...button.querySelectorAll("[data-line]")];
  const text = lines.map((line) => line.textContent);
  cleanSynth();
  return text;
}

const last = taskTime({ at: "2026-12-14T18:20:00Z" });
const off = { reason: "new_owner", at: last.at, previous_owner: "bo" };
const once = {
  schedule_type: "once",
  next_run_at: null,
  last,
  ended_at: "2026-12-18T18:20:00Z",
} as const;
const paused = { ...synthTask().synth, name: "Nova", status: "suspended" };

const states: [
  string,
  Partial<SynthTask>,
  Record<"mine" | "theirs", [en: string, zh: string]>,
][] = [
  [
    "a new result",
    { new_result: true },
    {
      mine: [
        "New result · Next: Monday, Dec 28",
        "新结果 · 下次：12月28日星期一",
      ],
      theirs: [
        "New result · Next: Monday, Dec 28",
        "新结果 · 下次：12月28日星期一",
      ],
    },
  ],
  [
    "a question",
    { state: "question" },
    {
      mine: ["Asks a question", "有问题待回答"],
      theirs: ["Waiting for Casey Hall", "等待 Casey Hall 处理"],
    },
  ],
  [
    "an answer",
    { state: "answered" },
    {
      mine: ["Answered · not resumed", "已回答 · 尚未继续"],
      theirs: ["Waiting for Casey Hall", "等待 Casey Hall 处理"],
    },
  ],
  [
    "changes",
    { state: "changes" },
    {
      mine: ["Changes requested · not resumed", "已要求修改 · 尚未继续"],
      theirs: ["Waiting for Casey Hall", "等待 Casey Hall 处理"],
    },
  ],
  [
    "a review",
    { ...once, status: "completed", state: "review" },
    {
      mine: ["Ready for review", "待审核"],
      theirs: ["Waiting for Casey Hall to review", "等待 Casey Hall 审核"],
    },
  ],
  [
    "off",
    { status: "paused", off },
    {
      mine: ["Off until you resume it", "已关闭，等你恢复"],
      theirs: [
        "Off until Casey Hall resumes it",
        "已关闭，等待 Casey Hall 恢复",
      ],
    },
  ],
];
const alike: [string, Partial<SynthTask>, string, string][] = [
  [
    "withdrawn",
    { withdrawn: { by: "toni", at: last.at } },
    "Withdrawn Monday, Dec 14",
    "12月14日星期一撤回",
  ],
  ["paused", { status: "paused" }, "Paused", "已暂停"],
  ["its synth is paused", { synth: paused }, "Nova is paused", "Nova 已暂停"],
  ["working", { state: "working" }, "Working now", "正在工作"],
  ["its turn", { state: "waiting" }, "Waiting to start", "等待开始"],
  ["stopped", { state: "stopped" }, "Stopped", "已停止"],
  [
    "done",
    { ...once, status: "completed", state: "result" },
    "Done Friday, Dec 18",
    "12月18日星期五完成",
  ],
  [
    "it did not run",
    { ...once, status: "failed", state: "could_not_start" },
    "Did not run Monday, Dec 14",
    "12月14日星期一未执行",
  ],
  [
    "failed",
    { ...once, status: "completed", state: "error" },
    "Failed",
    "失败",
  ],
];

describe("the state of a synth's task", () => {
  const cases = [
    ...states,
    ...alike.map(
      ([name, task, en, zh]) =>
        [
          name,
          task,
          { mine: [en, zh], theirs: [en, zh] },
        ] as (typeof states)[0],
    ),
  ];
  it.each(cases)("%s", async (_name, task, expected) => {
    for (const mine of [true, false])
      for (const locale of ["en-US", "zh-CN"] as const)
        expect((await row(task, { mine, locale }))[2]).toBe(
          expected[mine ? "mine" : "theirs"][locale === "en-US" ? 0 : 1],
        );
  });

  it("nobody owns: it waits for the next owner", async () => {
    const nobody = { mine: false, owner: null };
    expect((await row({ state: "question" }, nobody))[2]).toBe(
      "Waiting for an owner",
    );
    expect((await row({ status: "paused", off }, nobody))[2]).toBe(
      "Off until the next owner resumes it",
    );
  });

  it("did not finish last time, and says when it runs again", async () => {
    expect((await row({ state: "error" })).slice(2)).toEqual([
      "Did not finish last time",
      "Next: Monday, Dec 28",
    ]);
  });

  it("does not promise a time while nothing runs", async () => {
    expect((await row({ next_blocked: "ceiling" }))[2]).toBe("Not running now");
    expect((await row({}, { schedulerRunning: false }))[2]).toBe(
      "Not running now",
    );
  });

  it("has the clock with the day where the line above has none", async () => {
    expect((await row({ schedule_type: "once" }))[2]).toMatch(
      /^Next: Monday, Dec 28 at 8:00.AM$/,
    );
  });

  // It is 16:00:00 UTC.
  it("still names a time the server is about to act on", async () => {
    const next_run_at = "2026-12-22T15:59:01Z";
    expect((await row({ next_run_at }))[2]).toMatch(/^Next: /);
  });

  // The task may well have run since the page last read it.
  it("says nothing of a passed time, and leaves no empty line", async () => {
    const next_run_at = "2026-12-22T15:59:00Z";
    const schedule = "Every Monday at 8:00 AM";
    for (const locale of ["en-US", "zh-CN"] as const)
      expect(await row({ next_run_at }, { locale })).toHaveLength(2);
    expect(await row({ next_run_at })).toEqual(["Count the shelves", schedule]);
    expect((await row({ next_run_at, new_result: true })).slice(2)).toEqual([
      "New result",
    ]);
    expect((await row({ next_run_at, state: "error" })).slice(2)).toEqual([
      "Did not finish last time",
    ]);
  });

  it("still says that nothing runs, also of a passed time", async () => {
    const next_run_at = "2026-12-22T15:59:00Z";
    expect((await row({ next_run_at }, { schedulerRunning: false }))[2]).toBe(
      "Not running now",
    );
    expect((await row({ next_run_at, next_blocked: "ceiling" }))[2]).toBe(
      "Not running now",
    );
  });

  it("stops naming it while the page stays open", async () => {
    rs.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    rs.setSystemTime(new Date("2026-12-22T16:00:00Z"));
    await act(
      async () =>
        void renderSynth(
          <SynthTaskRow
            task={synthTask({ next_run_at: "2026-12-22T16:00:00Z" })}
            mine
            owner="Casey Hall"
            open={rs.fn()}
          />,
          "en-US",
        ),
    );
    const button = await screen.findByRole("button");
    expect(button.textContent).toContain("Next: ");
    await act(() => rs.advanceTimersByTimeAsync(65_000));
    expect(button.textContent).not.toContain("Next: ");
    expect(button.textContent).not.toContain("Not running now");
    expect(button.querySelectorAll("[data-line]")).toHaveLength(2);
  });
});

it("names the synth before the schedule, and that the task is open to everyone", async () => {
  const named = { named: true };
  const everyone = { open_to_everyone: true };
  expect((await row(everyone, named))[1]).toBe(
    "Stock keeper open to everyone · every Monday at 8:00 AM",
  );
  // Others see the synth, but not this task of it.
  expect((await row({ shared: true, open_to_everyone: false }, named))[1]).toBe(
    "Stock keeper · every Monday at 8:00 AM",
  );
  expect((await row(everyone, { ...named, locale: "zh-CN" }))[1]).toMatch(
    /^Stock keeper 对所有人开放 · /,
  );
  expect((await row({}))[1]).toBe("Every Monday at 8:00 AM");
});
