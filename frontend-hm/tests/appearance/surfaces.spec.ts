import { expect, test, type Page } from "@playwright/test";

import { examples, install, sample } from "./renderer";

async function frame(page: Page) {
  await page.setContent(`<!doctype html><meta charset="utf-8"><style>
 body{margin:0;font:16px sans-serif}
 button,a{display:block;padding:0;color:inherit;min-height:44px;width:100%;border:0;background:transparent}
 main{height:100vh;position:relative}
 header{height:56px;box-sizing:border-box;border-bottom:1px solid}
 section{height:calc(100vh - 100px);overflow:auto}
 footer{background:var(--page);height:44px}
 aside{width:min(320px, 90vw);height:440px;display:flex;flex-direction:column}
 nav{flex:1;min-height:0;display:flex;flex-direction:column;gap:8px;overflow:auto}
 nav>div:first-child{flex:none}
 [data-sidebar=art]{display:none}
 </style>
 <main data-theme-part="page"><header data-theme-part="bar"><h1 style="margin:0">Heading</h1></header>
 <section><button id="first">First</button><div style="height:200vh"></div></section><footer>Always visible</footer></main>
 <aside data-theme-part="side"><nav><div><a href="#here" aria-current="page">Selected</a><a href="#second">Another</a></div><div data-sidebar="art" aria-hidden="true"></div></nav><button>Account</button></aside>
 <button data-theme-part="send">Send</button><div class="theme-message">Test</div>`);
  await install(page);
}

for (const mode of ["light", "dark"] as const) {
  test(
    "keeps frame art decorative and in the available space, " + mode,
    async ({ page }) => {
      const requests: string[] = [];
      page.on("request", (r) => requests.push(r.url()));
      await frame(page);
      const tree = await page.locator("body").ariaSnapshot();
      const failures = await page.evaluate(
        ({ examples, mode }) => {
          const root = document.documentElement;
          const find = (name: string) =>
            document.querySelector<HTMLElement>(name)!;
          const boxes = () =>
            [
              "main",
              "header",
              "section",
              "button",
              "footer",
              "aside",
              "nav",
              "nav a",
              "nav+button",
            ].map((s) => find(s).getBoundingClientRect().toJSON());
          const initial = JSON.stringify(boxes());
          const errors: string[] = [];
          const ref = document.createElement("div");
          document.body.append(ref);
          for (const rec of examples) {
            const v =
              mode === "dark"
                ? rec.versions.dark
                : (rec.versions.light ?? rec.versions.dark);
            window.paint(root, rec, mode);
            const check = (ok: boolean, key: string) => {
              if (!ok) errors.push(rec.id + " " + key);
            };
            const color = (css: string) => {
              ref.style.color = css;
              return getComputedStyle(ref).color;
            };
            const bar = getComputedStyle(find("header"));
            const side = getComputedStyle(find("aside"));
            const edge = getComputedStyle(find("header"), "::after");
            const page = getComputedStyle(find("main"));
            const art = find("[data-sidebar=art]");
            const pic = getComputedStyle(art, "::after");
            check(JSON.stringify(boxes()) === initial, "movement");
            check(
              side.backgroundColor === color(v.bar?.ground ?? v.colours.sunken),
              "side",
            );
            check(
              bar.backgroundColor === color(v.bar?.ground ?? "transparent"),
              "bar",
            );
            check(
              bar.backgroundImage.includes("data:image") === !!v.outline,
              "outline",
            );
            check(side.backgroundImage === bar.backgroundImage, "same outline");
            check(
              page.backgroundImage.includes("data:image") === !!v.pattern,
              "pattern",
            );
            check(
              page.backgroundImage.includes("radial-gradient") === !!v.clouds,
              "clouds",
            );
            check(
              page.backgroundImage.includes(color(v.wash ?? v.colours.page)),
              "wash",
            );
            check((pic.content !== "none") === !!v.picture, "picture");
            if (v.pattern)
              check(
                page.backgroundSize.startsWith(
                  v.pattern.width + "px " + v.pattern.height + "px",
                ),
                "tile",
              );
            if (v.outline)
              check(
                bar.backgroundRepeat ===
                  (v.outline.covers === "all" ? "repeat" : "repeat-x") &&
                  bar.backgroundSize ===
                    v.outline.width + "px " + v.outline.height + "px",
                "outline size",
              );
            if (v.bar) {
              check(
                bar.color === color(v.bar.text) && side.color === bar.color,
                "text",
              );
              check(
                getComputedStyle(find("nav a")).backgroundColor ===
                  color(v.bar.raised),
                "current",
              );
            }
            if (rec.layers["bar-line"] === "none" || v.edge)
              check(bar.borderBottomColor === color("transparent"), "bare");
            if (v.edge) {
              check(
                edge.backgroundSize ===
                  v.edge.width + "px " + v.edge.height + "px" &&
                  edge.pointerEvents === "none",
                "edge",
              );
              check(
                edge.height === v.edge.height + "px" &&
                  document.elementFromPoint(15, 58) === find("#first"),
                "first control",
              );
            }
            check(
              (getComputedStyle(find("h1")).textShadow !== "none") === !!v.glow,
              "glow",
            );
            check(
              (getComputedStyle(find('[data-theme-part="send"]')).boxShadow !==
                "none") ===
                !!v.glow,
              "send",
            );
            if (v.picture) {
              const list = find("nav>div");
              const nav = find("nav");
              for (const gap of [71, 72, 160, 0, 76, 240]) {
                list.style.height = nav.clientHeight - gap + "px";
                check(art.offsetHeight === gap, "free height " + gap);
                check(
                  (pic.content !== "none") === gap >= 72,
                  "threshold " + gap,
                );
                if (gap >= 72) {
                  check(
                    Math.abs(
                      parseFloat(pic.backgroundSize) -
                        Math.min(art.clientWidth - 32, (gap - 16) * 3),
                    ) < 1,
                    "fit",
                  );
                  check(
                    pic.backgroundPosition.includes("16px") &&
                      pic.backgroundPosition.includes("10px"),
                    "inset",
                  );
                  check(
                    pic.backgroundImage.includes("gradient") ===
                      (v.outline?.covers === "all"),
                    "fade",
                  );
                }
              }
              list.style.height = "1200px";
              check(
                pic.content === "none" && nav.scrollHeight === 1200,
                "overflow",
              );
              list.style.removeProperty("height");
            }
            window.paint(root, null, mode);
            check(
              !root
                .getAttributeNames()
                .some((s) => s.startsWith("data-paint-")) &&
                !root.style.cssText.includes("--paint-"),
              "reset",
            );
          }
          ref.remove();
          return errors;
        },
        { examples, mode },
      );
      expect(failures).toEqual([]);
      await page.evaluate(
        ({ sample, mode }) =>
          window.paint(document.documentElement, sample, mode),
        { sample, mode },
      );
      expect(await page.locator("body").ariaSnapshot()).toEqual(tree);
      await page.evaluate(() => {
        const el = document.querySelector("#first")!;
        el.addEventListener("click", () => el.setAttribute("data-hit", "true"));
      });
      await page.mouse.click(15, 58);
      await expect(page.locator("#first")).toHaveAttribute("data-hit", "true");
      expect(requests).toEqual([]);
    },
  );
}

