import { afterEach, describe, expect, rs, test } from "@rstest/core";
import { act, fireEvent, screen } from "@testing-library/react";
import { type ComponentProps, useState } from "react";

import { ComposerOptions } from "@/components/workspace/chats/composer-options";
import { ComposerStatus } from "@/components/workspace/chats/composer-status";
import { classifyComposerSendFailure } from "@/core/threads/hooks";
import { reasoningEffortForMode } from "@/core/threads/run-context";

import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

afterEach(cleanSynth);

const oneWay = { name: "one", display_name: "General model" };
const thinking = {
  name: "two",
  display_name: "Planning model",
  supports_thinking: true,
  supports_reasoning_effort: true,
};

function openOptions() {
  fireEvent.click(
    screen.getByRole("button", { name: /Options for this message/ }),
  );
}

function OptionsHarness({
  models,
  initial = models[0],
  admin = false,
  onPolish = () => undefined,
  onEffort,
}: {
  models: ComponentProps<typeof ComposerOptions>["models"];
  initial?: ComponentProps<typeof ComposerOptions>["selectedModel"];
  admin?: boolean;
  onPolish?: () => void;
  onEffort?: ComponentProps<typeof ComposerOptions>["onEffort"];
}) {
  const [model, setModel] = useState(initial);
  return (
    <ComposerOptions
      selectedMode="flash"
      selectedModel={model}
      models={models}
      onMode={() => undefined}
      onModel={(name) => setModel(models.find((model) => model.name === name))}
      admin={admin}
      minimumEffort
      onEffort={onEffort}
      polishDisabled={false}
      canUndoPolish={false}
      onPolish={onPolish}
      onUndoPolish={() => undefined}
    />
  );
}

test("staff choose the existing three levels of effort without advanced settings", () => {
  const choose = rs.fn();
  function Harness() {
    const [mode, setMode] = useState<"flash" | "pro" | "ultra" | "thinking">(
      "pro",
    );
    return (
      <ComposerOptions
        selectedMode={mode}
        selectedModel={thinking}
        models={[thinking]}
        onMode={(next) => {
          setMode(next);
          choose(next, reasoningEffortForMode(next));
        }}
        onModel={() => undefined}
        admin={false}
        currentEffort="minimal"
        minimumEffort
        onEffort={() => undefined}
        polishDisabled={false}
        canUndoPolish={false}
        onPolish={() => undefined}
        onUndoPolish={() => undefined}
      />
    );
  }
  renderSynth(<Harness />);
  expect(
    screen.getByRole("button", {
      name: "Options for this message. Thinking: Normal",
    }).textContent,
  ).toBe("");
  openOptions();
  for (const [name, mode, effort] of [
    ["Quick", "flash", "minimal"],
    ["Normal", "pro", "medium"],
    ["Thorough", "ultra", "high"],
  ]) {
    fireEvent.click(
      screen.getByRole("radio", { name: new RegExp(`^${name}`) }),
    );
    expect(choose).toHaveBeenLastCalledWith(mode, effort);
  }
  expect(screen.queryByText("More settings")).toBeNull();
  expect(screen.queryByLabelText("Reasoning Effort")).toBeNull();
  expect(screen.queryByRole("combobox", { name: "Model" })).toBeNull();
});

test("two choices use display names and administrators keep advanced reasoning settings", () => {
  renderSynth(
    <ComposerOptions
      selectedMode="pro"
      selectedModel={thinking}
      models={[oneWay, thinking]}
      onMode={() => undefined}
      onModel={() => undefined}
      admin
      currentEffort="medium"
      minimumEffort
      onEffort={() => undefined}
      polishDisabled={false}
      canUndoPolish={false}
      onPolish={() => undefined}
      onUndoPolish={() => undefined}
    />,
  );
  openOptions();
  expect(screen.getByRole("heading", { name: "More settings" })).toBeDefined();
  expect(screen.getByRole("option", { name: "General model" })).toBeDefined();
  expect(screen.getByRole("option", { name: "Planning model" })).toBeDefined();
  expect(screen.getByRole("radio", { name: "Reasoning" })).toBeDefined();
  expect(screen.getByLabelText("Reasoning Effort")).toBeDefined();
});

