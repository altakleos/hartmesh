import {
  afterEach,
  beforeEach,
  describe,
  expect,
  rs,
  test,
} from "@rstest/core";
import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { useState } from "react";

import type { KeptOptions } from "@/components/workspace/chats/chat-options";
import { ComposerOptions } from "@/components/workspace/chats/composer-options";
import { chatOptionsEn } from "@/core/i18n/locales/chat-options-en";
import { chatOptionsZh } from "@/core/i18n/locales/chat-options-zh";
import { NOTHING, choiceContext } from "@/core/models/chat-choice";
import type { Choice } from "@/core/models/chat-choice-api";
import { shownModel } from "@/core/models/pick";
import type { ChatChoice } from "@/core/models/use-chat-choice";
import { companiesSentence } from "@/core/models/where-text-goes";
import { resolveChatMode } from "@/core/threads/run-context";

import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const usual = {
  name: "usual",
  display_name: "Usual",
  default: true,
  supports_thinking: true,
  good_for: "most_work" as const,
};
const large = {
  name: "large",
  display_name: "Large",
  supports_thinking: true,
  good_for: "harder_work" as const,
};
const plain = { name: "plain", display_name: "Plain" };
const ALL = [usual, large, plain];

const company = (name: string | null, kind = "company", more = {}) => ({
  kind,
  name,
  ...more,
});
let companies: ReturnType<typeof company>[] | null = [];
const asked: string[] = [];
const retry = rs.fn();

beforeEach(() => {
  companies = [company("Birch Example"), company("Cedar Example")];
  asked.length = 0;
  retry.mockReset();
  rs.stubGlobal(
    "fetch",
    rs.fn(async (input: Request | string) => {
      const url = typeof input === "string" ? input : input.url;
      if (url.includes("where-text-goes")) asked.push(url);
      return companies
        ? Response.json({ companies })
        : Response.json({ detail: "no" }, { status: 500 });
    }),
  );
});
afterEach(() => {
  cleanSynth();
  rs.useRealTimers();
  rs.unstubAllGlobals();
});

function Options({
  first = NOTHING,
  startsWith = NOTHING,
  models = ALL,
  agent = null,
  unsaved = null,
  newChatsState = "known",
  isLoading = false,
  isUnread = false,
  admin = false,
}: {
  first?: Choice;
  startsWith?: Choice | null;
  models?: typeof ALL;
  agent?: KeptOptions["agent"];
  unsaved?: ChatChoice["unsaved"];
  newChatsState?: ChatChoice["newChatsState"];
  isLoading?: boolean;
  isUnread?: boolean;
  admin?: boolean;
}) {
  const [choice, setChoice] = useState(first);
  const [newChats, setNewChats] = useState(startsWith);
  const choose = (change: Partial<Choice>) =>
    setChoice((now) => ({ ...now, ...change }));
  const selected =
    isLoading || isUnread
      ? undefined
      : shownModel(models, choice.model_name ?? undefined, agent?.model);
  return (
    <ComposerOptions
      selectedMode={resolveChatMode(
        choice.mode ?? "pro",
        selected as { supports_thinking?: boolean } | undefined,
      )}
      selectedModel={selected}
      models={models}
      onMode={(mode) => choose({ mode: mode === "pro" ? null : mode })}
      onModel={(name) =>
        choose({ model_name: name === "usual" && !agent ? null : name })
      }
      admin={admin}
      minimumEffort
      polishDisabled={false}
      canUndoPolish={false}
      onPolish={() => undefined}
      onUndoPolish={() => undefined}
      kept={{
        agent,
        chatChoice: {
          isLoading,
          isUnread,
          choice,
          context: choiceContext(choice),
          newChats: agent ? null : newChats,
          newChatsState,
          unsaved,
          choose,
          setNewChats,
          retry,
          admitted: () => undefined,
        },
      }}
    />
  );
}

const button = () => screen.getByTestId("composer-options");
const open = () => fireEvent.click(button());
const list = () => screen.getByRole("combobox", { name: "Model" });
const take = (value: string) => fireEvent.change(list(), { target: { value } });
const tick = () =>
  screen.queryByRole<HTMLInputElement>("checkbox", {
    name: "Use for new chats, too",
  });

