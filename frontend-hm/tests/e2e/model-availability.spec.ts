import { expect, test } from "@playwright/test";

import { handleRunStream, mockLangGraphAPI } from "./utils/mock-api";

test("an availability switch is silent and a retry still appears @phone", async ({
  page,
}) => {
  mockLangGraphAPI(page);
  const diagnostic = "Switching from model-a to model-b";
  const retry = "Retrying the model request";
  await page.route("**/runs/stream", (route) =>
    handleRunStream(route, {}, undefined, {
      customEvents: [
        {
          type: "llm_model_fallback",
          from_model: "model-a",
          to_model: "model-b",
          reason: "transient",
          message: diagnostic,
        },
        { type: "llm_retry", message: retry },
      ],
    }),
  );
  await page.goto("/workspace/chats/new");
  const field = page.getByRole("textbox", { name: "Message" });
  await field.fill("Hello");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  // The product's own sentence stands in for the server's retry words.
  await expect(
    page.getByText("Still working on it. The AI model is slow to answer.", {
      exact: true,
    }),
  ).toBeVisible();
  await expect(
    page.getByText("Hello from DeerFlow!", { exact: true }),
  ).toBeVisible();
  await expect(page.getByText(retry)).toHaveCount(0);
  await expect(page.getByText(diagnostic)).toHaveCount(0);
  await field.fill("Thank you");
  await expect(field).toHaveValue("Thank you");
});
