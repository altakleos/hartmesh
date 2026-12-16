import { expect, test, type Page } from "@playwright/test";

import { fontPath, install, sample } from "./renderer";

const card = '[data-theme-part="card"]';
const message = ".theme-message";
const controls = [
  "main",
  "plain",
  "send",
  "chip",
  "field",
  "title",
  "tile",
  "sheet",
];
const surface = "var(--surface)",
  action = "var(--action)",
  text = "var(--text)",
  control = "var(--control)",
  line = "var(--line)";
const tint = (color: string, percent: number) =>
  `color-mix(in srgb, ${color} ${percent}%, transparent)`;
const bevel = "var(--paint-bevel)";
type Drawing = {
  edge?: string;
  ink?: string;
  ground?: string;
  shade?: string;
  corner?: string;
  side?: string;
  pad?: string;
};
const cards: Record<string, Drawing> = {
  outline: {},
  fill: { edge: "none" },
  shadow: {
    edge: "none",
    shade: `0 2px 10px ${tint(action, 15)},0 1px 2px ${tint(action, 12)}`,
  },
  cushion: {
    edge: "none",
    shade: `0 8px 22px ${tint(action, 18)},0 1px 3px ${tint(action, 14)}`,
  },
  lift: {
    edge: "none",
    shade: "0 12px 22px -10px var(--lift-ink),0 1px 4px var(--lift-ink)",
  },
  hard: { ink: text, shade: "4px 4px var(--text)" },
  raised: { ink: control, shade: "0 3px var(--control)" },
  double: { edge: "3px double", ink: control },
  dash: { edge: "2px dashed" },
  stitch: {
    edge: "1.5px dashed",
    ink: control,
    shade: "0 0 0 3px var(--surface),0 0 0 4px var(--control)",
  },
  glass: { ink: tint(control, 45), ground: tint(surface, 62) },
  rule: { side: "none", corner: "0" },
  inset: {
    edge: "none",
    ground: "var(--sunken)",
    shade: "inset 0 0 0 1px var(--line), inset 0 2px var(--line)",
  },
  bevel: { shade: bevel },
  neon: { shade: `0 0 0 1px ${tint(action, 35)},0 0 14px ${tint(action, 40)}` },
  stack: {
    shade:
      "0 5px 0 -2px var(--surface),0 6px 0 -2px var(--control),0 10px 0 -4px var(--surface),0 11px 0 -4px var(--control)",
  },
  frame: {
    ink: line,
    shade: "inset 0 0 0 4px var(--frame),0 2px 7px rgb(0 0 0 / 20%)",
  },
  band: { shade: "inset 0 4px var(--action)" },
  gloss: {
    ground: "linear-gradient(var(--surface) 35%,var(--sunken))",
    shade: "inset 0 0 0 2px var(--surface),0 2px 5px rgb(0 0 0 / 16%)",
  },
  tab: { shade: "inset 5px 0 var(--action)" },
  plate: {
    shade: "inset 0 0 0 3px var(--surface),inset 0 0 0 4px var(--control)",
  },
};
const bubble = "var(--bubble)";
const messages: Record<string, Drawing> = {
  tint: { ground: bubble },
  solid: { ground: action },
  gloss: {
    ground:
      "linear-gradient(var(--action),color-mix(in srgb,var(--action),var(--paint-gloss) 20%))",
    shade: "inset 0 1.5px rgb(255 255 255 / 45%),0 2px 5px rgb(0 0 0 / 20%)",
  },
  outline: { edge: "2px solid" },
  rule: { ground: bubble, edge: "none", side: "4px solid", corner: "12px" },
  prompt: { edge: "1px solid", pad: "30px" },
  glass: {
    ground: tint("var(--action-soft)", 70),
    ink: tint(action, 40),
    edge: "1px solid",
  },
  note: {
    ground: "var(--action-soft)",
    corner: "2px",
    shade: "2px 3px var(--line)",
  },
  stamp: { edge: "1.5px dashed" },
  neon: { edge: "1.5px solid", shade: `0 0 14px ${tint(action, 50)}` },
  bevel: { ground: bubble, corner: "0", shade: bevel },
  double: { edge: "3px double" },
  tape: {
    edge: "1px solid",
    ink: line,
    corner: "2px",
    shade: "0 2px 6px rgb(0 0 0 / 14%)",
  },
  ticket: { edge: "1.5px solid", pad: "28px", corner: "4px" },
  caption: { edge: "2px solid", side: "none", corner: "0" },
  shade: {
    ground: "linear-gradient(var(--surface),var(--bubble))",
    ink: line,
    edge: "1px solid",
  },
};

