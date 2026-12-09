import { expect, test, type Locator } from "@playwright/test";

import { MOCK_THREAD_ID, mockLangGraphAPI } from "./utils/mock-api";

const oneWay = {
  id: "example-model",
  name: "example-model",
  model: "example-model",
  display_name: "Example model",
  supports_thinking: false,
};

const thinking = {
  id: "planning-model",
  name: "planning-model",
  model: "planning-model",
  display_name: "Planning model",
  supports_thinking: true,
};

async function press(locator: Locator, touch: boolean) {
  if (touch) {
    await locator.tap();
  } else {
    await locator.click();
  }
}

async function expectKeyboardOutline(control: Locator) {
  await expect(control).toBeFocused();
  await expect(control).toHaveCSS("outline-style", "solid");
  await expect(control).toHaveCSS("outline-width", "2px");
  await expect(control).toHaveCSS("outline-offset", "2px");
}

for (const width of [360, 1280]) {
  const touch = width === 360;

  test.describe(`composer options at ${width}px`, () => {
    test.use({
      viewport: { width, height: touch ? 640 : 800 },
      hasTouch: touch,
      isMobile: touch,
      reducedMotion: "reduce",
    });

    for (const theme of ["light", "dark"]) {
      test(
        `opening by ${touch ? "touch" : "mouse"} keeps focus without an outline in ${theme} theme`,
        { tag: "@workspace-smoke" },
        async ({ page }) => {
          await page.addInitScript(
            (value) => localStorage.setItem("theme", value),
            theme,
          );
          mockLangGraphAPI(page, { models: [thinking] });
          await page.goto("/workspace/chats/new");
          await expect(page.locator("html")).toHaveClass(new RegExp(theme));
          const trigger = page.getByRole("button", {
            name: /^Options for this message\. Answering:/,
          });
          await press(trigger, touch);
          const dialog = page.getByRole("dialog", {
            name: "Options for this message",
          });
          const choices = dialog.getByRole("radio");
          const quick = dialog.getByRole("radio", { name: /^Quick/ });
          const careful = dialog.getByRole("radio", { name: /^Careful/ });
          await expect(choices).toHaveCount(3);
          await expect(quick).toBeFocused();
          await expect(careful).toBeChecked();
          for (const choice of await choices.all()) {
            await expect(choice).toHaveCSS("outline-style", "none");
          }

          await press(quick, touch);
          await expect(quick).toBeChecked();
          await expect(quick).toHaveCSS("outline-style", "none");
          await press(dialog.getByText("Careful", { exact: true }), touch);
          await expect(careful).toBeChecked();
          await expect(careful).toHaveCSS("outline-style", "none");
        },
      );
    }

    test(
      "a keyboard-opened sheet and native radio navigation show the outline",
      { tag: "@workspace-smoke" },
      async ({ page }) => {
        mockLangGraphAPI(page, { models: [thinking] });
        await page.goto("/workspace/chats/new");
        const trigger = page.getByRole("button", {
          name: /^Options for this message\. Answering:/,
        });
        await trigger.focus();
        await page.keyboard.press("Enter");
        const dialog = page.getByRole("dialog", {
          name: "Options for this message",
        });
        const quick = dialog.getByRole("radio", { name: /^Quick/ });
        const careful = dialog.getByRole("radio", { name: /^Careful/ });
        const thorough = dialog.getByRole("radio", { name: /^Thorough/ });
        await expectKeyboardOutline(quick);
        await dialog.getByRole("button", { name: "Close" }).focus();
        await page.keyboard.press("Tab");
        await expectKeyboardOutline(quick);
        await page.keyboard.press("ArrowRight");
        await expect(careful).toBeChecked();
        await expectKeyboardOutline(careful);
        await page.keyboard.press("ArrowDown");
        await expect(thorough).toBeChecked();
        await expectKeyboardOutline(thorough);
        await page.keyboard.press("ArrowLeft");
        await expect(careful).toBeChecked();
        await expectKeyboardOutline(careful);
      },
    );

    test(
      "switching models updates the open sheet and keeps focus in the model field",
      { tag: "@workspace-smoke" },
      async ({ page }) => {
        mockLangGraphAPI(page, { models: [oneWay, thinking] });
        await page.goto("/workspace/chats/new");
        const trigger = page.getByRole("button", {
          name: "Options for this message",
          exact: true,
        });
        await expect(trigger).toHaveText("Options");
        await press(trigger, touch);
        const dialog = page.getByRole("dialog", {
          name: "Options for this message",
        });
        const model = dialog.getByRole("combobox", { name: "Model" });
        const choices = dialog.getByRole("radio");
        await expect(choices).toHaveCount(0);
        await expect(model).toHaveAccessibleDescription(
          "Example model answers one way. For a careful or thorough answer, choose another model.",
        );
        await model.focus();
        await model.selectOption(thinking.name);
        await expect(choices).toHaveCount(3);
        await expect(dialog).toBeVisible();
        await expect(model).toBeFocused();
        await expect(model).not.toHaveAttribute("aria-describedby");
        await model.selectOption(oneWay.name);
        await expect(choices).toHaveCount(0);
        await expect(dialog).toBeVisible();
        await expect(model).toBeFocused();
        await expect(model).toHaveAccessibleDescription(
          /Example model answers one way/,
        );
      },
    );

    test(
      "pressing a workspace checkbox or its label clears a keyboard outline",
      { tag: "@workspace-smoke" },
      async ({ page }) => {
        mockLangGraphAPI(page, {
          threads: [
            {
              thread_id: MOCK_THREAD_ID,
              title: "Delivery notes",
              messages: [
                {
                  type: "human",
                  id: "request",
                  content: "Prepare a delivery summary.",
                },
                {
                  type: "ai",
                  id: "question",
                  content: "",
                  tool_calls: [
                    { name: "ask_clarification", id: "choose-extra", args: {} },
                  ],
                },
                {
                  type: "tool",
                  id: "choices",
                  name: "ask_clarification",
                  tool_call_id: "choose-extra",
                  content: "Choose extra detail.",
                  artifact: {
                    human_input: {
                      version: 2,
                      kind: "human_input_request",
                      source: "ask_clarification",
                      request_id: "clarification:choose-extra",
                      input_mode: "form",
                      question: "What should I include?",
                      fields: [
                        {
                          name: "receipt",
                          label: "Include receipt",
                          type: "checkbox",
                        },
                      ],
                    },
                  },
                },
              ],
            },
          ],
        });
        await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
        const receipt = page.getByRole("checkbox", { name: "Include receipt" });
        await receipt.focus();
        await page.keyboard.press("Space");
        await expect(receipt).toBeChecked();
        await expectKeyboardOutline(receipt);
        await press(receipt, touch);
        await expect(receipt).not.toBeChecked();
        await expect(receipt).toHaveCSS("outline-style", "none");
        await press(page.getByText("Include receipt", { exact: true }), touch);
        await expect(receipt).toBeChecked();
        await expect(receipt).toHaveCSS("outline-style", "none");
      },
    );
  });
}