for (const admin of [false, true]) {
  test(`a single one-way model leaves wording available for ${admin ? "admins" : "staff"}`, async () => {
    const polish = rs.fn();
    renderSynth(
      <OptionsHarness models={[oneWay]} admin={admin} onPolish={polish} />,
    );
    const trigger = screen.getByRole("button", {
      name: "Options for this message",
    });
    expect(trigger.textContent).toBe("");
    fireEvent.click(trigger);
    expect(
      screen.queryByRole("group", { name: "How long it thinks" }),
    ).toBeNull();
    expect(screen.queryAllByRole("radio")).toHaveLength(0);
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(screen.queryByText(/can't choose/)).toBeNull();
    expect(screen.queryByRole("heading", { name: "More settings" })).toBeNull();
    fireEvent.click(
      screen.getByRole("button", { name: "Improve the wording of my message" }),
    );
    expect(polish).toHaveBeenCalledTimes(1);
  });
}

test("changing model updates the answer choices and the model description in place", () => {
  renderSynth(
    <OptionsHarness models={[oneWay, thinking]} initial={thinking} />,
  );
  openOptions();
  const dialog = screen.getByRole("dialog");
  const model = screen.getByRole("combobox", { name: "Model" });
  const description =
    "With General model you can't choose how long it thinks. To choose, take another model.";
  model.focus();

  expect(screen.getAllByRole("radio")).toHaveLength(3);
  expect(model.hasAttribute("aria-describedby")).toBe(false);
  fireEvent.change(model, { target: { value: "one" } });
  expect(screen.queryAllByRole("radio")).toHaveLength(0);
  expect(
    document.getElementById(model.getAttribute("aria-describedby")!)
      ?.textContent,
  ).toBe(description);
  expect(screen.getByRole("dialog")).toBe(dialog);
  expect(document.activeElement).toBe(model);

  fireEvent.change(model, { target: { value: "two" } });
  expect(screen.getAllByRole("radio")).toHaveLength(3);
  expect(screen.queryByText(description)).toBeNull();
  expect(screen.getByRole("dialog")).toBe(dialog);
  expect(document.activeElement).toBe(model);
});

test("two one-way models need no description", () => {
  renderSynth(
    <OptionsHarness
      models={[oneWay, { name: "other", display_name: "Other model" }]}
    />,
  );
  openOptions();
  expect(
    screen
      .getByRole("combobox", { name: "Model" })
      .hasAttribute("aria-describedby"),
  ).toBe(false);
  expect(screen.queryByText(/can't choose/)).toBeNull();
});

test("administrators still get effort when it is the only advanced setting", () => {
  const effort = rs.fn();
  renderSynth(
    <OptionsHarness
      models={[{ ...oneWay, supports_reasoning_effort: true }]}
      admin
      onEffort={effort}
    />,
  );
  openOptions();
  expect(screen.getByRole("heading", { name: "More settings" })).toBeDefined();
  expect(screen.queryAllByRole("radio")).toHaveLength(0);
  fireEvent.change(screen.getByLabelText("Reasoning Effort"), {
    target: { value: "high" },
  });
  expect(effort).toHaveBeenCalledWith("high");
});

test("the lengthy conversation status offers the regular new chat destination", () => {
  renderSynth(
    <ComposerStatus
      nearlyFull
      violations={[]}
      newChatHref="/workspace/chats/new"
      dismissFiles={() => undefined}
      retry={() => undefined}
    />,
  );
  expect(screen.getByRole("status").textContent).toContain(
    "This conversation is getting long.",
  );
  expect(
    screen.getByRole("link", { name: "New chat" }).getAttribute("href"),
  ).toBe("/workspace/chats/new");
});

test("admission statuses use a typed reason without forwarding technical copy", () => {
  expect(
    classifyComposerSendFailure({
      status: 409,
      message: "Another run is active",
    }),
  ).toBe("busy");
  expect(
    classifyComposerSendFailure({ status: 401, message: "Internal error" }),
  ).toBe("signed-out");
  expect(classifyComposerSendFailure(new TypeError("Failed to fetch"))).toBe(
    "offline",
  );
});

describe("model marks", () => {
  const usual = { ...thinking, name: "usual", display_name: "Usual model" };
  const quiet = { ...thinking, name: "quiet", display_name: "Quiet model" };

  test("flagged row's option says Default", () => {
    renderSynth(
      <OptionsHarness models={[{ ...usual, default: true }, quiet]} />,
    );
    openOptions();
    expect(
      screen.getByRole("option", { name: "Usual model · Default" }),
    ).toBeDefined();
    expect(screen.getByRole("option", { name: "Quiet model" })).toBeDefined();
  });

  test("a single model shows no mark in the options", () => {
    renderSynth(
      <OptionsHarness
        models={[{ ...usual, default: true, answering: false }]}
      />,
    );
    openOptions();
    expect(screen.queryByText(/Default|Not answering now/)).toBeNull();
  });

  test("marks no row when the server marks none", () => {
    renderSynth(<OptionsHarness models={[usual, quiet]} />);
    openOptions();
    expect(screen.getByRole("option", { name: "Usual model" })).toBeDefined();
    expect(screen.queryByText(/Default/)).toBeNull();
  });

  test("silent rows carry their mark", () => {
    renderSynth(
      <OptionsHarness
        models={[
          { ...usual, default: true, answering: false },
          { ...quiet, answering: false },
        ]}
      />,
    );
    openOptions();
    expect(
      screen.getByRole("option", {
        name: "Usual model · Default · Not answering now",
      }),
    ).toBeDefined();
    expect(
      screen.getByRole("option", { name: "Quiet model · Not answering now" }),
    ).toBeDefined();
  });

  test("status text needs some working alternative", () => {
    const line = "Quiet model is not answering now. Another model answers.";
    renderSynth(
      <OptionsHarness
        models={[usual, { ...quiet, answering: false }]}
        initial={{ ...quiet, answering: false }}
      />,
    );
    openOptions();
    expect(screen.getByText(line)).toBeDefined();
    cleanSynth();
    renderSynth(
      <OptionsHarness
        models={[
          { ...usual, answering: false },
          { ...quiet, answering: false },
        ]}
        initial={{ ...quiet, answering: false }}
      />,
    );
    openOptions();
    expect(screen.queryByText(line)).toBeNull();
  });

  test("the line is announced as it appears", () => {
    const line = "Quiet model is not answering now. Another model answers.";
    renderSynth(
      <OptionsHarness models={[usual, { ...quiet, answering: false }]} />,
    );
    openOptions();
    const region = document.querySelector('[aria-live="polite"]');
    expect(region).not.toBeNull();
    expect(region?.textContent).toBe("");
    fireEvent.change(screen.getByRole("combobox", { name: "Model" }), {
      target: { value: "quiet" },
    });
    expect(document.querySelector('[aria-live="polite"]')).toBe(region);
    expect(region?.textContent).toBe(line);
  });

  test("aria-describedby lists both helper ids", () => {
    const oneWayOff = { ...oneWay, answering: false };
    renderSynth(
      <OptionsHarness models={[oneWayOff, thinking]} initial={oneWayOff} />,
    );
    openOptions();
    const select = screen.getByRole("combobox", { name: "Model" });
    const described = (select.getAttribute("aria-describedby") ?? "")
      .split(" ")
      .filter(Boolean)
      .map((id) => document.getElementById(id)?.textContent);
    expect(described).toEqual([
      "General model is not answering now. Another model answers.",
      "With General model you can't choose how long it thinks. To choose, take another model.",
    ]);
  });

  test("fetches the list again when the options open", () => {
    const { client } = renderSynth(<OptionsHarness models={[usual, quiet]} />);
    const invalidate = rs.spyOn(client, "invalidateQueries");
    openOptions();
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["models"] });
  });
});

describe("the button beside Send", () => {
  const texts = {
    "en-US": {
      name: (setting: string) =>
        `Options for this message. Thinking: ${setting}`,
      oneWay: "Options for this message",
      group: "How long it thinks",
      normal: "Normal",
      quick: "Quick",
      thorough: "Thorough",
      reasoning: "Reasoning",
      old: /careful/i,
    },
    "zh-CN": {
      name: (setting: string) => `此消息的选项。思考时间：${setting}`,
      oneWay: "此消息的选项",
      group: "思考多久",
      normal: "标准",
      quick: "快速",
      thorough: "深入",
      reasoning: "思考",
      old: /仔细/,
    },
  };

  for (const locale of ["en-US", "zh-CN"] as const) {
    const text = texts[locale];
    for (const [mode, admin, setting, word] of [
      ["pro", false, text.normal, ""],
      ["thinking", false, text.normal, ""],
      ["flash", false, text.quick, text.quick],
      ["ultra", true, text.thorough, text.thorough],
      ["thinking", true, text.reasoning, text.reasoning],
    ] as const) {
      test(`${locale}: ${mode} shows ${word || "no word"} to ${admin ? "admins" : "staff"}`, async () => {
        // A locale that is not loaded yet suspends the first render.
        await act(async () => {
          renderSynth(
            <ComposerOptions
              selectedMode={mode}
              selectedModel={thinking}
              models={[thinking]}
              onMode={() => undefined}
              onModel={() => undefined}
              admin={admin}
              minimumEffort
              polishDisabled={false}
              canUndoPolish={false}
              onPolish={() => undefined}
              onUndoPolish={() => undefined}
            />,
            locale,
          );
        });
        const trigger = screen.getByRole("button", {
          name: text.name(setting),
        });
        expect(trigger.textContent).toBe(word);
        // The sliders, and the arrow only beside a word.
        expect(trigger.querySelectorAll("svg")).toHaveLength(word ? 2 : 1);
        fireEvent.click(trigger);
        expect(screen.getByRole("group", { name: text.group })).toBeDefined();
        expect(screen.getByRole("dialog").textContent).not.toMatch(text.old);
      });
    }

    test(`${locale}: a model that thinks one way has the icon alone`, async () => {
      await act(async () => {
        renderSynth(<OptionsHarness models={[oneWay]} />, locale);
      });
      const trigger = screen.getByRole("button", { name: text.oneWay });
      expect(trigger.textContent).toBe("");
      expect(trigger.querySelectorAll("svg")).toHaveLength(1);
    });
  }
});