async function fixture(page: Page) {
  await page.route("**/appearance-test", (r) =>
    r.fulfill({
      contentType: "text/html; charset=utf-8",
      body: `<!doctype html><meta charset="utf-8">
  <style>html{--font-sans:sans-serif;--font-mono:monospace}button{margin:8px} .theme-message{overflow:hidden}</style>
  <button data-theme-part="card">Example</button>
  <div class="theme-message" tabindex="0"><a href="#">Message</a></div>
  <div class="theme-answer"><h2>Customer iD</h2></div>
  <div data-theme-part="bar"></div>
  <fieldset aria-invalid="true"><label data-theme-part="card">Pick one</label></fieldset>
  <button data-theme-part="plain" aria-pressed="true">Monday</button>
  <button data-theme-part="card" aria-current="true">Today</button>
  ${controls.map((name) => `<button data-theme-part="${name}">${name}</button>`).join("")}
  <div data-theme-part="composer"><div data-slot="input-group"></div></div>
  <div data-theme-settings><button data-theme-part="card" aria-pressed="true">Current</button></div>
  <svg class="lucide"></svg><svg class="lucide lucide-check" stroke-width="2"></svg>
  <h1>ABC 中文</h1>`,
    }),
  );
  await page.goto("/appearance-test");
  await install(page);
}
test.beforeEach(async ({ page }) => {
  await fixture(page);
});