describe("the button", () => {
  test("always names the model, and another thinking time under it", () => {
    renderSynth(<Options />);
    expect(button().textContent).toBe("Usual");
    expect(button().getAttribute("aria-label")).toBe(
      "Options for this chat. Thinking: Normal. Model: Usual",
    );
    open();
    expect(
      screen.getByRole("dialog", { name: "Options for this chat" }),
    ).toBeDefined();
    fireEvent.click(screen.getByRole("radio", { name: /^Thorough/ }));
    take("large");
    expect(button().textContent).toBe("LargeThorough");
    expect(button().getAttribute("aria-label")).toBe(
      "Options for this chat. Thinking: Thorough. Model: Large",
    );
    take("plain");
    // It thinks one way: no thinking time is named, though "Thorough" is kept.
    expect(button().textContent).toBe("Plain");
    expect(button().getAttribute("aria-label")).toBe(
      "Options for this chat. Model: Plain",
    );
    take("large");
    expect(button().textContent).toBe("LargeThorough");
  });

  test("has its sign alone until the choice is known", () => {
    renderSynth(<Options isLoading />);
    expect(button().textContent).toBe("");
    expect(button().getAttribute("aria-label")).toBe("Options for this chat");
  });

  test("names a single model, whose window has no list", () => {
    renderSynth(<Options models={[usual]} />);
    expect(button().textContent).toBe("Usual");
    open();
    expect(screen.queryByRole("combobox")).toBeNull();
  });

  test("in Chinese", async () => {
    await act(async () => {
      renderSynth(
        <Options first={{ model_name: "large", mode: "ultra" }} />,
        "zh-CN",
      );
    });
    expect(
      (await screen.findByTestId("composer-options")).getAttribute(
        "aria-label",
      ),
    ).toBe("此对话的选项。思考时间：深入。模型：Large");
  });
});

describe("the list", () => {
  const headings = () =>
    screen
      .queryAllByRole("group")
      .filter((group) => group.tagName === "OPTGROUP")
      .map((group) => [
        group.getAttribute("label"),
        ...[...group.querySelectorAll("option")].map((row) => row.textContent),
      ]);

  test("has the headings in the server's order", () => {
    renderSynth(<Options />);
    open();
    expect(headings()).toEqual([
      ["For most work", "Usual · Default"],
      ["If an answer isn't good enough", "Large"],
      ["Others", "Plain"],
    ]);
  });

  test("has no heading over one group, also of a heading this page doesn't know", () => {
    const odd = { ...large, good_for: "pictures" as never };
    renderSynth(<Options models={[odd, plain] as never} />);
    open();
    expect(headings()).toEqual([]);
    expect(screen.getAllByRole("option")).toHaveLength(2);
  });
});

