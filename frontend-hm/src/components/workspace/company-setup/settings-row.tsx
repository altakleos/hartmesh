import { Building2Icon } from "lucide-react";
import { useRouter } from "next/navigation";

import { useCompanyPage } from "@/core/first-page/company";

import { leaveSettingsThen } from "../settings/settings-dialog-store";

import { useCompanySetupCopy } from "./copy";

/** While the page for setting up is put away, Settings leads back to it. */
export function CompanyPageRow() {
  const page = useCompanyPage();
  return page.data?.away ? <Row page={page} /> : null;
}

function Row({ page }: { page: ReturnType<typeof useCompanyPage> }) {
  const router = useRouter();
  const { copy, product } = useCompanySetupCopy();
  return (
    <button
      type="button"
      disabled={page.away.isPending}
      onClick={() =>
        page.away.mutate(false, {
          onSuccess: () =>
            leaveSettingsThen(() => router.push("/workspace/setup")),
        })
      }
      className="control-target hover:bg-muted focus-visible:outline-ring flex min-h-11 w-full min-w-0 items-center gap-2 px-2 py-2.5 text-left md:rounded-lg md:py-2"
    >
      <Building2Icon
        aria-hidden="true"
        className="text-muted-foreground size-4 shrink-0"
      />
      <span className="min-w-0 flex-1">
        <span className="block truncate text-sm font-semibold">
          {copy.entry(product)}
        </span>
        <span className="text-muted-foreground block truncate text-xs">
          {page.away.isError ? copy.failed : copy.showAgain}
        </span>
      </span>
    </button>
  );
}
