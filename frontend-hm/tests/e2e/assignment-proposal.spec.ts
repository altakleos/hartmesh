import { expect, test } from "@playwright/test";

import { synthDetail } from "../fixtures/synth";

import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";
const id = "a".repeat(32);
const detail = synthDetail({ id, name: "Analyst", owner_id: "default" });
test("a proposal in a Telegram conversation displays passive details", async ({
  page,
}, testInfo) => {
  mockLangGraphAPI(page, {
    features: { agentInstancesEnabled: true },
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Installation guide review",
        agent_instance: {
          id,
          name: "Analyst",
          status: "active",
          requester_id: "default",
        },
        messages: [
          {
            id: "human",
            type: "human",
            content:
              "Please review the installation guide and report any verified gaps by Friday.",
          },
          {
            id: "issuer",
            type: "ai",
            content: "",
            tool_calls: [
              {
                id: "call",
                name: "propose_assignment",
                args: {
                  proposal: {
                    objective: "Review the installation guide",
                    success_criteria: "Explain verified gaps with references",
                  },
                },
              },
            ],
          },
          {
            id: "proposal",
            type: "tool",
            name: "propose_assignment",
            tool_call_id: "call",
            content: "MODEL ONLY",
            artifact: {
              assignment_card: {
                version: 1,
                kind: "assignment_card",
                tool_call_id: "call",
                draft: {
                  objective: "Review the installation guide",
                  success_criteria: "Explain verified gaps with references",
                  due_text: "Friday afternoon",
                  due_at: null,
                },
              },
            },
          },
        ],
      },
    ],
  });
  const answers = new Map<string | undefined, unknown>([
    [
      "participants",
      { kind: "telegram", requester_id: "default", participants: [] },
    ],
    ["sharing", { owner_id: "default", people: [] }],
  ]);
  await page.route("**/api/agent-instances/**", (route) =>
    route.fulfill({
      json: answers.get(route.request().url().split("/").pop()) ?? detail,
    }),
  );
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  const card = page.getByTestId("assignment-card");
  await expect(card).toBeVisible({ timeout: 30000 });
  await expect(
    card.getByRole("link", { name: "Assignments", exact: true }),
  ).toHaveAttribute("href", `/workspace/instances?instance=${id}&tab=work`);
  await expect(card.getByRole("button")).toHaveCount(0);
  await expect(card).toContainText("This message saved and started nothing");
  await expect(page.getByText("MODEL ONLY", { exact: true })).toHaveCount(0);
  const image = testInfo.outputPath("assignment-proposal.png");
  await page.screenshot({ path: image, fullPage: true });
  await testInfo.attach("Assignment proposal", {
    path: image,
    contentType: "image/png",
  });
});