for (const mode of ["light", "dark"] as const) {
  test("paints shapes, edges, depth and focus in " + mode, async ({ page }) => {
    await page.keyboard.press("Tab");
    const failures = await page.evaluate(
      ({ mode, sample, cards, messages, card, message }) => {
        const root = document.documentElement;
        // Exercise the hard shadow in isolation before combining it with glow.
        const version = sample.versions[mode]!;
        version.glow = false;
        const errors: string[] = [];
        const ref = document.createElement("div");
        document.body.append(ref);
        const expected = getComputedStyle(ref);
        const find = (selector: string) =>
          document.querySelector<HTMLElement>(selector)!;
        function verify(name: string, actual: string, correct: string) {
          if (actual !== correct)
            errors.push(name + ": " + actual + " expected " + correct);
        }
        function checkFocus(el: HTMLElement) {
          el.focus({ preventScroll: true });
          verify(
            el.outerHTML.slice(0, 46) + " focus",
            getComputedStyle(el).outline,
            expected.outline,
          );
          verify("gap", getComputedStyle(el).outlineOffset, "2px");
        }
        const base = { ...sample.layers, "line-width": 2 as const };
        for (const [kind, table] of [
          [card, cards],
          [message, messages],
        ] as const) {
          const isCard = kind === card;
          for (const [key, d] of Object.entries(table)) {
            const layers = {
              ...base,
              cards: isCard ? key : "hard",
              message: isCard ? "tint" : key,
            };
            window.paint(root, { ...sample, layers }, mode);
            const el = find(kind);
            const actual = getComputedStyle(el);
            const edge = getComputedStyle(el, isCard ? "::after" : "::before");
            const color =
              d.ink ??
              (!isCard && d.edge === undefined
                ? "var(--text)"
                : "var(--action)");
            const textColor = "var(--text)";
            const border = d.edge ?? "2px solid";
            const side = d.side ?? border;
            ref.style.background = d.ground ?? "var(--surface)";
            ref.style.boxShadow =
              d.shade ?? (isCard ? "none" : "4px 4px var(--text)");
            ref.style.border = border + " " + color;
            ref.style.borderLeft = side + " " + color;
            if (d.side === "none") ref.style.borderLeftColor = textColor;
            if (key === "rule" && !isCard) ref.style.borderTopColor = textColor;
            ref.style.borderRadius =
              d.corner ?? (isCard ? "18px 6px 18px 6px" : "22px 22px 8px 22px");
            ref.style.outline = "2px solid var(--action)";
            for (const k of [
              "backgroundColor",
              "backgroundImage",
              "boxShadow",
              "borderRadius",
            ] as const)
              verify(key + " " + k, actual[k], expected[k]);
            for (const k of ["borderTop", "borderLeft"] as const)
              verify(key + " " + k, edge[k], expected[k]);
            if (!isCard) {
              verify(key + " padding", actual.paddingLeft, d.pad ?? "0px");
              if (key === "tape") {
                verify("tape", actual.overflow, "visible");
                const tape = getComputedStyle(el, "::after");
                verify(
                  "strip",
                  [tape.width, tape.height, tape.top].join(),
                  "64px,15px,-8px",
                );
              }
            }
            checkFocus(el);
          }
        }
        for (const [name, radius] of Object.entries({
          square: "0",
          big: "26px",
          drop: "20px 20px 20px 4px",
          petal: "22px 6px",
          leaf: "18px 6px",
          slant: "0 14px",
          tabs: "14px 14px 0 0",
          arch: "22px 22px 4px 4px",
        })) {
          window.paint(
            root,
            { ...sample, layers: { ...base, cards: "outline", corners: name } },
            mode,
          );
          ref.style.borderRadius = radius;
          verify(
            name,
            getComputedStyle(find(card)).borderRadius,
            expected.borderRadius,
          );
        }
        for (const shape of ["crisp", "soft", "round"] as const) {
          const radii = {
            crisp: [2, 2, 2, 3, 4, 4, 4, 0, 2],
            soft: [8, 8, 8, 12, 18, 16, 16, 4, 8],
            round: [22, 12, 8, 20, 24, 24, 22, 8, 12],
          }[shape];
          window.paint(
            root,
            { ...sample, layers: { shape, cards: "outline", message: "tint" } },
            mode,
          );
          const values = [
            "plain",
            "field",
            "title",
            "card",
            "composer",
            "sheet",
            "message",
            "tail",
            "tile",
          ].map((k) => {
            const m = k === "tail" || k === "message";
            const style = getComputedStyle(
              find(m ? message : '[data-theme-part="' + k + '"]'),
            );
            return parseFloat(
              k === "tail"
                ? style.borderBottomRightRadius
                : style.borderTopLeftRadius,
            );
          });
          verify(shape, values.join(), radii.join());
        }
        for (const [i, ends] of (
          ["square", "round", "butt"] as const
        ).entries()) {
          const ink = (["text", "control", "action"] as const)[i]!;
          const width = ([1, 1.5, 2] as const)[i]!;
          window.paint(
            root,
            {
              ...sample,
              layers: {
                ...base,
                icons: { ends, weight: 2.2 },
                cards: "outline",
                "card-line": ink,
                "line-width": width,
              },
            },
            mode,
          );
          ref.style.border = width + "px solid var(--" + ink + ")";
          verify(
            ink,
            getComputedStyle(find(card), "::after").borderTop,
            expected.borderTop,
          );
          const icon = getComputedStyle(find(".lucide"));
          verify("ends", icon.strokeLinecap, ends);
          verify(
            "join",
            icon.strokeLinejoin,
            ends === "round" ? "round" : "miter",
          );
          verify("weight", icon.strokeWidth, "2.2px");
          verify(
            "tick",
            getComputedStyle(find(".lucide-check")).strokeWidth,
            "2px",
          );
        }
        for (const el of document.querySelectorAll("button")) checkFocus(el);
        verify(
          "answer",
          getComputedStyle(find(".theme-answer")).padding,
          "10px 12px 1px",
        );
        verify(
          "heading",
          getComputedStyle(find("h1")).textTransform,
          "uppercase",
        );
        verify(
          "author content",
          getComputedStyle(find("h2")).textTransform,
          "none",
        );
        for (const el of document.querySelectorAll(
          "[aria-pressed=true],[aria-current=true]",
        )) {
          verify(
            "selection",
            getComputedStyle(el, "::after").outline,
            expected.outline,
          );
        }
        ref.style.border = "2px solid var(--bad)";
        verify(
          "error",
          getComputedStyle(find("fieldset label"), "::after").borderTop,
          expected.borderTop,
        );
        version.glow = true;
        window.paint(
          root,
          { ...sample, layers: { ...base, cards: "hard", message: "tint" } },
          mode,
        );
        verify(
          "message glow",
          String(getComputedStyle(find(message)).boxShadow.includes("22px")),
          "true",
        );
        root.style.setProperty("--message-glow", "0 0 6px red");
        window.paint(
          root,
          { ...sample, layers: { ...base, cards: "hard", message: "neon" } },
          mode,
        );
        const glow = document.createElement("style");
        glow.textContent = '[data-theme-part="send"] {box-shadow:0 0 10px red}';
        document.head.append(glow);
        verify(
          "neon",
          String(getComputedStyle(find(message)).boxShadow.includes("14px")),
          "true",
        );
        verify(
          "send",
          String(
            getComputedStyle(
              find('[data-theme-part="send"]'),
            ).boxShadow.includes("2px 2px"),
          ),
          "true",
        );
        window.paint(root, null, mode);
        verify(
          "reset",
          getComputedStyle(find(card), "::after").content,
          "none",
        );
        return errors;
      },
      { mode, sample, cards, messages, card, message },
    );
    expect(failures).toEqual([]);
  });
}

