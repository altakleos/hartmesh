import { EyeIcon } from "lucide-react";

import { Button } from "@/components/ui/button";
import type { AskedAbout } from "@/core/who-can-see/answers";

import { useCompanySetupCopy } from "../company-setup/copy";
import { openWhoCanSee } from "../settings/who-can-see";

/** Button below a reply that used the privacy tool. */
export function OpenWhoCanSee({ about }: { about: AskedAbout }) {
  const { copy } = useCompanySetupCopy();
  return (
    <Button
      type="button"
      variant="outline"
      className="h-auto min-h-11 max-w-full self-start whitespace-normal sm:min-h-9"
      onClick={(event) =>
        openWhoCanSee(
          event.currentTarget,
          about === "models" ? "models" : undefined,
        )
      }
    >
      <EyeIcon aria-hidden />
      {copy.who.open}
    </Button>
  );
}
