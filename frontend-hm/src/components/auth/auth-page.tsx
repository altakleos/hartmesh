"use client";

import type { ReactNode } from "react";

import { useI18n } from "@/core/i18n/hooks";
import { ProductLogo } from "@/core/product/context";

export function AuthPage({
  title,
  children,
}: {
  title?: string;
  children: ReactNode;
}) {
  const { t } = useI18n();

  return (
    <>
      <a className="workspace-skip-link" href="#auth-content">
        {t.workspace.skipToContent}
      </a>
      <main
        id="auth-content"
        tabIndex={-1}
        className="min-h-dvh px-6 pt-[clamp(2rem,12dvh,5rem)] pb-8 sm:pt-[clamp(3rem,18dvh,9rem)]"
      >
        <section className="mx-auto w-full max-w-[352px] space-y-4">
          {t.pages.appName && (
            <div className="mb-6 flex min-w-0 items-center gap-3 [&_img]:size-8 [&_img]:shrink-0">
              <ProductLogo />
              <p className="min-w-0 font-serif text-2xl leading-tight font-bold wrap-anywhere">
                {t.pages.appName}
              </p>
            </div>
          )}
          {title && (
            <h1 className="text-[22px] leading-tight font-semibold tracking-tight">
              {title}
            </h1>
          )}
          {children}
        </section>
      </main>
    </>
  );
}