test("accessibility media keep boundaries without decoration", async ({
  page,
  browserName,
}) => {
  await page.evaluate(
    (sample) =>
      window.paint(
        document.documentElement,
        {
          ...sample,
          versions: {
            dark: sample.versions.dark,
            light: { colours: sample.versions.light!.colours },
          },
          layers: { ...sample.layers, cards: "glass", message: "glass" },
        },
        "light",
      ),
    sample,
  );
  for (const part of [card, message, '[data-theme-part="bar"]'])
    await expect(page.locator(part).first()).toHaveCSS(
      "backdrop-filter",
      /blur/,
    );
  if (browserName === "chromium") {
    const session = await page.context().newCDPSession(page);
    await session.send("Emulation.setEmulatedMedia", {
      features: [{ name: "prefers-reduced-transparency", value: "reduce" }],
    });
    for (const part of [card, message, '[data-theme-part="bar"]'])
      await expect(page.locator(part).first()).toHaveCSS(
        "backdrop-filter",
        "none",
      );
    await session.detach();
  }
  for (const media of browserName === "chromium"
    ? ["forced", "print"]
    : ["print"]) {
    await page.emulateMedia(
      media === "print"
        ? { media: "print", forcedColors: "none" }
        : { forcedColors: "active" },
    );
    const errors = await page.evaluate(
      ({ sample, cards, messages, card, message }) => {
        const errors: string[] = [];
        for (const [i, c] of cards.entries()) {
          window.paint(
            document.documentElement,
            {
              ...sample,
              layers: {
                ...sample.layers,
                cards: c,
                message: messages[i % messages.length]!,
              },
            },
            "dark",
          );
          for (const selector of [card, message]) {
            const el = document.querySelector(selector)!;
            const style = getComputedStyle(el);
            const edge = getComputedStyle(
              el,
              selector === card ? "::after" : "::before",
            );
            if (
              style.boxShadow !== "none" ||
              style.backdropFilter !== "none" ||
              style.backgroundImage !== "none" ||
              edge.borderLeftStyle !== "solid" ||
              edge.borderTopWidth !== "1px"
            )
              errors.push(selector + " " + c);
          }
        }
        return errors;
      },
      {
        sample,
        cards: Object.keys(cards),
        messages: Object.keys(messages),
        card,
        message,
      },
    );
    expect(errors).toEqual([]);
  }
});

