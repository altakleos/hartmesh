import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { expect, it } from "@rstest/core";

it("keeps provider identifiers out of settings and the model client", () => {
  const catalog = "../backend/packages/harness/deerflow/config/model_providers";
  const profiles = "../deploy/compose/providers/models";
  const identifiers = [
    ...readdirSync(catalog)
      .filter((file) => file.endsWith(".json"))
      .map(
        (file) =>
          (
            JSON.parse(readFileSync(join(catalog, file), "utf8")) as {
              id: string;
            }
          ).id,
      ),
    ...readdirSync(profiles)
      .filter((file) => file.endsWith(".yaml"))
      .map((file) => file.replace(/^\d+-/, "").slice(0, -5)),
  ];
  expect(identifiers.length).toBeGreaterThan(0);
  const identifier = new RegExp(`\\b(?:${identifiers.join("|")})\\b`, "i");
  for (const root of [
    "src/components/workspace/settings",
    "src/core/ai-models",
  ]) {
    const files = readdirSync(root, {
      recursive: true,
      encoding: "utf8",
    }).filter((file) => /\.tsx?$/.test(file));
    expect(files.length).toBeGreaterThan(0);
    for (const file of files) {
      expect(
        readFileSync(join(root, file), "utf8").match(identifier)?.[0],
        file,
      ).toBeUndefined();
    }
  }
});
