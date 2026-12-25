import { useTold, type Page, type Told } from "@/core/acts/told";
import { useI18n } from "@/core/i18n/hooks";
import { taskListsTranslations } from "@/core/i18n/locales/task-lists";

interface Said<Again> {
  text: string;
  /** It did not go through. */
  failed?: true;
  /** What to send once more, where that is the same request. */
  again?: Again;
}

/** What is said after Stop was pressed: that it failed, or how things are now. */
export function useStopTold<Again = never>(
  name: string,
  page: Page,
  {
    busy,
    tellEnd = false,
  }: {
    busy: boolean;
    /** Where the page does not say by itself that the work ended. */
    tellEnd?: boolean;
  },
) {
  const { t, locale } = useI18n();
  type Kept = Told<Said<Again>, Page>;
  const make = (said: Said<Again>, attempt?: string | null): Kept => ({
    of: page.of,
    attempt,
    lost: !!said.failed,
    onOver: !said.failed && attempt !== undefined,
    // A stop under way may never reach the work, so only its end counts.
    wished: () => false,
    said,
  });
  const newer = () =>
    make({ text: taskListsTranslations(locale).others.newerWork(name) });
  const nothing = (attempt?: string | null) =>
    make({ text: t.agentWork.stopNothing(name) }, attempt);
  const { said, tell } = useTold<Said<Again>, Page>(page, {
    busy,
    instead: ({ said: { failed }, attempt }, why) =>
      why === "replaced"
        ? newer()
        : failed && tellEnd
          ? nothing(attempt)
          : undefined,
  });
  return {
    said,
    clear: () => tell(null),
    newer: () => tell(newer()),
    nothing: (attempt?: string) => tell(nothing(attempt)),
    failed: (attempt?: string, said: Partial<Said<Again>> = {}) =>
      tell(
        make({ text: t.agentWork.stopFailed, ...said, failed: true }, attempt),
      ),
  };
}