describe("how long it holds", () => {
  test("nothing is said while nothing differs", () => {
    renderSynth(<Options />);
    open();
    expect(screen.queryByText(/holds for this chat/)).toBeNull();
    expect(tick()).toBeNull();
  });

  test("the tick takes this chat over for new ones, and another choice takes it away", () => {
    renderSynth(<Options />);
    open();
    take("large");
    const line = screen.getByText(
      'This holds for this chat. A new chat starts with Usual and "Normal".',
    );
    expect(line.getAttribute("aria-live")).toBe("polite");
    expect(tick()!.checked).toBe(false);
    fireEvent.click(tick()!);
    expect(tick()!.checked).toBe(true);
    // The same element, so the change is announced.
    expect(line.textContent).toBe("New chats start like this, too.");
    fireEvent.click(screen.getByRole("radio", { name: /^Quick/ }));
    expect(tick()!.checked).toBe(false);
    expect(line.textContent).toBe(
      'This holds for this chat. A new chat starts with Large and "Normal".',
    );
    take("usual");
    fireEvent.click(screen.getByRole("radio", { name: /^Normal/ }));
    // The chat is as without a choice; new ones are not.
    expect(tick()!.checked).toBe(false);
    fireEvent.click(tick()!);
    expect(tick()).toBeNull();
    expect(line.textContent).toBe("");
  });

  test("the checkbox describes the current choice on focus and uses only the live line for changes", () => {
    renderSynth(<Options />);
    open();
    take("large");
    const line = screen.getByText(/holds for this chat/);
    const box = tick()!;
    box.focus();
    expect(box.getAttribute("aria-describedby")).toBe(line.id);
    for (const checked of [true, false]) {
      fireEvent.click(box);
      expect(document.activeElement).toBe(box);
      expect(box.checked).toBe(checked);
      expect(line.getAttribute("aria-live")).toBe("polite");
      expect(line.textContent).toContain(
        checked ? "New chats start" : "holds for this chat",
      );
      expect(box.hasAttribute("aria-describedby")).toBe(false);
      act(() => list().focus());
      box.focus();
      expect(box.getAttribute("aria-describedby")).toBe(line.id);
    }
    act(() => list().focus());
    take("plain");
    expect(line.getAttribute("aria-live")).toBe("polite");
    expect(box.getAttribute("aria-describedby")).toBe(line.id);
  });

  test("a click without focus leaves the new description ready for focus", () => {
    renderSynth(<Options />);
    open();
    take("large");
    const box = tick()!;
    list().focus();
    fireEvent.click(box);
    expect(document.activeElement).not.toBe(box);
    box.focus();
    expect(box.getAttribute("aria-describedby")).toBe(
      screen.getByText(/New chats start like this/).id,
    );
  });

  test("the checkbox describes the line when it comes back after a change", () => {
    renderSynth(<Options startsWith={{ model_name: "large", mode: null }} />);
    open();
    const box = tick()!;
    box.focus();
    fireEvent.click(box);
    expect(tick()).toBeNull();
    take("large");
    expect(tick()!.getAttribute("aria-describedby")).toBe(
      screen.getByText(/holds for this chat/).id,
    );
  });

  test("taking the tick away empties the setting", () => {
    const large = { model_name: "large", mode: null };
    renderSynth(<Options first={large} startsWith={large} />);
    open();
    expect(tick()!.checked).toBe(true);
    fireEvent.click(tick()!);
    expect(tick()!.checked).toBe(false);
    expect(screen.getByText(/starts with Usual and "Normal"/)).toBeDefined();
  });

  test("no thinking times are shown for a model without them", () => {
    renderSynth(
      <Options startsWith={{ model_name: "plain", mode: "ultra" }} />,
    );
    open();
    expect(
      screen.getByText(
        "This holds for this chat. A new chat starts with Plain.",
      ),
    ).toBeDefined();
  });

  test("a model that is gone is what answers for it, and says nothing", () => {
    const gone = { model_name: "gone", mode: null };
    renderSynth(<Options first={gone} startsWith={gone} />);
    open();
    expect(tick()).toBeNull();
  });

  test("with an agent that has its own model the line names it, without a tick", () => {
    renderSynth(<Options agent={{ name: "Plants", model: "large" }} />);
    open();
    expect(screen.queryByText(/holds for this chat/)).toBeNull();
    take("usual");
    expect(
      screen.getByText(
        'This holds for this chat. A new chat with Plants starts with Large and "Normal".',
      ),
    ).toBeDefined();
    expect(tick()).toBeNull();
  });

  test("while it isn't known how new chats start, nothing is claimed", () => {
    renderSynth(
      <Options first={{ model_name: "large", mode: null }} startsWith={null} />,
    );
    open();
    expect(screen.queryByText(/new chat/i)).toBeNull();
    expect(tick()).toBeNull();
  });
});

describe("saving", () => {
  test("a choice that isn't saved is said, with a way to try again", () => {
    renderSynth(<Options unsaved="failed" />);
    open();
    expect(screen.getByRole("status").textContent).toContain(
      "Not saved. Your next message still goes with this choice.",
    );
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalledTimes(1);
  });

  test("a choice that can't be loaded is said, and nothing can be set beside it", () => {
    renderSynth(
      <Options
        isUnread
        admin
        startsWith={{ model_name: "large", mode: null }}
      />,
    );
    expect(button().textContent).toBe("");
    expect(button().getAttribute("aria-label")).toBe("Options for this chat");
    open();
    expect(screen.getByRole("status").textContent).toContain(
      "The options could not be loaded. Your next message goes with the saved ones.",
    );
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(screen.queryByRole("radio")).toBeNull();
    expect(tick()).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalledTimes(1);
  });

  test("a tick that isn't saved promises nothing about new chats", () => {
    const large: Choice = { model_name: "large", mode: null };
    renderSynth(
      <Options
        first={large}
        startsWith={large}
        unsaved="failed"
        newChatsState="failed"
      />,
    );
    open();
    expect(screen.queryByText(/new chats start/i)).toBeNull();
    expect(tick()?.checked).toBe(true);
    expect(screen.getByRole("status").textContent).toContain("Not saved.");
  });

  test("a failure of the initial values alone has its own message", () => {
    renderSynth(
      <Options
        first={{ model_name: "large", mode: null }}
        startsWith={null}
        newChatsState="unread"
      />,
    );
    open();
    expect(tick()).toBeNull();
    expect(screen.getByRole("status").textContent).toContain(
      "What new chats start with could not be loaded.",
    );
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalledTimes(1);
  });

  test("a save is mentioned only once it takes long", () => {
    rs.useFakeTimers();
    renderSynth(<Options unsaved="saving" />);
    open();
    expect(screen.getByRole("status").textContent).toBe("");
    act(() => {
      rs.advanceTimersByTime(2100);
    });
    expect(screen.getByRole("status").textContent).toBe("Still saving.");
  });
});

