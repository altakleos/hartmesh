import { expect, test } from "@rstest/core";

import {
  prepareHtmlPreviewBase,
  wrapHtmlSectionPreview,
} from "@/core/artifacts/html-base";
import { appendHtmlPreviewScrollRestoration } from "@/core/artifacts/preview";

const report = "https://preview.invalid/outputs/week/report.html?revision=1";
const directory = "https://preview.invalid/outputs/week/";

test.each([
  ["assets/?x=1&amp;y=2", directory + "assets/?x=1&amp;y=2"],
  ["../images/", "https://preview.invalid/outputs/images/"],
  ["http://[", report],
])(
  "resolves the first report base %j at its original position",
  (href, resolved) => {
    const before =
      '<!doctype html><html><head><meta http-equiv="Content-Security-Policy" content="base-uri https:">';
    const after =
      '<base href="ignored/"><link href="screen.css" integrity="test"></head><body>Weekly report</body></html>';
    expect(
      prepareHtmlPreviewBase(
        before + '<base href="' + href + '">' + after,
        report,
      ).content,
    ).toBe(before + '<base href="' + resolved + '">' + after);
  },
);

test("gives a target-only base a resource address and preserves its link target", () => {
  const preview = prepareHtmlPreviewBase(
    '<head><base target="_blank"></head>',
    report,
  ).content;
  expect(preview).toContain(directory);
  expect(preview).toContain('target="_blank"');
});

test("ignores base-shaped text and inert template contents", () => {
  const literal =
    '<!-- <head><base href="/wrong/"> --><template><base href="wrong/"></template><script type="application/json">"<base href=wrong>"</script>';
  const source = "<!doctype html><html><head>" + literal + "</head></html>";
  expect(prepareHtmlPreviewBase(source, report).content).toContain(
    '<head><base href="' + directory + '">' + literal,
  );
});

test("resolves empty bases and identifies report-local section links", () => {
  const fragment = '<a href=" &#x09;#summary&#x0a; ">Summary</a>';
  const preview = prepareHtmlPreviewBase(
    '<base href="">' +
      fragment +
      '<a href="?part=2">Part 2</a><img src="chart.png"><link rel="stylesheet" href="report.css" integrity="sha256-report">',
    report,
  );
  expect(preview.localFragments).toBe(true);
  expect(preview.content).toContain('<base href="' + report + '">');
  expect(preview.content).toContain('href="about:srcdoc#summary');
  expect(preview.content).toContain(
    'href="report.css" integrity="sha256-report"',
  );
});

test("leaves absolute report bases and drafts untouched", () => {
  const source =
    "<html><head><BASE HREF='https://preview.invalid/static/'></head></html>";
  expect(prepareHtmlPreviewBase(source, report).content).toBe(source);
  expect(prepareHtmlPreviewBase('<base href="assets/">').content).toBe(
    '<base href="assets/">',
  );
});

test("only real section links in empty-base reports require a nested frame", () => {
  const untouched =
    '<!-- <a href="#summary"> --><template><a href="#summary">Example</a></template><a href="&nbsp;#other">Other</a><a download href="#chart">Save</a>';
  const source = '<base href=" ">' + untouched;
  const plain = prepareHtmlPreviewBase(source, report);
  expect(plain.localFragments).toBe(false);
  expect(plain.content).toContain(untouched);
  const mapped = prepareHtmlPreviewBase(
    source + '<map name="parts"><area href="#a&amp;b&quot;c"></map>',
    report,
  );
  expect(mapped.localFragments).toBe(true);
  expect(mapped.content).toContain('<area href="about:srcdoc#a&amp;b&quot;c">');
  expect(mapped.content).toContain(untouched);
  expect(
    prepareHtmlPreviewBase(
      '<base href="figures/"><a href="#chart">Chart</a>',
      report,
    ).localFragments,
  ).toBe(false);
});

test("inline chart anchors stay local without rewriting SVG resources", () => {
  const chart =
    '<svg><use href="#shape"/><a href="#totals">Sales</a><a xlink:href="#old">Archive</a><a xlink:href="#fallback" href="more.html">More</a></svg>';
  const preview = prepareHtmlPreviewBase('<base href="">' + chart, report);
  expect(preview.localFragments).toBe(true);
  expect(preview.content).toContain('<use href="#shape"/>');
  expect(preview.content).toContain('<a href="about:srcdoc#totals">Sales');
  expect(preview.content).toContain('<a xlink:href="about:srcdoc#old">Archive');
  expect(preview.content).toContain(
    '<a xlink:href="#fallback" href="more.html">More',
  );
});

test("the section frame keeps the report policy ahead of optional scroll restoration", () => {
  const policy =
    '<meta http-equiv="Content-Security-Policy" content="script-src \'none\'">';
  const content =
    "<head>" + policy + '<base href=""></head><a href="#part">Go</a>';
  const prepared = prepareHtmlPreviewBase(content, report);
  const restored = appendHtmlPreviewScrollRestoration(
    prepared.content,
    "report",
    prepared.localFragments,
  );
  expect(restored.startsWith(prepared.content)).toBe(true);
  const wrapper = wrapHtmlSectionPreview(restored, 'Week "A" & B');
  expect(wrapper).toContain('title="Week &quot;A&quot; &amp; B"');
  expect(wrapper).not.toContain("<script");
  expect(wrapper).toContain('srcdoc="&lt;head>');
});

test.each(['<base target="_self">', ""])(
  "resolves early scripts before a later image policy or target %j",
  (target) => {
    const content =
      '<script src="early.js"></script><meta http-equiv="Content-Security-Policy" content="img-src \'none\'">' +
      target;
    const source = "<html><head>" + content + "</head></html>";
    expect(prepareHtmlPreviewBase(source, report).content).toBe(
      source.replace("<head>", '<head><base href="' + directory + '">'),
    );
  },
);

test.each([
  "base-uri https:",
  "img-src 'self'; BaSe-Uri 'none'",
  "default-src 'self', base-uri 'none'",
])("respects the report's base policy %j", (directives) => {
  const policy = `<meta http-equiv="Content-Security-Policy" content="${directives}">`;
  const source = "<html><head>" + policy + "</head><body>Report</body></html>";
  expect(prepareHtmlPreviewBase(source, report).content).toBe(
    source.replace(policy, policy + '<base href="' + directory + '">'),
  );
});

test("preserves the report when its saved address cannot resolve paths", () => {
  const source = '<base target="_self"><main>Report</main>';
  expect(prepareHtmlPreviewBase(source, "http://[").content).toBe(source);
  expect(prepareHtmlPreviewBase(source, "data:,report").content).toBe(source);
});

test("uses the directory for resources and the document for sections when adding a base", () => {
  const policy =
    '<meta http-equiv="Content-Security-Policy" content="base-uri https:">';
  const extra =
    '<img src="trend.svg"><a download href="#details">Save</a><a href="other.html#details">Open</a>';
  const page = prepareHtmlPreviewBase(
    policy + extra + '<a href="#daily&amp;weekly">Details</a>',
    report,
  );
  expect(page).toEqual({
    content:
      policy +
      '<base href="' +
      directory +
      '">' +
      extra +
      '<a href="about:srcdoc#daily&amp;weekly">Details</a>',
    localFragments: true,
  });
  expect(prepareHtmlPreviewBase(extra, report).localFragments).toBe(false);
});
