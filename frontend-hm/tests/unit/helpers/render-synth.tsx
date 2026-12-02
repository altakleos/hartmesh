import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render } from "@testing-library/react";
import type { ReactNode } from "react";

import { FileActionLifetimeProvider } from "@/core/file-areas/file-action-lifetime";
import { I18nProvider } from "@/core/i18n/context";
import { setLocaleInCookie } from "@/core/i18n/cookies";

const clients: QueryClient[] = [];

/** Renders a synth screen with the providers every one of them needs. */
export function renderSynth(
  children: ReactNode,
  locale: "en-US" | "zh-CN" = "en-US",
) {
  setLocaleInCookie(locale);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  const tree = (content: ReactNode) => (
    <QueryClientProvider client={client}>
      <I18nProvider initialLocale={locale}>
        <FileActionLifetimeProvider>{content}</FileActionLifetimeProvider>
      </I18nProvider>
    </QueryClientProvider>
  );
  const view = render(tree(children));
  return {
    ...view,
    client,
    show: (content: ReactNode) => view.rerender(tree(content)),
  };
}

export function cleanSynth() {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
}
