import { Button } from "@/components/ui/button";
import { InstanceApiError } from "@/core/agent-instances/api";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";

export function unavailable(error: unknown) {
  return error instanceof InstanceApiError && [403, 404].includes(error.status);
}

export function AssignmentRefresh({ retry }: { retry: () => void }) {
  const { locale } = useI18n();
  const copy = assignmentPagesTranslations(locale);
  return (
    <div
      role="status"
      className="flex flex-wrap items-center gap-x-2 px-2 text-sm"
    >
      <span>{copy.refreshFailed}</span>
      <Button variant="link" onClick={retry}>
        {copy.retry}
      </Button>
    </div>
  );
}
