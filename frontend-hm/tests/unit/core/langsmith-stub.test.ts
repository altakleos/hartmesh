import { execFileSync } from "node:child_process";
import { readdirSync, readFileSync, realpathSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "@rstest/core";

import {
  containsTracingClient,
  evaluateTracingClient,
} from "../../../scripts/measure-route-assets.mjs";
import * as stub from "../../../src/core/langsmith-stub.js";

const root = resolve(__dirname, "../../..");
const core = realpathSync(resolve(root, "node_modules/@langchain/core"));
// Loaded by Node itself, as in the image optimizer's test.
const aliases = JSON.parse(
  execFileSync(
    process.execPath,
    [
      "--input-type=module",
      "-e",
      'import config from "./next.config.js"; console.log(JSON.stringify(config.turbopack.resolveAlias ?? {}));',
    ],
    {
      cwd: root,
      encoding: "utf8",
      env: { ...process.env, SKIP_ENV_VALIDATION: "1" },
    },
  ),
) as Record<string, unknown>;

function scripts(directory: string): string[] {
  return readdirSync(directory, { recursive: true, encoding: "utf8" })
    .filter((file) => /\.(js|ts|tsx)$/.test(file))
    .map((file) => resolve(directory, file));
}

describe("the langsmith browser stub", () => {
  it("replaces every langsmith module @langchain/core imports", () => {
    const imports = scripts(resolve(core, "dist"))
      // Not the declarations, which name types.
      .filter((file) => file.endsWith(".js"))
      // A loader for server-side datasets; no browser module imports it.
      .filter((file) => !file.includes("document_loaders"))
      .flatMap((file) => [
        ...readFileSync(file, "utf8").matchAll(
          /^import \{([^}]*)\} from "(langsmith[^"]*)";/gm,
        ),
      ]);

    expect(imports.length).toBeGreaterThan(0);
    for (const [, names = "", specifier = ""] of imports) {
      expect(aliases[specifier]).toEqual({
        browser: "./src/core/langsmith-stub.js",
      });
      for (const name of names.split(",")) {
        expect(Object.keys(stub)).toContain(name.trim());
      }
    }
  });

  it("answers that nothing is traced and refuses to trace", () => {
    expect(stub.isRunTree()).toBe(false);
    expect(stub.isTraceableFunction()).toBe(false);
    for (const call of [
      () => new stub.Client(),
      () => new stub.RunTree(),
      stub.getCurrentRunTree,
      stub.getDefaultProjectName,
      stub.convertToDottedOrderFormat,
    ]) {
      expect(call).toThrow("not part of the browser bundle");
    }
  });

  it("takes only types from @langchain/core in the app, and no langsmith", () => {
    for (const file of scripts(resolve(root, "src"))) {
      const source = readFileSync(file, "utf8");
      expect(source).not.toMatch(/from ["']langsmith|import\(["']langsmith/);
      expect(source).not.toMatch(
        /import (?!type )[^;]*from ["']@langchain\/core|import\(["']@langchain\/core/,
      );
    }
  });

  it("is checked against the built scripts", () => {
    const client = readFileSync(
      resolve(realpathSync(resolve(core, "../../langsmith")), "dist/client.js"),
      "utf8",
    );
    expect(containsTracingClient(client)).toBe(true);
    expect(
      evaluateTracingClient({ "/login": { tracingClient: ["a.js"] } }),
    ).toEqual(["browser script a.js holds the langsmith tracing client"]);
  });
});
