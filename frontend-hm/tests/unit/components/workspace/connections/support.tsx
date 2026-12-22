import { afterEach } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import type { ReactNode } from "react";

import {
  backFromChatApp,
  onSettingsPopState,
  syncSettingsLocation,
} from "@/components/workspace/settings/settings-dialog-store";
import { I18nProvider } from "@/core/i18n/context";
import { setLocaleInCookie } from "@/core/i18n/cookies";

export async function mount(children: ReactNode, zh = false) {
  const locale = zh ? "zh-CN" : "en-US";
  setLocaleInCookie(locale);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  // A language other than English is loaded on first use.
  await act(async () => {
    render(
      <I18nProvider initialLocale={locale} productName="Workbench">
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      </I18nProvider>,
    );
  });
  return client;
}

// What the product does as a whole around the page of a list.
window.addEventListener("popstate", onSettingsPopState);
/** Settings closed again, as for a page loaded anew. */
export function leaveAddress() {
  window.history.replaceState(null, "", "/");
  syncSettingsLocation();
}
afterEach(leaveAddress);

/** The title that Settings puts over a list's page. */
export const pageTitle = { current: document.createElement("h2") };
pageTitle.current.tabIndex = -1;
document.body.append(pageTitle.current);

/** The open page of one of the company's lists. */
export function listPage() {
  const page = document.querySelector<HTMLElement>("[data-connections-page]");
  if (!page) throw new Error("No list is open");
  return page;
}

/** Opens one of the company's lists and returns its page. */
export async function openList(name: string) {
  fireEvent.click(await screen.findByRole("button", { name }));
  return waitFor(listPage);
}

/** Back from a list's page to the Connections page. */
export async function leaveList() {
  await act(async () => {
    const moved = new Promise((done) =>
      window.addEventListener("popstate", done, { once: true }),
    );
    backFromChatApp();
    await moved;
  });
}

export const rowOf = (list: HTMLElement, name: string) =>
  [...list.querySelectorAll("li")].find(
    (item) => item.querySelector("bdi")?.textContent === name,
  )!;

/** What a low row says, part by part. */
export function readRow(list: HTMLElement, name: string) {
  const item = rowOf(list, name);
  const label = item.querySelector("bdi")!;
  const line = label.parentElement!.parentElement!.children[1];
  const state = [...(line?.children ?? [])].find(
    (part) => !part.querySelector("button"),
  );
  return {
    mark: label.nextElementSibling?.textContent ?? "",
    state: state?.textContent ?? "",
    links: [...(line?.querySelectorAll("button") ?? [])].map((link) => [
      link.textContent,
      link.getAttribute("aria-label"),
    ]),
    on: item.querySelector('[role="switch"]')?.getAttribute("aria-checked"),
    under: [...item.children].slice(1).map((part) => part.textContent),
  };
}
