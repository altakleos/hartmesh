import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { expect, test } from "@rstest/core";
import ts from "typescript";

const SOURCE = join(import.meta.dirname, "../../../src");

/** The keys one child can have: `a && <X key/>` and `a ? <X key/> : <Y key/>` are one child. */
function keysOf(node: ts.Node | undefined): string[] {
  if (!node) return [];
  if (ts.isJsxExpression(node) || ts.isParenthesizedExpression(node))
    return keysOf(node.expression);
  if (ts.isConditionalExpression(node))
    return [...keysOf(node.whenTrue), ...keysOf(node.whenFalse)];
  if (ts.isBinaryExpression(node))
    return [...keysOf(node.left), ...keysOf(node.right)];
  const element = ts.isJsxElement(node) ? node.openingElement : node;
  if (!ts.isJsxOpeningElement(element) && !ts.isJsxSelfClosingElement(element))
    return [];
  return element.attributes.properties.flatMap((property) =>
    ts.isJsxAttribute(property) &&
    property.name.getText() === "key" &&
    property.initializer
      ? [property.initializer.getText()]
      : [],
  );
}

function siblingsWithOneKey(file: string, text: string) {
  const found: string[] = [];
  const visit = (node: ts.Node) => {
    if (ts.isJsxElement(node) || ts.isJsxFragment(node)) {
      const seen = new Set<string>();
      for (const child of node.children) {
        const keys = new Set(keysOf(child));
        for (const key of keys)
          if (seen.has(key)) found.push(`${file}: ${key}`);
        keys.forEach((key) => seen.add(key));
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(
    ts.createSourceFile(
      file,
      text,
      ts.ScriptTarget.Latest,
      true,
      ts.ScriptKind.TSX,
    ),
  );
  return found;
}

// React keeps the old element of such a pair on the page, one more at each render.
test("no two elements beside each other have the same key", () => {
  const files = readdirSync(SOURCE, { recursive: true, encoding: "utf8" });
  const found = files
    .filter((file) => file.endsWith(".tsx"))
    .flatMap((file) =>
      siblingsWithOneKey(file, readFileSync(join(SOURCE, file), "utf8")),
    );
  expect(found).toEqual([]);
});

test("a pair is found behind its conditions, and two ways of one child are no pair", () => {
  const pair = "<>{a && <X key={id} />}<p />{b && (c ? <Y key={id} /> : d)}</>";
  expect(siblingsWithOneKey("pair", pair)).toEqual(["pair: {id}"]);
  const one =
    "<div>{a ? <X key={id} /> : <Y key={id} />}<Z key={other} /></div>";
  expect(siblingsWithOneKey("one", one)).toEqual([]);
});
