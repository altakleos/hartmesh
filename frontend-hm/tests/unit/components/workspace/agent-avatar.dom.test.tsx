import { afterEach, expect, test } from "@rstest/core";
import { cleanup, render, screen } from "@testing-library/react";

import { AgentAvatar } from "@/components/workspace/instances/agent-avatar";
import { I18nProvider } from "@/core/i18n/context";

afterEach(cleanup);
const instance = { id: "a".repeat(32), name: "Research analyst" };
function avatar(value = instance) {
  return (
    <I18nProvider initialLocale="en-US">
      <AgentAvatar instance={value} />
    </I18nProvider>
  );
}

test("marks a synth with initials and a named square", () => {
  render(avatar());
  expect(screen.getByText("RA")).toBeDefined();
  const marker = screen.getByRole("img", { name: "Synth" });
  expect(marker.textContent).toBe("RA");
  expect(marker.classList.contains("rounded-xl")).toBe(true);
  expect(marker.classList.contains("bg-accent")).toBe(true);
});
test("keeps the identity colour across names and identities", () => {
  const view = render(avatar());
  const original = screen.getByText("RA").parentElement?.getAttribute("class");
  view.rerender(avatar({ id: "b".repeat(32), name: "New brief" }));
  expect(screen.getByText("NB").parentElement?.getAttribute("class")).toBe(
    original,
  );
});
test("handles empty and single-word names without dropping the named mark", () => {
  render(
    <I18nProvider initialLocale="en-US">
      <AgentAvatar instance={{ ...instance, name: "" }} />
      <AgentAvatar instance={{ ...instance, name: "Analyst" }} />
    </I18nProvider>,
  );
  expect(screen.getAllByRole("img", { name: "Synth" })).toHaveLength(2);
  expect(screen.getByText("A")).toBeDefined();
});
