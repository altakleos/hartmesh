"use client";

import "@/styles/globals.css";

import { PageLoadError } from "@/components/page-load-error";
import { DEFAULT_LOCALE } from "@/core/i18n/locale";

export default function GlobalError({ retry }: { retry: () => void }) {
  return (
    <html lang={DEFAULT_LOCALE}>
      <body>
        <main className="flex min-h-dvh">
          <PageLoadError retry={retry} />
        </main>
      </body>
    </html>
  );
}
