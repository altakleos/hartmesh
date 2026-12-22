import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";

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

/** Opens one of the company's lists and returns its window. */
export async function openList(name: string) {
  fireEvent.click(await screen.findByRole("button", { name }));
  return screen.findByRole("dialog", { name });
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