test("registers only signed-in fonts, paints fallback while waiting and after failure", async ({
  page,
}) => {
  let release!: () => void;
  const hold = new Promise<void>((resolve) => {
    release = resolve;
  });
  let requested = 0;
  await page.route("**/themes/fonts/*", async (r) => {
    requested++;
    if (requested === 1) await r.abort();
    else {
      await hold;
      await r.fulfill({ path: fontPath });
    }
  });
  const draw = async (signedIn: boolean) =>
    page.evaluate(
      ({ sample, signedIn }) => {
        const face = Object.values(sample.faces)[0]!;
        face.files.push({ font: "0".repeat(32), italic: true, weight: 900 });
        window.paint(document.documentElement, sample, "light", signedIn);
        const title = document.querySelector("h1")!;
        const context = document.createElement("canvas").getContext("2d")!;
        context.font = "20px " + getComputedStyle(title).fontFamily;
        const width = context.measureText("中文").width;
        return { width, family: getComputedStyle(title).fontFamily };
      },
      { sample, signedIn },
    );
  const initial = await draw(false);
  expect(requested).toBe(0);
  expect(initial.family).toContain("monospace");
  await draw(true);
  await page.evaluate(() => document.fonts.ready);
  expect(requested).toBe(1);
  await expect(page.locator("h1")).toBeVisible();
  const late = await draw(true);
  expect(late.family).toContain("HMDisplay");
  expect(late.width).toBe(initial.width);
  await expect.poll(() => requested).toBe(2);
  await expect(page.locator("h1")).toHaveText("ABC 中文");
  await expect(page.locator("h1")).toBeVisible();
  release();
  const result = await page.evaluate(async () => {
    await document.fonts.ready;
    const context = document.createElement("canvas").getContext("2d")!;
    context.font =
      "20px " + getComputedStyle(document.querySelector("h1")!).fontFamily;
    const width = context.measureText("中文").width;
    const status = Array.from(document.fonts).map((f) => [f.status, f.display]);
    window.paint(document.documentElement, null, "dark");
    return { width, status, count: document.fonts.size };
  });
  expect(result.status).toContainEqual(["loaded", "swap"]);
  expect(result.width).toBe(initial.width);
  expect(result.count).toBe(0);
  expect(requested).toBe(2);
});

test("scrolls a long list with every card treatment", async ({ page }) => {
  test.setTimeout(150000);
  const results = await page.evaluate(
    async ({ sample, kinds }) => {
      const root = document.documentElement;
      const list = document.createElement("section");
      list.style.cssText = "height:95vh;overflow:auto";
      document.body.replaceChildren(list);
      for (let i = 0; i < 100; i++) {
        const row = document.createElement("div");
        row.dataset.themePart = "card";
        row.style.cssText = "height:76px;margin:14px";
        row.textContent = "Item " + i;
        list.append(row);
      }
      const results: Record<
        string,
        { frames: number; ms: number; end: number; pageMs: number }
      > = {};
      for (const cards of ["baseline", ...kinds]) {
        window.paint(
          root,
          cards === "baseline"
            ? null
            : { ...sample, layers: { ...sample.layers, cards } },
          "light",
        );
        list.scrollTop = 0;
        const next = () =>
          new Promise<number>((resolve) => requestAnimationFrame(resolve));
        // Start once the newly selected style has painted.
        for (let i = 0; i < 15; i++) await next();
        // Measure an ordinary page scroll separately from traversing the
        // entire list at over two rows per frame.
        const pageStart = await next();
        for (let i = 1; i <= 40; i++) {
          list.scrollTop = Math.ceil((i * list.clientHeight) / 40);
          await next();
        }
        const pageMs = Math.round((await next()) - pageStart);
        list.scrollTop = 0;
        for (let i = 0; i < 15; i++) await next();
        const start = await next();
        const end = list.scrollHeight - list.clientHeight;
        let frames = 0;
        while (list.scrollTop < end && frames < 60) {
          list.scrollTop = Math.ceil((++frames * end) / 40);
          await next();
        }
        results[cards] = {
          frames,
          ms: Math.round((await next()) - start),
          end: list.scrollTop,
          pageMs,
        };
      }
      return results;
    },
    { sample, kinds: Object.keys(cards) },
  );
  console.log(JSON.stringify(results));
  for (const result of Object.values(results)) {
    expect(result.frames).toBe(40);
    expect(result.end).toBe(results.baseline!.end);
  }
});
