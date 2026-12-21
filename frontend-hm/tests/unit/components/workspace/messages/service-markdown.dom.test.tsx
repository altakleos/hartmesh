import { afterEach, describe, expect, it } from "@rstest/core";
import { cleanup, render, waitFor } from "@testing-library/react";

import {
  SERVICE_TEXT_LIMIT,
  ServiceMarkdown,
} from "@/components/workspace/messages/service-markdown";

afterEach(cleanup);

async function show(text: string) {
  const view = render(<ServiceMarkdown text={text} />);
  await waitFor(() => expect(view.container.textContent).not.toBe(""));
  return view.container;
}

describe("ServiceMarkdown", () => {
  it("renders the service's Markdown", async () => {
    const box = await show("Send **one** reply to:\n\n- the supplier");
    expect(box.querySelector('[data-streamdown="strong"]')?.textContent).toBe(
      "one",
    );
    expect(box.querySelector("li")?.textContent).toBe("the supplier");
  });

  it("keeps HTML as inert text", async () => {
    const box = await show(
      'Before <script>window.hit = 1</script> <b>bold</b> <img src="https://sample-mail.example/x.png" onerror="window.hit = 2"> after',
    );
    expect(box.querySelector("script, b, img, iframe")).toBeNull();
    expect(box.textContent).toContain("<script>window.hit = 1</script>");
    expect(box.textContent).toContain("<b>bold</b>");
    expect(box.textContent).toContain('onerror="window.hit = 2"');
  });

  it("shows an image's alt text and loads no image", async () => {
    const box = await show(
      "Look ![the invoice](https://sample-mail.example/a.png) and ![](https://sample-mail.example/b.png)",
    );
    expect(box.querySelector("img, picture, source")).toBeNull();
    expect(box.textContent).toContain("the invoice");
    expect(box.innerHTML).not.toContain("sample-mail.example");
  });

  it("shows each link's own address beside its words", async () => {
    const box = await show("Read [ok](https://a.example/terms) first.");
    const link = box.querySelector("a");
    expect(link?.getAttribute("href")).toBe("https://a.example/terms");
    expect(link?.textContent).toBe("https://a.example/terms");
    expect(box.textContent).toContain("ok (https://a.example/terms)");
  });

  it("shows an address once when the words are the address", async () => {
    const box = await show("See https://a.example/terms now.");
    expect(box.querySelectorAll("a")).toHaveLength(1);
    expect(box.textContent).toBe("See https://a.example/terms now.");
  });

  it("links only to an absolute web address", async () => {
    const box = await show(
      "[click](javascript:alert(1)) [here](/workspace/settings) [top](#top) [mail](mailto:a@b.example)",
    );
    expect(box.querySelector("a")).toBeNull();
    expect(box.textContent).toContain("click");
    expect(box.textContent).not.toContain("javascript:");
    expect(box.textContent).toContain("here (/workspace/settings)");
    expect(box.textContent).toContain("mail (a@b.example)");
  });

  it("keeps the final instruction when supplementary characters fit", async () => {
    const text = "🟢".repeat(SERVICE_TEXT_LIMIT / 2) + " Confirm the date";
    expect((await show(text)).textContent).toBe(text);
  });

  it("clips after the last complete Unicode character", async () => {
    const text = "a".repeat(SERVICE_TEXT_LIMIT - 1) + "🟢";
    expect((await show(text + "b")).textContent).toBe(text + "…");
  });

  it("bounds a very long message", async () => {
    const box = await show("word ".repeat(20_000));
    const shown = box.textContent ?? "";
    expect(shown.length).toBeLessThanOrEqual(SERVICE_TEXT_LIMIT + 1);
    expect(shown.trimEnd().endsWith("…")).toBe(true);
  });
});
