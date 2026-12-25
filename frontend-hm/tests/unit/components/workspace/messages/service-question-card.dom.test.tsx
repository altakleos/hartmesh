import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import {
  focusManager,
  QueryClient,
  QueryClientProvider,
} from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";

import { ServiceQuestionCard } from "@/components/workspace/messages/service-question-card";
import { InstanceApiError } from "@/core/agent-instances/api";
import type { Connections } from "@/core/connections/types";
import { I18nProvider } from "@/core/i18n/context";
import { setLocaleInCookie } from "@/core/i18n/cookies";
import type { Locale } from "@/core/i18n/locale";
import type {
  ServiceChoice,
  ServiceQuestionCard as Card,
  ServiceQuestionView,
} from "@/core/messages/service-question";

import {
  exampleService,
  sampleCategories,
} from "../../../../fixtures/connection-catalogue";

const mock = rs.hoisted(() => ({
  role: "user",
  start: true,
  question: rs.fn(),
  load: rs.fn(),
}));
rs.mock("@/core/features/synth-start", () => ({
  useSynthStart: () => mock.start,
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "ana", system_role: mock.role } }),
}));
rs.mock("@/core/features/hooks", () => ({
  useBranding: () => ({
    providerName: null,
    providerLabel: null,
    supportURL: null,
  }),
}));
rs.mock("@/core/connections/api", () => ({
  loadConnections: mock.load,
  loadServiceQuestion: mock.question,
}));

const ONCE: ServiceChoice = {
  value: "ALLOW_THIS_TIME",
  label: "Allow this once",
  kind: "once",
};
const ALWAYS: ServiceChoice = {
  value: "ALWAYS_ALLOW_ACTION",
  label: "Always allow sending",
  kind: "always",
};
const LATER: ServiceChoice = {
  value: "SNOOZE",
  label: "Ask me tomorrow",
  kind: "other",
};
const DENY: ServiceChoice = {
  value: "DENY_REQUEST",
  label: "Do not send",
  kind: "decline",
};
const card: Card = {
  request_id: "q1",
  vendor: "Sample Suite",
  service_id: "sample-mail",
  scope: "personal",
};
const open = (
  patch: Partial<ServiceQuestionView> = {},
): ServiceQuestionView => ({
  request_id: "q1",
  state: "open",
  vendor: "Sample Suite",
  service_id: "sample-mail",
  scope: "personal",
  round: 1,
  administrator: false,
  outcome: null,
  title: "Send this reply?",
  message: "To: **orders@supplier.example**\n\nSubject: Delivery on Friday",
  choices: [ONCE, DENY],
  withheld: 0,
  ...patch,
});
const ended = (
  state: ServiceQuestionView["state"],
  outcome: ServiceQuestionView["outcome"] = null,
): ServiceQuestionView => ({
  request_id: "q1",
  state,
  vendor: "Sample Suite",
  service_id: "sample-mail",
  scope: "personal",
  round: 1,
  administrator: false,
  outcome,
});

function catalogue(): Connections {
  return {
    services: [exampleService("sample-mail")],
    categories: sampleCategories,
    reason: null,
    sign_in: true,
    administrator: mock.role === "admin",
    returned: null,
    return_address: null,
  };
}

/** An installation where people choose what a service may be used for. */
const choosing = (): Connections => ({
  ...catalogue(),
  services: [{ ...exampleService("sample-mail"), choices: null }],
});

function mount({
  locale = "en-US" as Locale,
  busy = false,
  onAnswer = rs.fn(async () => true) as (
    ...args: unknown[]
  ) => Promise<boolean>,
  answerable = true,
  cards = [card],
} = {}) {
  setLocaleInCookie(locale);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const tree = (isBusy: boolean) => (
    <I18nProvider initialLocale={locale} productName="Workbench">
      <QueryClientProvider client={client}>
        {cards.map((each) => (
          <ServiceQuestionCard
            key={each.request_id}
            threadId="thread-1"
            card={each}
            busy={isBusy}
            onAnswer={answerable ? onAnswer : undefined}
          />
        ))}
      </QueryClientProvider>
    </I18nProvider>
  );
  const view = render(tree(busy));
  return {
    onAnswer,
    setBusy: (next: boolean) => view.rerender(tree(next)),
  };
}

