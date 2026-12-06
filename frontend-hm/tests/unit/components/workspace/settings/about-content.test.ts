import { expect, test } from "@rstest/core";

import { aboutMarkdown } from "@/components/workspace/settings/about-content";
import { APP_VERSION } from "@/version";

test("About is the name and the version, and nothing else", () => {
  const markdown = aboutMarkdown("Example Product", "9.9.9-test");
  expect(markdown).toBe("# Example Product\n\nWorkspace version 9.9.9-test.\n");
  expect(markdown).not.toContain("DeerFlow");
  expect(markdown).not.toContain("http");
});

test("a name is shown as typed, not read as markup", () => {
  expect(aboutMarkdown("C# Product [Bracket] Co.", "1")).toContain(
    "# C\\# Product \\[Bracket\\] Co.",
  );
});

test("About carries the resolved version by default", () => {
  expect(aboutMarkdown("HartMesh")).toContain(
    `Workspace version ${APP_VERSION}.`,
  );
});
