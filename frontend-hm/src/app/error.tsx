"use client";

import { PageLoadError } from "@/components/page-load-error";

export default function RootRouteError({ retry }: { retry: () => void }) {
  return (
    <main className="flex min-h-dvh">
      <PageLoadError retry={retry} />
    </main>
  );
}
