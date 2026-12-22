import { readFileSync } from "node:fs";

import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import {
  act,
  cleanup,
  fireEvent,
  screen,
  waitFor,
} from "@testing-library/react";
import type { ReactNode } from "react";

rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "" }));
const i18n = rs.hoisted(() => ({ t: {} as unknown }));
rs.mock("@/core/i18n/hooks", () => ({
  useI18n: () => ({ t: i18n.t, locale: "en-US" }),
}));
const selects = rs.hoisted(() => ({
  change: new Map<string, (value: string) => void>(),
}));
rs.mock("@/components/ui/select", () => ({
  Select: ({
    value,
    onValueChange,
    children,
  }: {
    value: string;
    onValueChange: (value: string) => void;
    children: ReactNode;
  }) => {
    selects.change.set(value, onValueChange);
    return <output data-value={value}>{children}</output>;
  },
  SelectTrigger: () => null,
  SelectValue: () => null,
  SelectContent: () => null,
  SelectItem: () => null,
}));

import {
  TelegramSettingsBlock,
  timeZonesWith,
} from "@/components/workspace/telegram/settings-block";
import { fetch } from "@/core/api/fetcher";
import { createEnUS } from "@/core/i18n/locales/en-US";
import { createZhCN } from "@/core/i18n/locales/zh-CN";
import type { Settings } from "@/core/telegram-bots/api";

import { clearClients, json, renderWithClient, server } from "./support";

i18n.t = createEnUS("HartMesh");

const settings: Settings = {
  timezone: "Europe/Lisbon",
  locale: "en-US",
  quiet_enabled: true,
  quiet_start: "21:00",
  quiet_end: "07:00",
  notify: "all",
  summary_enabled: true,
  summary_time: "08:00",
};

function start(answer: () => Response) {
  const { calls, handle } = server({
    "PUT /api/telegram-bots/settings": answer,
  });
  rs.mocked(fetch).mockImplementation(handle);
  renderWithClient(
    <TelegramSettingsBlock settings={settings} showMessageSettings />,
  );
  return calls;
}

afterEach(() => {
  cleanup();
  clearClients();
  selects.change.clear();
  rs.mocked(fetch).mockReset();
});

const shown = () =>
  Array.from(document.querySelectorAll("output")).map((element) =>
    element.getAttribute("data-value"),
  );

describe("the settings block", () => {
  it("language and time zone are saved on change", async () => {
    const calls = start(() => json(settings));
    selects.change.get("en-US")?.("zh-CN");
    await screen.findByText("Saved.");
    selects.change.get("Europe/Lisbon")?.("Asia/Tokyo");
    await waitFor(() => expect(calls).toHaveLength(2));
    expect(calls.map(({ body }) => body)).toEqual([
      { locale: "zh-CN" },
      { timezone: "Asia/Tokyo" },
    ]);
  });

  it("a refusal restores the stored value and shows its sentence", async () => {
    start(() => json({ detail: "no", reason: "invalid-timezone" }, 400));
    selects.change.get("Europe/Lisbon")?.("Asia/Tokyo");
    await screen.findByText("Choose your time zone, then try again.");
    await waitFor(() => expect(shown()).toContain("Europe/Lisbon"));
  });

  it("any other refusal shows the general sentence", async () => {
    start(() => json({ detail: "no", reason: "something-new" }, 400));
    selects.change.get("en-US")?.("zh-CN");
    await screen.findByText("That could not be saved. Try again.");
    await waitFor(() => expect(shown()).toContain("en-US"));
  });

  it("keeps showing a choice while its own request runs", async () => {
    const answers: ((response: Response) => void)[] = [];
    start(() => json(settings));
    rs.mocked(fetch).mockImplementation(
      () => new Promise((resolve) => answers.push(resolve)),
    );
    selects.change.get("en-US")?.("zh-CN");
    selects.change.get("Europe/Lisbon")?.("Asia/Tokyo");
    await waitFor(() => expect(answers).toHaveLength(2));
    await waitFor(() => expect(shown()).toContain("Asia/Tokyo"));
    answers[0]?.(json(settings));
    await waitFor(() => expect(shown()).toContain("en-US"));
    expect(shown()).toContain("Asia/Tokyo");
    answers[1]?.(json(settings));
    await waitFor(() => expect(shown()).toContain("Europe/Lisbon"));
  });

  it("offers the stored zone in a browser that lists none", () => {
    const list = Intl.supportedValuesOf;
    Reflect.set(Intl, "supportedValuesOf", undefined);
    expect(timeZonesWith("Asia/Tokyo")).toEqual(["Asia/Tokyo"]);
    Reflect.set(Intl, "supportedValuesOf", list);
  });

  it("keeps a stored zone this browser does not list", () => {
    expect(timeZonesWith("Old/Zone")[0]).toBe("Old/Zone");
    expect(timeZonesWith("Asia/Tokyo")).toContain("Asia/Tokyo");
  });
});

