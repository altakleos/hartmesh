import { afterEach, expect, rs, test } from "@rstest/core";
import { fireEvent, screen } from "@testing-library/react";
import { useState } from "react";

import { ComposerOptions } from "@/components/workspace/chats/composer-options";
import { ComposerStatus } from "@/components/workspace/chats/composer-status";
import { classifyComposerSendFailure } from "@/core/threads/hooks";
import { reasoningEffortForMode } from "@/core/threads/run-context";

import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

afterEach(cleanSynth);

test("staff choose the existing three levels of effort without advanced settings", () => {
  const choose = rs.fn();
  function Harness() {
    const [mode, setMode] = useState<"flash" | "pro" | "ultra" | "thinking">(
      "pro",
    );
    return (
      <ComposerOptions
        selectedMode={mode}
        selectedModel="one"
        models={[{ name: "one", display_name: "General model" }]}
        onMode={(next) => {
          setMode(next);
          choose(next, reasoningEffortForMode(next));
        }}
        onModel={() => undefined}
        admin={false}
        canReason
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
  fireEvent.click(
    screen.getByRole("button", { name: /Options for this message/ }),
  );
  for (const [name, mode, effort] of [
    ["Quick", "flash", "minimal"],
    ["Careful", "pro", "medium"],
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
      selectedModel="one"
      models={[
        { name: "one", display_name: "General model" },
        { name: "two", display_name: "Planning model" },
      ]}
      onMode={() => undefined}
      onModel={() => undefined}
      admin
      canReason
      currentEffort="medium"
      minimumEffort
      onEffort={() => undefined}
      polishDisabled={false}
      canUndoPolish={false}
      onPolish={() => undefined}
      onUndoPolish={() => undefined}
    />,
  );
  fireEvent.click(
    screen.getByRole("button", { name: /Options for this message/ }),
  );
  expect(screen.getByRole("option", { name: "General model" })).toBeDefined();
  expect(screen.getByRole("option", { name: "Planning model" })).toBeDefined();
  expect(screen.getByRole("radio", { name: "Reasoning" })).toBeDefined();
  expect(screen.getByLabelText("Reasoning Effort")).toBeDefined();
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
