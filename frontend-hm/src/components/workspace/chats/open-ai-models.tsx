import { useI18n } from "@/core/i18n/hooks";

import { openSettingsDialog } from "../settings/settings-dialog-store";

export function OpenAIModels() {
  const { t } = useI18n();
  return (
    <button
      type="button"
      className="control-target text-start font-medium whitespace-normal underline underline-offset-2"
      onClick={(event) => openSettingsDialog("aiModels", event.currentTarget)}
    >
      {t.aiModels.notices.open}
    </button>
  );
}