const button = (name: string) => screen.getByRole("button", { name });
const buttonNames = () =>
  screen.queryAllByRole("button").map((item) => item.textContent);

beforeEach(() => {
  mock.role = "user";
  mock.start = true;
  mock.question.mockReset();
  mock.load.mockReset();
  mock.load.mockImplementation(async () => catalogue());
});
afterEach(cleanup);

describe("ServiceQuestionCard", () => {
  it("reads the question again on request after starting offline", async () => {
    mock.question
      .mockRejectedValueOnce(new TypeError("offline"))
      .mockResolvedValue(open());
    const { onAnswer } = mount();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await screen.findByText("Send this reply?");
    expect(mock.question).toHaveBeenCalledTimes(2);
    expect(onAnswer).not.toHaveBeenCalled();
  });

  it.each([403, 404])("offers no retry for a %s response", async (status) => {
    mock.question.mockRejectedValue(
      new InstanceApiError(status, "Unavailable"),
    );
    await act(async () => {
      mount();
    });
    expect(mock.question).toHaveBeenCalledTimes(1);
    expect(document.body.textContent).toBe("");
  });

  it("explains a failed submission even after reloading mid-send", async () => {
    mock.question
      .mockResolvedValueOnce(open({ state: "sending" }))
      .mockResolvedValue(open());
    const { onAnswer } = mount();
    const choice = await screen.findByRole("button", { name: ONCE.label });
    expect(choice.hasAttribute("disabled")).toBe(true);
    const alert = await screen.findByRole("alert", {}, { timeout: 5000 });
    expect(alert.textContent).toContain("Try again.");
    expect(choice.hasAttribute("disabled")).toBe(false);
    expect(onAnswer).not.toHaveBeenCalled();
  }, 10_000);

  it("does not say that nothing was changed while an answer may have arrived", async () => {
    mock.question
      .mockResolvedValueOnce(open({ state: "sending" }))
      .mockResolvedValue(open({ answer_lost: true }));
    mount();
    const alert = await screen.findByRole("alert", {}, { timeout: 5000 });
    expect(alert.textContent).toBe(
      "It isn't known whether your answer reached Sample Mail. Check there before you try again.",
    );
    expect(button("Allow this once").hasAttribute("disabled")).toBe(false);
  }, 10_000);

  it("shows the vendor's question and its two choices", async () => {
    mock.question.mockResolvedValue(open());
    mount();
    expect(await screen.findByText("Sample Suite asks you first")).toBeTruthy();
    expect(
      screen.getByText(
        "Sample Suite wrote what follows, and your answer goes to Sample Suite.",
      ),
    ).toBeTruthy();
    expect(screen.getByText("Send this reply?")).toBeTruthy();
    await screen.findByText("orders@supplier.example");
    expect(buttonNames()).toEqual(["Allow this once", "Do not send"]);
    expect(mock.question).toHaveBeenCalledWith(
      "thread-1",
      "q1",
      expect.anything(),
    );
    expect(
      screen.getByRole("region", { name: "Sample Suite asks you first" }),
    ).toBeTruthy();
  });

  it("expands the other choices without moving keyboard focus", async () => {
    mock.question.mockResolvedValue(
      open({ choices: [DENY, ONCE, ALWAYS, LATER] }),
    );
    mount();
    const more = await screen.findByRole("button", { name: "More choices" });
    expect(buttonNames()).toEqual([
      "Allow this once",
      "Do not send",
      "More choices",
    ]);
    expect(more.getAttribute("aria-expanded")).toBe("false");
    more.focus();
    fireEvent.click(more);
    expect(more.getAttribute("aria-expanded")).toBe("true");
    expect(document.activeElement).toBe(more);
    expect(buttonNames()).toEqual([
      "Allow this once",
      "Do not send",
      "More choices",
      "Always allow sending",
      "Ask me tomorrow",
    ]);
    const region = document.getElementById(more.getAttribute("aria-controls")!);
    expect(region?.textContent).toContain("Always allow sending");
  });

  it("puts every choice in front when none names allow or deny", async () => {
    const red = { value: "RED", label: "Red folder", kind: "other" } as const;
    const blue = {
      value: "BLUE",
      label: "Blue folder",
      kind: "other",
    } as const;
    const green = {
      value: "GREEN",
      label: "Green folder",
      kind: "other",
    } as const;
    mock.question.mockResolvedValue(open({ choices: [red, blue, green] }));
    mount();
    await screen.findByText("Red folder");
    expect(buttonNames()).toEqual([
      "Red folder",
      "Blue folder",
      "Green folder",
    ]);
  });

  it("sends the pressed value and says One moment… on it while the others wait", async () => {
    mock.question.mockResolvedValue(open());
    let finish: (sent: boolean) => void = () => undefined;
    const onAnswer = rs.fn(
      () => new Promise<boolean>((resolve) => (finish = resolve)),
    );
    mount({ onAnswer });
    fireEvent.click(await screen.findByRole("button", { name: "Do not send" }));
    expect(onAnswer).toHaveBeenCalledTimes(1);
    const [request, response] = onAnswer.mock.calls[0] as unknown as [
      { source: string; request_id: string },
      { option_id: string; value: string; response_kind: string },
    ];
    expect(request.source).toBe("service_question");
    expect(response).toMatchObject({
      request_id: "q1",
      response_kind: "option",
      option_id: "DENY_REQUEST",
      value: "DENY_REQUEST",
    });
    expect(button("One moment…").hasAttribute("disabled")).toBe(true);
    expect(button("Allow this once").hasAttribute("disabled")).toBe(true);
    mock.question.mockResolvedValue(open({ state: "sending" }));
    await act(async () => finish(true));
    expect(button("One moment…")).toBeTruthy();
  });

  it("keeps a pending secondary action in view until a refusal permits retry", async () => {
    mock.question.mockResolvedValue(open({ choices: [ONCE, DENY, ALWAYS] }));
    let finish: (sent: boolean) => void = () => undefined;
    const onAnswer = rs.fn(
      () => new Promise<boolean>((resolve) => (finish = resolve)),
    );
    mount({ onAnswer });
    const more = await screen.findByRole("button", { name: "More choices" });
    fireEvent.click(more);
    for (const attempt of [1, 2]) {
      fireEvent.click(button("Always allow sending"));
      expect(onAnswer).toHaveBeenCalledTimes(attempt);
      expect(more.hasAttribute("disabled")).toBe(true);
      fireEvent.click(more);
      expect(more.getAttribute("aria-expanded")).toBe("true");
      expect(button("One moment…").hasAttribute("disabled")).toBe(true);
      await act(async () => finish(false));
      await screen.findByRole("alert");
      expect(more.hasAttribute("disabled")).toBe(false);
      expect(button("Always allow sending").hasAttribute("disabled")).toBe(
        false,
      );
    }
  });

  it("reports a refusal and offers another try", async () => {
    mock.question.mockResolvedValue(open());
    const onAnswer = rs.fn(async () => false);
    mount({ onAnswer });
    fireEvent.click(
      await screen.findByRole("button", { name: "Allow this once" }),
    );
    expect(
      await screen.findByText(
        "That did not work, and nothing was changed. Try again.",
      ),
    ).toBeTruthy();
    expect(button("Allow this once").hasAttribute("disabled")).toBe(false);
    expect(button("Do not send").hasAttribute("disabled")).toBe(false);
    await waitFor(() => expect(mock.question).toHaveBeenCalledTimes(2));
  });

  it("keeps the question available when a failed send cannot refresh it", async () => {
    mock.question
      .mockResolvedValueOnce(open())
      .mockRejectedValue(new TypeError("offline"));
    mount({ onAnswer: async () => false });
    const choice = await screen.findByRole("button", { name: "Do not send" });
    choice.focus();
    fireEvent.click(choice);
    await screen.findByRole("alert");
    await waitFor(() => expect(mock.question).toHaveBeenCalledTimes(2));
    expect(button("Do not send").hasAttribute("disabled")).toBe(false);
    expect(document.activeElement).toBe(choice);
  });

  it("does not retain a question after the caller loses access", async () => {
    mock.question
      .mockResolvedValueOnce(open())
      .mockRejectedValue(new InstanceApiError(403, "Forbidden"));
    const { setBusy } = mount({ busy: true });
    await screen.findByText("Send this reply?");
    setBusy(false);
    await waitFor(() =>
      expect(screen.queryByText("Send this reply?")).toBeNull(),
    );
  });

  it("drops administrator choices as soon as the role changes", async () => {
    mock.role = "admin";
    mock.question
      .mockResolvedValueOnce(
        open({
          scope: "company",
          administrator: true,
          choices: [ONCE, ALWAYS, DENY],
        }),
      )
      .mockResolvedValue(open({ scope: "company", withheld: 1 }));
    const { setBusy } = mount();
    fireEvent.click(
      await screen.findByRole("button", { name: "More choices" }),
    );
    expect(button("Always allow sending")).toBeTruthy();
    mock.role = "user";
    setBusy(false);
    expect(screen.queryByText("Always allow sending")).toBeNull();
    await screen.findByText(/Only an administrator can allow it always/);
  });

  it("says the answer did not go through when the answering run reopens the question", async () => {
    mock.question.mockResolvedValue(open());
    const { setBusy } = mount();
    fireEvent.click(
      await screen.findByRole("button", { name: "Allow this once" }),
    );
    mock.question.mockResolvedValue(open({ state: "sending" }));
    setBusy(true);
    await waitFor(() => expect(button("One moment…")).toBeTruthy());
    mock.question.mockResolvedValue(open());
    setBusy(false);
    expect(
      await screen.findByText(
        "That did not work, and nothing was changed. Try again.",
      ),
    ).toBeTruthy();
    expect(button("Allow this once").hasAttribute("disabled")).toBe(false);
  });

  it("shows the outcome once the answering run ends", async () => {
    mock.question.mockResolvedValue(open());
    const { setBusy } = mount();
    fireEvent.click(
      await screen.findByRole("button", { name: "Allow this once" }),
    );
    setBusy(true);
    mock.question.mockResolvedValue(
      ended("answered", { kind: "once", label: ONCE.label }),
    );
    setBusy(false);
    expect(await screen.findByText("You allowed it this once.")).toBeTruthy();
    expect(screen.queryAllByRole("button")).toHaveLength(0);
    expect(screen.queryByText("Send this reply?")).toBeNull();
  });

  const lines: [ServiceQuestionView, string][] = [
    [
      ended("answered", { kind: "once", label: ONCE.label }),
      "You allowed it this once.",
    ],
    [
      ended("answered", { kind: "always", label: ALWAYS.label }),
      "You allowed it, and chose “Always allow sending”. Sample Suite will not ask you again for it.",
    ],
    [
      ended("answered", { kind: "decline", label: DENY.label }),
      "You did not allow it, so nothing was done.",
    ],
    [
      ended("answered", { kind: "other", label: LATER.label }),
      "You chose “Ask me tomorrow”.",
    ],
    [
      ended("expired"),
      "Sample Suite's question expired, so nothing was done. Ask again if you still want it.",
    ],
    [ended("not_answered"), "You did not allow it, so nothing was done."],
    [
      ended("not_done"),
      "That did not work, and nothing was changed. Try again.",
    ],
  ];
  it("says which choice of the person ended it, and for which synth", async () => {
    const kept = {
      ...ended("held_back"),
      held_back: {
        synth: "Garden help",
        choice: { en: "Limited", zh: "受限" },
      },
    };
    mock.question.mockResolvedValue(kept);
    mount();
    expect(
      await screen.findByText(
        /^Your .+ was not used for one step: it was set to “Limited” for Garden help\.$/,
      ),
    ).toBeTruthy();
    expect(screen.queryAllByRole("button")).toHaveLength(0);
  });

  it.each([
    [
      null,
      /^The company's .+ was not used for one step: it was set to “Limited”\.$/,
    ],
    [
      "Garden help",
      /^The company's .+ was not used for one step: it was set to “Limited” for Garden help\.$/,
    ],
  ])(
    "says that a choice for the company's account ended it, for synth %s",
    async (synth, line) => {
      mock.question.mockResolvedValue({
        ...ended("held_back"),
        scope: "company",
        held_back: { synth, choice: { en: "Limited", zh: "受限" } },
      });
      mount();
      expect(await screen.findByText(line)).toBeTruthy();
      expect(screen.queryAllByRole("button")).toHaveLength(0);
    },
  );

  describe("a card that changes without this page doing anything", () => {
    const over = () => ({
      ...ended("held_back"),
      held_back: {
        synth: "Garden help",
        choice: { en: "Limited", zh: "受限" },
      },
    });
    const refused = () => new InstanceApiError(404, "Not found");

    beforeEach(() => {
      rs.useFakeTimers({ shouldAdvanceTime: true });
      mock.load.mockResolvedValue(choosing());
    });
    afterEach(() => {
      rs.useRealTimers();
    });

    async function changed(name: string, next: () => unknown) {
      const all = { choices: [ONCE, ALWAYS, LATER, DENY] };
      mock.question.mockResolvedValue(open(all));
      mount();
      const button = await screen.findByRole("button", { name });
      const conversation = document.body.firstElementChild!;
      conversation.setAttribute("role", "region");
      conversation.setAttribute("aria-label", "Conversation");
      conversation.setAttribute("tabindex", "0");
      button.focus();
      expect(document.activeElement).toBe(button);
      const after = next();
      if (after instanceof Error) mock.question.mockRejectedValue(after);
      else mock.question.mockResolvedValue(after as ServiceQuestionView);
      await act(() => rs.advanceTimersByTimeAsync(11_100));
      return button;
    }

    it.each([
      ["Allow this once", "ended", over],
      ["More choices", "ended", over],
      [
        "Allow this once",
        "being answered elsewhere",
        () => open({ state: "sending", choices: [ONCE, ALWAYS, LATER, DENY] }),
      ],
    ])("moves the focus from %s to its title when it is %s", async (...row) => {
      await changed(row[0], row[2]);
      expect(document.activeElement).toBe(
        screen.getByRole("heading", { name: /asks you first/ }),
      );
    });

    it("leaves the focus where the person has gone since", async () => {
      const elsewhere = document.createElement("button");
      document.body.append(elsewhere);
      mock.question.mockResolvedValue(open());
      mount();
      await screen.findByText("Allow this once");
      elsewhere.focus();
      mock.question.mockResolvedValue(over());
      await act(() => rs.advanceTimersByTimeAsync(11_100));
      await screen.findByText(/was not used for one step/);
      expect(document.activeElement).toBe(elsewhere);
      elsewhere.remove();
    });

    it("keeps the focus on a button that stays", async () => {
      const button = await changed("Allow this once", () => open());
      expect(document.activeElement).toBe(button);
    });

    it("hands the focus to the conversation when the card is gone", async () => {
      const button = await changed("Allow this once", refused);
      expect(button.isConnected).toBe(false);
      expect(document.activeElement).toBe(
        screen.getByRole("region", { name: "Conversation" }),
      );
    });
  });

  it.each([
    [
      "a choice ended the question",
      { synth: "Garden help", choice: { en: "Limited", zh: "受限" } },
    ],
    ["no choice is named", undefined],
  ])("says that an answer may have arrived when %s", async (_, held_back) => {
    mock.question.mockResolvedValue({ ...ended("unknown"), held_back });
    mount();
    expect(
      await screen.findByText(
        /^It isn't known whether your answer reached .+\. Check there before you try again\.$/,
      ),
    ).toBeTruthy();
    expect(screen.queryByText(/was not used/)).toBeNull();
    expect(screen.queryAllByRole("button")).toHaveLength(0);
  });

  it.each([
    [
      "en-US",
      "Sample Mail did not give a result Workbench could use. Check the service before trying again.",
    ],
    [
      "zh-CN",
      "Sample Mail 没有返回 Workbench 可用的结果。请先检查该服务，再重试。",
    ],
  ] as const)(
    "says what it said until the new beginning is open: %s",
    async (locale, sentence) => {
      mock.start = false;
      for (const view of [ended("unknown"), open({ answer_lost: true })]) {
        mock.question.mockResolvedValue(view);
        // The Chinese words load on first use, so the first render suspends.
        await act(async () => {
          mount({ locale });
        });
        expect(
          await screen.findByText(sentence, undefined, { timeout: 10_000 }),
        ).toBeTruthy();
        cleanup();
      }
    },
  );

  it("goes on asking while an answer from another device is on its way", async () => {
    rs.useFakeTimers({ shouldAdvanceTime: true });
    try {
      mock.question.mockResolvedValue({ ...open(), state: "sending" });
      mount();
      await screen.findByText("Allow this once");
      mock.question.mockResolvedValue(
        ended("answered", { kind: "once", label: "Allow this once" }),
      );
      await act(() => rs.advanceTimersByTimeAsync(2_000));
      expect(await screen.findByText("You allowed it this once.")).toBeTruthy();
    } finally {
      rs.useRealTimers();
    }
  });

  it.each([
    ["personal", "Garden help"],
    ["company", null],
  ])(
    "asks again on an open page, so a choice saved elsewhere takes the buttons away: %s",
    async (scope, synth) => {
      rs.useFakeTimers({ shouldAdvanceTime: true });
      mock.load.mockResolvedValue(choosing());
      try {
        mock.question.mockResolvedValue(open({ scope }));
        mount();
        await screen.findByText("Allow this once");
        mock.question.mockResolvedValue({
          ...ended("held_back"),
          scope,
          held_back: {
            synth,
            choice: { en: "Limited", zh: "受限" },
          },
        });
        await act(() => rs.advanceTimersByTimeAsync(11_100));
        await screen.findByText(/it was set to “Limited”/);
        expect(screen.queryAllByRole("button")).toHaveLength(0);
      } finally {
        rs.useRealTimers();
      }
    },
  );

  describe("how often a page asks", () => {
    beforeEach(() => {
      rs.useFakeTimers({ shouldAdvanceTime: true });
      mock.load.mockResolvedValue(choosing());
    });
    afterEach(() => {
      focusManager.setFocused(undefined);
      rs.useRealTimers();
    });

    async function openCards(count: number, scope: string) {
      mock.question.mockImplementation(async (_thread, id: string) =>
        open({ request_id: id, scope }),
      );
      const page = mount({
        cards: Array.from({ length: count }, (_, at) => ({
          ...card,
          request_id: `q${at}`,
        })),
      });
      expect(await screen.findAllByText("Allow this once")).toHaveLength(count);
      await act(() => rs.advanceTimersByTimeAsync(0));
      mock.question.mockClear();
      return page;
    }
    const wait = (ms: number) => act(() => rs.advanceTimersByTimeAsync(ms));
    const asked = () => mock.question.mock.calls.length;

    it.each(["personal", "company"])(
      "asks for each of twenty open cards once a minute: %s",
      async (scope) => {
        await openCards(20, scope);
        await wait(61_000);
        const ids = mock.question.mock.calls.map(([, id]) => id as string);
        expect(new Set(ids).size).toBe(20);
        expect(asked()).toBeLessThanOrEqual(25);
        mock.question.mockClear();
        await wait(300_000);
        expect(asked()).toBeGreaterThanOrEqual(95);
        expect(asked()).toBeLessThanOrEqual(105);
      },
    );

    it("lets three open cards share one question every ten seconds", async () => {
      await openCards(3, "company");
      await wait(300_000);
      expect(asked()).toBeGreaterThanOrEqual(27);
      expect(asked()).toBeLessThanOrEqual(33);
    });

    it.each(["personal", "company"])(
      "leaves open cards alone where nobody chooses yet: %s",
      async (scope) => {
        mock.load.mockResolvedValue(catalogue());
        await openCards(2, scope);
        await wait(120_000);
        focusManager.setFocused(false);
        focusManager.setFocused(true);
        await wait(3_000);
        expect(asked()).toBe(0);
      },
    );

    it("spreads what is overdue when the tab comes back", async () => {
      await openCards(20, "company");
      focusManager.setFocused(false);
      await wait(120_000);
      expect(asked()).toBe(0);
      focusManager.setFocused(true);
      await wait(50);
      expect(asked()).toBe(1);
      await wait(950);
      expect(asked()).toBeGreaterThanOrEqual(8);
      expect(asked()).toBeLessThanOrEqual(12);
      await wait(1_000);
      expect(asked()).toBe(20);
    });

    it("asks as often while the page renders all the time", async () => {
      const page = await openCards(1, "company");
      for (let step = 0; step < 600; step += 1) {
        page.setBusy(false);
        await wait(200);
      }
      expect(asked()).toBeGreaterThanOrEqual(11);
      expect(asked()).toBeLessThanOrEqual(13);
    });

    it("does not let cards that arrived together ask together", async () => {
      await openCards(20, "company");
      for (let second = 0; second < 180; second += 1) {
        mock.question.mockClear();
        await wait(1_000);
        expect(asked()).toBeLessThanOrEqual(2);
      }
    });

    it("leaves a refused card alone, also when the tab comes back", async () => {
      await openCards(1, "company");
      mock.question.mockRejectedValue(new InstanceApiError(404, "Not found"));
      await wait(11_100);
      expect(asked()).toBe(1);
      focusManager.setFocused(false);
      await wait(120_000);
      focusManager.setFocused(true);
      await wait(3_000);
      expect(asked()).toBe(1);
    });

    it("does not ask again for a card that is not overdue", async () => {
      await openCards(1, "company");
      focusManager.setFocused(false);
      await wait(3_000);
      focusManager.setFocused(true);
      await wait(3_000);
      expect(asked()).toBe(0);
    });
  });

  for (const [view, line] of lines) {
    it(`closes with “${line}” for ${view.state} ${view.outcome?.kind ?? ""}`, async () => {
      mock.question.mockResolvedValue(view);
      mount();
      expect(await screen.findByText(line)).toBeTruthy();
      expect(screen.queryAllByRole("button")).toHaveLength(0);
    });
  }

  it("disables every choice while an answer is already on its way", async () => {
    mock.question.mockResolvedValue(open({ state: "sending" }));
    mount();
    await screen.findByText("Allow this once");
    expect(button("Allow this once").hasAttribute("disabled")).toBe(true);
    expect(button("Do not send").hasAttribute("disabled")).toBe(true);
  });

  it("disables the choices while the conversation is busy or cannot send", async () => {
    mock.question.mockResolvedValue(open());
    const { setBusy } = mount({ busy: true });
    await screen.findByText("Allow this once");
    expect(button("Allow this once").hasAttribute("disabled")).toBe(true);
    setBusy(false);
    expect(button("Allow this once").hasAttribute("disabled")).toBe(false);
    cleanup();
    mount({ answerable: false });
    await screen.findByText("Allow this once");
    expect(button("Allow this once").hasAttribute("disabled")).toBe(true);
  });

  for (const [locale, line] of [
    ["en-US", "Waiting for Ana to answer Sample Suite's question."],
    ["zh-CN", "正在等待 Ana 回答 Sample Suite 的问题。"],
  ] as const) {
    it(`shows only a waiting line to a second reader until answered in ${locale}`, async () => {
      mock.question.mockResolvedValue({
        state: "waiting",
        vendor: "Sample Suite",
        waiting_for: "Ana",
      });
      await act(async () => {
        mount({ locale });
      });
      await screen.findByText(line, undefined, { timeout: 10_000 });
      expect(screen.queryByText(/asks you first/)).toBeNull();
      expect(screen.queryAllByRole("button")).toHaveLength(0);
      expect(document.body.textContent).toBe(line);
      mock.question.mockResolvedValue({ state: "ended" });
      await waitFor(() => expect(document.body.textContent).toBe(""), {
        timeout: 4000,
      });
    }, 20_000);
  }

  it("tells a member of a company connection that only an administrator allows always", async () => {
    mock.question.mockResolvedValue(
      open({ scope: "company", choices: [ONCE, DENY], withheld: 1 }),
    );
    mount();
    expect(
      await screen.findByText(
        "This is the company's Sample Mail, which everyone's chats use. Only an administrator can allow it always.",
      ),
    ).toBeTruthy();
  });

  it("tells an administrator what always means on a company connection", async () => {
    mock.role = "admin";
    mock.question.mockResolvedValue(
      open({
        scope: "company",
        administrator: true,
        choices: [ONCE, ALWAYS, DENY],
      }),
    );
    mount();
    expect(
      await screen.findByText(
        "This is the company's Sample Mail, which everyone's chats use. If you always allow it, Sample Suite stops asking anyone whose chat uses it.",
      ),
    ).toBeTruthy();
  });

  it("says nothing about always where the company's service offers none", async () => {
    mock.question.mockResolvedValue(open({ scope: "company" }));
    mount();
    await screen.findByText("Allow this once");
    expect(screen.queryByText(/This is the company's/)).toBeNull();
  });

  it("speaks Chinese", async () => {
    mock.question.mockResolvedValue(open({ choices: [DENY, ONCE, ALWAYS] }));
    // The Chinese words load on first use, so the first render suspends.
    await act(async () => {
      mount({ locale: "zh-CN" });
    });
    expect(
      await screen.findByText("Sample Suite 请你先确认", undefined, {
        timeout: 10_000,
      }),
    ).toBeTruthy();
    expect(
      screen.getByText(
        "以下内容由 Sample Suite 提供，你的回答将发送给 Sample Suite。",
      ),
    ).toBeTruthy();
    expect(button("更多选项")).toBeTruthy();
    cleanup();
    mock.question.mockResolvedValue(
      ended("answered", { kind: "always", label: ALWAYS.label }),
    );
    mount({ locale: "zh-CN" });
    expect(
      await screen.findByText(
        "你已允许，并选择了“Always allow sending”。Sample Suite 不会再为此询问你。",
        undefined,
        { timeout: 10_000 },
      ),
    ).toBeTruthy();
  }, 30_000);

  it("keeps the service's HTML inert", async () => {
    mock.question.mockResolvedValue(
      open({ message: "Hello <img src=x onerror=alert(1)> <b>there</b>" }),
    );
    mount();
    const text = await screen.findByText(/Hello/);
    const box = text.closest(".theme-message")!;
    expect(box.querySelector("img, b")).toBeNull();
    expect(box.textContent).toContain("<b>there</b>");
  });

  it("shows an email address once", async () => {
    mock.question.mockResolvedValue(open());
    mount();
    const address = await screen.findByText(/orders@supplier\.example/);
    expect(address.closest("section")?.textContent).not.toContain("mailto:");
  });
});
