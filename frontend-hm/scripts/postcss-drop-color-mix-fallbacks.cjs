// Tailwind writes every translucent theme colour twice: a solid value, then the
// `color-mix()` one inside `@supports`. Its plugin has no option to leave the
// first one out. Every browser Tailwind 4 supports has `color-mix()`, so the
// solid value is never painted there, and it was a tenth of the stylesheet.
// This puts the mixed value where the solid one stood.

const COLOR_MIX_QUERY = "(color:color-mix(in lab, red, red))";

const squeeze = (params) => params.replace(/\s+/g, "");

/** Each declaration takes the place of the one it overrides in `rule`. */
function override(rule, declarations) {
  for (const declaration of declarations) {
    const fallback = rule.nodes.findLast(
      (node) => node.type === "decl" && node.prop === declaration.prop,
    );
    if (fallback) {
      fallback.value = declaration.value;
      fallback.important = declaration.important;
    } else {
      rule.append(declaration.clone());
    }
  }
}

const onlyDeclarations = (nodes) =>
  nodes.length > 0 && nodes.every((node) => node.type === "decl");

/**
 * Folds one `@supports` block into the rule just before it. A block of any
 * other shape stays as it is, fallback and all.
 */
function fold(supports) {
  const previous = supports.prev();

  // Nested, as in development: `.a { color: x; @supports { color: y } }`.
  if (supports.parent.type === "rule") {
    if (!onlyDeclarations(supports.nodes)) return;
    const after = supports.parent.index(supports);
    if (supports.parent.nodes.slice(after + 1).some((n) => n.type === "decl")) {
      return;
    }
    override(supports.parent, supports.nodes);
    supports.remove();
    return;
  }

  // Flat, as in a build: `.a { color: x } @supports { .a { color: y } }`.
  const [rule, ...others] = supports.nodes;
  if (
    others.length > 0 ||
    rule?.type !== "rule" ||
    previous?.type !== "rule" ||
    !onlyDeclarations(rule.nodes) ||
    !previous.selectors.includes(rule.selector)
  ) {
    return;
  }
  let target = previous;
  // The minifier lists a plain colour and its translucent ones in one rule.
  // The one with a mixed value moves out, after the others.
  if (previous.selectors.length > 1) {
    target = previous.clone({ selector: rule.selector });
    previous.selectors = previous.selectors.filter((s) => s !== rule.selector);
    previous.after(target);
  }
  override(target, rule.nodes);
  supports.remove();
}

const dropColorMixFallbacks = () => ({
  postcssPlugin: "drop-color-mix-fallbacks",
  OnceExit(root) {
    root.walkAtRules("supports", (supports) => {
      if (squeeze(supports.params) === squeeze(COLOR_MIX_QUERY)) fold(supports);
    });
  },
});
dropColorMixFallbacks.postcss = true;

module.exports = dropColorMixFallbacks;
