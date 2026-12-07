import Link from "next/link";

import { BlockingPage } from "@/components/blocking-page";
import { Button } from "@/components/ui/button";
import { detectLocaleServer } from "@/core/i18n/server";
import { loadTranslations } from "@/core/i18n/translations";
import { getServerSideProductIdentity } from "@/core/product/server";
import { ProviderSupportLink } from "@/core/product/support-link";

export default async function NotFound() {
  const [locale, identity] = await Promise.all([
    detectLocaleServer(),
    getServerSideProductIdentity(),
  ]);
  const { blocking: copy, workspace } = await loadTranslations(
    locale,
    identity?.name ?? "",
  );
  return (
    <main className="flex min-h-dvh">
      <title>{copy.notFoundTitle}</title>
      <a className="workspace-skip-link" href="#missing-content">
        {workspace.skipToContent}
      </a>
      <BlockingPage
        id="missing-content"
        heading={copy.notFoundMessage}
        eyebrow={identity?.name}
        message={copy.notFoundDetail}
        support={
          identity?.provider && (
            <ProviderSupportLink provider={identity.provider} copy={copy} />
          )
        }
        action={
          <Button asChild className="min-h-11">
            <Link href="/">{copy.goToStart}</Link>
          </Button>
        }
      />
    </main>
  );
}