describe("message preferences", () => {
  it("saves notification and both switches using only the changed field", async () => {
    const calls = start(() => json(settings));
    selects.change.get("all")?.("questions");
    await waitFor(() => expect(calls).toHaveLength(1));
    fireEvent.click(screen.getByRole("switch", { name: "Quiet hours" }));
    await waitFor(() => expect(calls).toHaveLength(2));
    fireEvent.click(screen.getByRole("switch", { name: "Morning summary" }));
    await waitFor(() => expect(calls).toHaveLength(3));
    expect(calls.map(({ body }) => body)).toEqual([
      { notify: "questions" },
      { quiet_enabled: false },
      { summary_enabled: false },
    ]);
  });

  it("saves a time on blur and refuses equal quiet times without a request", async () => {
    const calls = start(() => json(settings));
    const from = screen.getByLabelText("From");
    fireEvent.change(from, { target: { value: "07:00" } });
    fireEvent.blur(from);
    await screen.findByText("The two times must differ.");
    expect(calls).toHaveLength(0);
    fireEvent.change(from, { target: { value: "22:30" } });
    expect(calls).toHaveLength(0);
    fireEvent.blur(from);
    await waitFor(() =>
      expect(calls.map(({ body }) => body)).toEqual([{ quiet_start: "22:30" }]),
    );
  });

  it("restores a refused time and shows the fixed invalid-time sentence", async () => {
    start(() => json({ reason: "invalid-time" }, 400));
    const at = screen.getByLabelText<HTMLInputElement>("At");
    fireEvent.change(at, { target: { value: "09:15" } });
    fireEvent.blur(at);
    await screen.findByText("Use a time like 21:00.");
    await waitFor(() => expect(at.value).toBe("08:00"));
  });

  it("hides proactive settings when the caller disables them", () => {
    renderWithClient(
      <TelegramSettingsBlock settings={settings} showMessageSettings={false} />,
    );
    expect(screen.queryByRole("switch")).toBeNull();
    expect(selects.change.has("all")).toBe(false);
  });
});

