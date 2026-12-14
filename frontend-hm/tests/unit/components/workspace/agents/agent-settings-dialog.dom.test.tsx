import { afterEach, expect, rs, test } from "@rstest/core";
import { cleanup, render, screen, within } from "@testing-library/react";

import { AgentSettingsDialog } from "@/components/workspace/agents/agent-settings-dialog";
import { I18nProvider } from "@/core/i18n/context";

rs.mock("@/core/agents", () => ({
  useUpdateAgent: () => ({ isPending: false }),
}));
rs.mock("@/core/models/hooks", () => ({ useModels: () => ({ models: [] }) }));
rs.mock("@/core/subagents", () => ({
  useSubagents: () => ({ subagents: [] }),
}));

afterEach(cleanup);

test("custom agent settings keep their model control labels", () => {
  render(
    <I18nProvider initialLocale="en-US">
      <AgentSettingsDialog
        agent={{
          name: "Inventory assistant",
          description: "Summarises warehouse totals.",
          model: null,
          tool_groups: null,
          skills: null,
        }}
        open
        onOpenChange={rs.fn()}
      />
    </I18nProvider>,
  );
  const settings = within(screen.getByRole("dialog"));
  for (const label of ["Default model", "Temperature", "Max output tokens"]) {
    expect(settings.getByText(label, { exact: true })).toBeDefined();
  }
});
