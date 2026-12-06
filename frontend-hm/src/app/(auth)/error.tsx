"use client";

import { PageLoadError } from "@/components/page-load-error";

export default function AuthError({ retry }: { retry: () => void }) {
  return <PageLoadError retry={retry} showSupport={false} />;
}
