import { type DefaultTreeAdapterTypes, html, parse } from "parse5";

type Edit = { startOffset: number; endOffset: number; replacement: string };

function* reportElements(document: DefaultTreeAdapterTypes.Document) {
  const pending: DefaultTreeAdapterTypes.ChildNode[] = [
    ...document.childNodes,
  ].reverse();
  while (pending.length) {
    const node = pending.pop()!;
    if (!("tagName" in node)) continue;
    yield node;
    // Template contents belong to their own inert document fragment.
    for (let index = node.childNodes.length - 1; index >= 0; index--) {
      pending.push(node.childNodes[index]!);
    }
  }
}

function escapeAttribute(value: string) {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll('"', "&quot;")
    .replaceAll("<", "&lt;");
}

// A sandboxed frame cannot follow fragment links back to a parent-created
// blob. Give just those links an address in a native srcdoc document. Keep
// the blob as its inert parent so a CSP-blocked base cannot fall back to the
// workspace URL. Neither document grants same-origin access.
export function wrapHtmlSectionPreview(content: string, title: string) {
  return `<!doctype html><style>body{margin:0}iframe{display:block;width:100vw;height:100vh;border:0}</style><iframe title="${escapeAttribute(title)}" sandbox="allow-scripts allow-forms" referrerpolicy="no-referrer" srcdoc="${escapeAttribute(content)}"></iframe>`;
}

function replaceReportHrefs(
  document: DefaultTreeAdapterTypes.Document,
  content: string,
  base: Edit,
  useLocalLinks: boolean,
) {
  const changes = [base];
  if (useLocalLinks) {
    for (const element of reportElements(document)) {
      const svg = element.namespaceURI === html.NS.SVG;
      if (!svg && element.namespaceURI !== html.NS.HTML) continue;
      if (element.tagName !== "a" && (svg || element.tagName !== "area"))
        continue;
      if (element.attrs.some((attr) => attr.name === "download")) continue;
      // SVG links prefer href over the legacy xlink:href, in either order.
      const link =
        element.attrs.find((attr) => attr.name === "href" && !attr.prefix) ??
        (svg
          ? element.attrs.find(
              (attr) => attr.name === "href" && attr.prefix === "xlink",
            )
          : undefined);
      if (!link) continue;
      const attribute = link.prefix ? "xlink:href" : "href";
      const location = element.sourceCodeLocation?.attrs?.[attribute];
      // HTML URL whitespace excludes nonbreaking spaces.
      const fragment = link.value.replace(/^[\x00-\x20]+/u, "");
      if (!location || !fragment.startsWith("#")) continue;
      changes.push({
        ...location,
        replacement: `${attribute}="about:srcdoc${escapeAttribute(fragment)}"`,
      });
    }
  }
  const parts: string[] = [];
  let cursor = 0;
  for (const change of changes.sort((a, b) => a.startOffset - b.startOffset)) {
    // HTML parsing can reconstruct a misnested anchor from the same tag.
    if (change.startOffset < cursor) continue;
    parts.push(content.slice(cursor, change.startOffset), change.replacement);
    cursor = change.endOffset;
  }
  parts.push(content.slice(cursor));
  return { content: parts.join(""), localFragments: changes.length > 1 };
}

export function prepareHtmlPreviewBase(
  content: string,
  url?: string,
  currentHref = globalThis.location?.href ?? "http://localhost/",
) {
  const original = { content, localFragments: false };
  if (!url || !URL.canParse(url, currentHref)) return original;

  const report = new URL(url, currentHref);
  if (!URL.canParse(".", report)) return original;
  const directory = new URL(".", report).href;
  // Locate real start tags without constructing a browser DOM for untrusted
  // markup. Splice only original source ranges so CSP and integrity stay put.
  const document = parse(content, { sourceCodeLocationInfo: true });
  let hasBase = false;
  let insertAt =
    document.childNodes.find((node) => node.nodeName === "#documentType")
      ?.sourceCodeLocation?.endOffset ?? 0;
  for (const element of reportElements(document)) {
    if (element.namespaceURI !== html.NS.HTML) continue;
    if (element.tagName === "head")
      insertAt = element.sourceCodeLocation?.startTag?.endOffset ?? insertAt;
    if (
      element.tagName === "meta" &&
      element.parentNode?.nodeName === "head" &&
      element.attrs.some(
        ({ name, value }) =>
          name === "http-equiv" &&
          value.toLowerCase() === "content-security-policy",
      ) &&
      element.attrs.some(
        ({ name, value }) =>
          name === "content" &&
          /(?:^|[;,])\s*base-uri(?:\s|[;,]|$)/iu.test(value),
      )
    ) {
      // Honor base restrictions, without delaying the generated base past
      // an early relative script for an unrelated policy.
      insertAt = element.sourceCodeLocation!.endOffset;
    }
    if (element.tagName !== "base") continue;
    hasBase = true;
    const href = element.attrs.find((item) => item.name === "href");
    if (!href) continue;
    // Leave valid absolute URLs, their original spelling and browser scheme
    // restrictions alone. Relative and malformed bases use the saved file.
    if (URL.canParse(href.value)) return original;
    const resolved = URL.canParse(href.value, report)
      ? new URL(href.value, report).href
      : report.href;
    return replaceReportHrefs(
      document,
      content,
      {
        ...element.sourceCodeLocation!.attrs!.href!,
        replacement: `href="${escapeAttribute(resolved)}"`,
      },
      /^[\x00-\x20]*$/u.test(href.value),
    );
  }

  // A target-only base still owns navigation. Keep that report in its
  // original frame and supply only the missing directory.
  const insertion = `<base href="${escapeAttribute(directory)}">`;
  return replaceReportHrefs(
    document,
    content,
    { startOffset: insertAt, endOffset: insertAt, replacement: insertion },
    !hasBase,
  );
}