describe("the companies", () => {
  test("stand there whichever model is chosen, read again at each opening", async () => {
    renderSynth(<Options />);
    expect(asked).toEqual([]);
    open();
    const sentence =
      "Whichever model you choose, what you write can go to Birch Example and Cedar Example.";
    expect(await screen.findByText(sentence)).toBeDefined();
    take("large");
    expect(screen.getByText(sentence)).toBeDefined();
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    companies = [company("Birch Example")];
    open();
    expect(
      await screen.findByText("What you write goes to Birch Example."),
    ).toBeDefined();
    expect(asked.map((url) => new URL(url, "http://here.test").search)).toEqual(
      ["?language=en-US", "?language=en-US"],
    );
  });

  test("are not guessed when they can't be loaded", async () => {
    companies = null;
    renderSynth(<Options />);
    open();
    await waitFor(
      () => expect(screen.getByText(/could not be loaded/)).toBeDefined(),
      { timeout: 4000 },
    );
    expect(screen.queryByText(/isn't known/)).toBeNull();
  });

  const many = (count: number) =>
    Array.from({ length: count }, (_, place) => company(`C${place + 1}`));
  const provider = company(null, "company", { is_your_provider: true });
  test.each([
    [
      "one",
      [company("Birch")],
      "What you write goes to Birch.",
      "你写的内容会发送给 Birch。",
    ],
    [
      "one, reached in two ways",
      [company("Birch"), company("Birch")],
      "What you write goes to Birch.",
      "你写的内容会发送给 Birch。",
    ],
    [
      "one and somebody nobody knows",
      [company("Birch"), company(null, "unknown_onward")],
      "Whichever model you choose, what you write can go to Birch, and to others that aren't known.",
      "无论选择哪个模型，你写的内容都可能发送给 Birch，以及其他尚不清楚的公司。",
    ],
    [
      "none known",
      [company(null, "unknown"), company(null, "memory")],
      "It isn't known which companies get what you write.",
      "尚不清楚哪些公司会收到你写的内容。",
    ],
    [
      "nothing at all",
      [],
      "It isn't known which companies get what you write.",
      "尚不清楚哪些公司会收到你写的内容。",
    ],
    [
      "the provider and an added address, for a colleague",
      [provider, company(null, "address")],
      "Whichever model you choose, what you write can go to the IT company that runs your company's server and an address your administrator added.",
      "无论选择哪个模型，你写的内容都可能发送给运行你公司服务器的 IT 公司 和管理员添加的一个地址。",
    ],
    [
      "six",
      many(6),
      "Whichever model you choose, what you write can go to C1, C2, C3, C4, C5 and C6.",
      "无论选择哪个模型，你写的内容都可能发送给 C1、C2、C3、C4、C5 和 C6。",
    ],
    [
      "eight, and others",
      [...many(8), company(null, "unknown")],
      "Whichever model you choose, what you write can go to C1, C2, C3, C4, C5 and 3 more, and to others that aren't known.",
      "无论选择哪个模型，你写的内容都可能发送给 C1、C2、C3、C4、C5 和另外 3 家，以及其他尚不清楚的公司。",
    ],
  ])("%s", (_, found, english, chinese) => {
    expect(companiesSentence({ companies: found }, chatOptionsEn)).toBe(
      english,
    );
    expect(companiesSentence({ companies: found }, chatOptionsZh)).toBe(
      chinese,
    );
  });
});