test("encodes image content and removes effects in accessible media", async ({
  page,
  browserName,
}) => {
  await frame(page);
  const drawing =
    '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="8"><title>\' # % 茶"); bad</title><rect width="20" height="8" fill="#000"/></svg>';
  const value = await page.evaluate(
    async ({ sample, drawing }) => {
      const root = document.documentElement;
      const v = sample.versions.dark;
      v.pattern = { svg: drawing, width: 20, height: 8 };
      delete v.edge;
      window.paint(root, sample, "dark");
      const img = new Image();
      const url = root.style.getPropertyValue("--paint-pattern");
      img.src = url.slice(5, -2);
      await img.decode();
      return {
        url,
        width: img.naturalWidth,
        svg: document.querySelectorAll("svg,object,iframe").length,
        edge: getComputedStyle(document.querySelector("header")!, "::after")
          .borderBottomStyle,
      };
    },
    { sample, drawing },
  );
  expect(value).toEqual({
    url: 'url("data:image/svg+xml,' + encodeURIComponent(drawing) + '")',
    width: 20,
    svg: 0,
    edge: "double",
  });
  for (const option of browserName === "chromium"
    ? ["print", "forced"]
    : ["print"]) {
    await page.emulateMedia(
      option === "print"
        ? { media: "print" }
        : { media: "screen", forcedColors: "active" },
    );
    for (const sel of [
      "main",
      "header",
      "aside",
      "h1",
      ".theme-message",
      '[data-theme-part="send"]',
    ]) {
      const el = page.locator(sel);
      await expect(el).toHaveCSS("background-image", "none");
      await expect(el).toHaveCSS("box-shadow", "none");
      await expect(el).toHaveCSS("text-shadow", "none");
    }
    await expect(page.locator("[data-sidebar=art]")).toBeHidden();
  }
});

for (const zoom of [1, 1.1, 2]) {
  test(
    "continuous page background while scrolling at " + zoom,
    async ({ page }) => {
      await frame(page);
      await page.evaluate(
        ({ sample, zoom }) => {
          const root = document.documentElement;
          root.style.zoom = String(zoom);
          window.paint(root, sample, "light");
          const scroll = document.querySelector("section")!;
          const block = scroll.querySelector("div")!;
          block.style.height = "300vh";
          document.querySelector("main")!.style.height =
            innerHeight / zoom + "px";
          scroll.style.height = innerHeight / zoom - 100 + "px";
          scroll.scrollTop = 100;
        },
        { sample, zoom },
      );
      async function capture() {
        await page.evaluate(async () => {
          const el = document.querySelector("section")!;
          let n = 0,
            offset = -1;
          while (n < 15) {
            await new Promise(requestAnimationFrame);
            n = offset === el.scrollTop ? n + 1 : 0;
            offset = el.scrollTop;
          }
        });
        return page.screenshot({ animations: "disabled" });
      }
      const before = await capture();
      const offset = await page.evaluate(() => {
        const el = document.querySelector("section")!;
        el.scrollTop += 177;
        return el.scrollTop;
      });
      expect(offset).toBeGreaterThan(250);
      expect((await capture()).equals(before)).toBeTruthy();
    },
  );
}
