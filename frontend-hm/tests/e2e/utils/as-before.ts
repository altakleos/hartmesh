import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";

import { expect, type Locator, type Page } from "@playwright/test";

/**
 * Polls the page, or the topmost window over it, until two snapshots in a row
 * are equal. With `before` they must also equal the recording: quiet alone
 * would accept a page that is half loaded, and equal alone a text that is
 * replaced a moment later.
 */
async function whole(page: Page, before?: string, only?: Locator) {
  let last = "";
  const said = expect.poll(
    async () => {
      const windows = page.getByRole("dialog");
      const part =
        only ??
        ((await windows.count())
          ? windows.last()
          : page.getByRole("main").first());
      // A window that opens between the two lines hides `main`: look again.
      const now = await part.ariaSnapshot({ timeout: 2_000 }).catch(() => "");
      const quiet = now === last;
      last = now;
      return quiet ? now : "";
    },
    { intervals: [700], timeout: 30_000 },
  );
  await (before === undefined ? said.not.toBe("") : said.toBe(before));
  return last;
}

/** Conversations get a new id in every run. */
const idsOut = (text: string) =>
  text.replace(/[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}/g, "{id}");

/** Paths of all fields in a JSON value, without what they hold. */
function fields(value: unknown, path = ""): string[] {
  if (value === null || typeof value !== "object") return [path];
  if (Array.isArray(value))
    return value.length
      ? value.flatMap((item) => fields(item, `${path}[]`))
      : [`${path}[]`];
  const entries = Object.entries(value);
  return entries.length
    ? entries.flatMap(([name, item]) =>
        fields(item, path ? `${path}.${name}` : name),
      )
    : [`${path}{}`];
}

/**
 * Compares a visit with `tests/fixtures/<folder>/<name>.txt`: each part it
 * tells, and the addresses it asks. `RECORD_AS_BEFORE=1` writes that file
 * instead. A part is the page's `main` or the topmost window, or else the element
 * it is told with, such as the menu beside the page. A slow page can be left before its last request, so only additional
 * addresses are an error. `detail` adds the names of query parameters and of
 * the fields that are sent.
 */
export async function asBefore(
  page: Page,
  folder: string,
  name: string,
  visit: (
    told: (part: string, only?: Locator) => Promise<void>,
  ) => Promise<void>,
  { detail = false } = {},
) {
  const asked = new Set<string>();
  page.on("request", (request) => {
    const { pathname, searchParams } = new URL(request.url());
    if (!pathname.startsWith("/api/")) return;
    let line = `${request.method()} ${pathname}`;
    if (detail) {
      const query = [...new Set(searchParams.keys())].sort();
      if (query.length) line += ` ?${query.join("&")}`;
      let body: unknown;
      try {
        body = request.postDataJSON();
      } catch {
        // Not JSON, such as a file.
      }
      if (body) line += ` {${[...new Set(fields(body))].sort().join(", ")}}`;
    }
    asked.add(idsOut(line));
  });
  const file = join(
    process.cwd(),
    "tests/fixtures",
    folder,
    `${name.replaceAll("'", "").replaceAll(" ", "-")}.txt`,
  );
  if (process.env.RECORD_AS_BEFORE) {
    const parts: string[] = [];
    await visit(async (part, only) => {
      parts.push(`## ${part}\n${await whole(page, undefined, only)}\n`);
    });
    parts.push(`## asked\n${[...asked].sort().join("\n")}\n`);
    mkdirSync(dirname(file), { recursive: true });
    writeFileSync(file, parts.join("\n"));
    return;
  }
  const before = new Map(
    readFileSync(file, "utf-8")
      .split(/^## /m)
      .slice(1)
      .map((part) => {
        const end = part.indexOf("\n");
        return [part.slice(0, end), part.slice(end + 1).trimEnd()] as const;
      }),
  );
  const seen = ["asked"];
  await visit(async (part, only) => {
    await whole(page, before.get(part) ?? "a part that is not recorded", only);
    seen.push(part);
  });
  expect(seen.sort()).toEqual([...before.keys()].sort());
  const known = idsOut(before.get("asked")!).split("\n");
  expect([...asked].filter((one) => !known.includes(one))).toEqual([]);
}