describe("the times in the sentences", () => {
  const format = Object.getOwnPropertyDescriptor(
    Date.prototype,
    "toLocaleTimeString",
  )!.value as Date["toLocaleTimeString"];
  /** A browser of this language: it answers where the page names none. */
  function browser(language: string) {
    rs.spyOn(Date.prototype, "toLocaleTimeString").mockImplementation(function (
      this: Date,
      locales?: Intl.LocalesArgument,
      options?: Intl.DateTimeFormatOptions,
    ) {
      return format.call(this, locales ?? language, options);
    });
  }
  const draw = (change: Partial<Settings>) =>
    renderWithClient(
      <TelegramSettingsBlock
        settings={{ ...settings, ...change }}
        showMessageSettings
      />,
    );
  const zone = process.env.TZ;
  beforeEach(() => {
    process.env.TZ = "America/New_York";
    // Without a zone of its own the test would not see a time that moves.
    expect(new Date(2026, 0, 1).getTimezoneOffset()).toBe(300);
  });
  afterEach(() => {
    if (zone === undefined) delete process.env.TZ;
    else process.env.TZ = zone;
    rs.restoreAllMocks();
    i18n.t = createEnUS("HartMesh");
  });

  it.each([
    ["en-US", "09:00 PM", "07:00 AM", "08:00 AM"],
    ["en-GB", "21:00", "07:00", "08:00"],
  ])(
    "follow a browser in %s, whatever the product's language is",
    (language, start, end, summary) => {
      browser(language);
      draw({});
      screen.getByText(
        `From ${start} to ${end} messages arrive without sound, except in a chat where you wrote or pressed a button in the last 30 minutes. Nothing is held back.`,
      );
      screen.getByText(
        `At ${summary}, each synth with something to report sends one message without sound: what was finished and what waits for you. Nothing is sent on a day with nothing to say.`,
      );
      cleanup();

      i18n.t = createZhCN("HartMesh");
      draw({});
      screen.getByText(new RegExp(`^从 ${start} 到 ${end}，消息会静音送达`));
      screen.getByText(
        `每天 ${summary}，有事要报告的 Synth 会静音发送一条摘要：已完成的工作和等待你处理的事项。没有内容时不会发送。`,
      );
    },
  );

  // The server, which decides when it is sent, reads the same cases.
  const { cases } = JSON.parse(
    readFileSync(
      "../contracts/telegram_summary_quiet_hours_cases.json",
      "utf8",
    ),
  ) as {
    cases: (Pick<Settings, "quiet_start" | "quiet_end" | "summary_time"> & {
      comes: string;
    })[];
  };
  const summarySentence = (waits: boolean, at: string) =>
    `At ${at}${waits ? ", when your quiet hours end" : ""}, each synth with something to report sends one message without sound: what was finished and what waits for you. Nothing is sent on a day with nothing to say.`;
  const quietSentence = (from: string, to: string, held: string) =>
    `From ${from} to ${to} messages arrive without sound, except in a chat where you wrote or pressed a button in the last 30 minutes. ${held}`;

  it.each(cases)(
    "quiet from $quiet_start to $quiet_end, summary at $summary_time: comes at $comes",
    ({ comes, ...times }) => {
      const waits = comes !== times.summary_time;
      browser("en-GB");
      draw(times);
      screen.getByText(summarySentence(waits, comes));
      screen.getByText(
        quietSentence(
          times.quiet_start,
          times.quiet_end,
          waits
            ? "Only the morning summary waits until they end."
            : "Nothing is held back.",
        ),
      );
      cleanup();

      i18n.t = createZhCN("HartMesh");
      draw(times);
      screen.getByText(
        `每天 ${comes}${waits ? " 静音时段结束时" : ""}，有事要报告的 Synth 会静音发送一条摘要：已完成的工作和等待你处理的事项。没有内容时不会发送。`,
      );
      screen.getByText(
        `从 ${times.quiet_start} 到 ${times.quiet_end}，消息会静音送达，但你在过去 30 分钟内发过消息或按过按钮的聊天除外。${waits ? "只有晨间摘要会等到静音时段结束后发送。" : "消息不会被延迟。"}`,
      );
    },
  );

  it("holds nothing back while the summary is off, also while that is saved", () => {
    browser("en-GB");
    rs.mocked(fetch).mockImplementation(() => new Promise(() => undefined));
    draw({ quiet_end: "09:00" });
    screen.getByText(
      quietSentence(
        "21:00",
        "09:00",
        "Only the morning summary waits until they end.",
      ),
    );
    fireEvent.click(screen.getByRole("switch", { name: "Morning summary" }));
    screen.getByText(quietSentence("21:00", "09:00", "Nothing is held back."));
  });

  it("follows a quiet-hours switch while it is being saved", () => {
    browser("en-GB");
    rs.mocked(fetch).mockImplementation(() => new Promise(() => undefined));
    draw({ quiet_end: "09:00" });
    screen.getByText(/^At 09:00, when your quiet hours end,/);
    fireEvent.click(screen.getByRole("switch", { name: "Quiet hours" }));
    screen.getByText(/^At 08:00, each synth/);
  });

  it("keeps both sentences on one end of the quiet hours while it is saved, and after a refusal", async () => {
    browser("en-GB");
    let answer!: (response: Response) => void;
    rs.mocked(fetch).mockImplementation(
      () => new Promise((resolve) => (answer = resolve)),
    );
    draw({});
    const sentences = () => [
      screen.getByText(/messages arrive without sound/).textContent,
      screen.getByText(/each synth with something to report/).textContent,
    ];
    const to = screen.getByLabelText("To");
    fireEvent.change(to, { target: { value: "09:00" } });
    fireEvent.blur(to);
    let [quiet, summary] = sentences();
    expect(quiet).toContain("From 21:00 to 09:00");
    expect(summary).toContain("At 09:00, when your quiet hours end");
    await act(async () =>
      answer(json({ detail: "no", reason: "invalid-time" }, 400)),
    );
    await waitFor(() =>
      expect(sentences()[0]).toContain("From 21:00 to 07:00"),
    );
    [quiet, summary] = sentences();
    expect(summary).toContain("At 08:00, each synth");
  });

  it("names the summary's own time while there are no quiet hours", () => {
    browser("en-GB");
    draw({ quiet_enabled: false, quiet_end: "09:00" });
    screen.getByText(/^At 08:00, each synth/);
  });
});

it("retires an admitted settings save with its account-owned block", async () => {
  let release!: (response: Response) => void;
  let signal: AbortSignal | null | undefined;
  rs.mocked(fetch).mockImplementation((_url, init) => {
    signal = init?.signal;
    return new Promise((resolve) => {
      release = resolve;
    });
  });
  const view = renderWithClient(
    <TelegramSettingsBlock settings={settings} showMessageSettings />,
  );
  selects.change.get("all")?.("none");
  await waitFor(() => expect(signal).toBeTruthy());
  view.unmount();
  expect(signal?.aborted).toBe(true);
  renderWithClient(
    <TelegramSettingsBlock settings={settings} showMessageSettings />,
  );
  await act(async () => {
    release(json({ ...settings, notify: "none" }));
  });
  expect(shown()).toContain("all");
  expect(screen.queryByText("Saved.")).toBeNull();
});
