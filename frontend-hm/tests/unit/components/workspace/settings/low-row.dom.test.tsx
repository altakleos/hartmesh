import { afterEach, describe, expect, it } from "@rstest/core";
import { cleanup, render, screen } from "@testing-library/react";

import { LowRow } from "@/components/workspace/settings/low-row";

afterEach(cleanup);

function full() {
  return render(
    <ul>
      <LowRow
        picture={<span data-testid="picture" />}
        name="Lumen 4 Flash"
        mark={<span>Default</span>}
        state="From Northwind Hosting"
        links={[
          { label: "Details", onClick: () => undefined },
          { label: "Change", onClick: () => undefined },
        ]}
        control={
          <button
            type="button"
            role="switch"
            aria-checked="true"
            aria-label="Lumen 4 Flash"
          />
        }
        warning="Something to see to"
      />
    </ul>,
  );
}

describe("LowRow", () => {
  it("aligns both ends independently of extra feedback", () => {
    full();
    const line = screen.getByTestId("picture").parentElement!.parentElement!;
    expect(line.className).toContain("items-center");
    expect(line.contains(screen.getByRole("switch"))).toBe(true);
    expect(line.textContent).toContain("From Northwind Hosting");
    expect(line.textContent).not.toContain("Something to see to");
  });

  it("indents feedback to match its label", () => {
    full();
    const warning = screen.getByText("Something to see to");
    expect(warning.className).toContain("col-start-2");
  });

  it("wraps the link pair together", () => {
    full();
    const details = screen.getByRole("button", { name: "Details" });
    const group = details.parentElement!;
    expect(group.contains(screen.getByRole("button", { name: "Change" }))).toBe(
      true,
    );
    expect(group.className).toContain("shrink-0");
    expect(group.parentElement!.className).toContain("flex-wrap");
  });

  it("names each link after its row and keeps the pressed one", () => {
    const row = (label: string) => (
      <ul>
        <LowRow
          name="Orbit"
          linkSubject="Orbit"
          links={[
            { label, onClick: () => undefined },
            { label: "Tell the others", onClick: () => undefined },
          ]}
        />
      </ul>
    );
    const { rerender } = render(row("Set up"));
    const link = screen.getByRole("button", { name: "Set up: Orbit" });
    screen.getByRole("button", { name: "Tell the others: Orbit" });
    link.focus();
    rerender(row("Change setup"));
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Change setup: Orbit" }),
    );
    expect(link.isConnected).toBe(true);
  });

  it("uses underlined actions with standard touch targets", () => {
    full();
    for (const name of ["Details", "Change"]) {
      const link = screen.getByRole("button", { name });
      expect(link.className).toContain("control-target");
      expect(link.className).toContain("underline");
    }
  });

  it("keeps the state quieter than the name", () => {
    full();
    expect(screen.getByText("From Northwind Hosting").className).toContain(
      "text-muted-foreground",
    );
    expect(screen.getByText("Lumen 4 Flash").className).toContain(
      "font-medium",
    );
  });

  it("renders a divider without a container or popup", () => {
    full();
    const item = screen.getByRole("listitem");
    expect(item.className).toContain("border-b");
    expect(item.className).not.toContain("rounded");
    expect(screen.queryByRole("button", { name: /more|menu/i })).toBeNull();
  });

  it("announces errors inline", () => {
    render(
      <ul>
        <LowRow name="Orbit 5" refusal="Orbit 5 could not be switched off." />
      </ul>,
    );
    const alert = screen.getByRole("alert");
    expect(screen.getByRole("listitem").contains(alert)).toBe(true);
  });
});
