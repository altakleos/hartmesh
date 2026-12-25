import { Clock } from "lucide-react";
import Link from "next/link";

import { Button } from "@/components/ui/button";
import { synthURL } from "@/core/agent-instances/addresses";
import { useI18n } from "@/core/i18n/hooks";
import { nameList } from "@/core/i18n/name-list";

import { CONTROL, ROW, WORDS } from "./job-services";
import { useSynthStartCopy } from "./use-synth-start-copy";

/** When the person wants the work done, and the way to a task that does it then. */
export function TimeRow({
  words,
  synth,
  repeating,
  services,
}: {
  words: string;
  synth: string;
  /** Whether it has such a task; null as long as no synth can be given one. */
  repeating: boolean | null | undefined;
  /** The person's own services the job uses, which a task never does. */
  services: string[];
}) {
  const copy = useSynthStartCopy().card;
  const { locale } = useI18n();
  const said =
    repeating === null
      ? copy.notByItself(words)
      : repeating
        ? copy.repeats
        : copy.untilTask(words);
  return (
    <li className={ROW}>
      <span
        aria-hidden="true"
        className="bg-muted text-muted-foreground self-start rounded-md p-2"
      >
        <Clock className="size-4" />
      </span>
      <div className={WORDS}>
        <p className="font-medium">{copy.time}</p>
        <p className="text-muted-foreground">{said}</p>
        {repeating !== null && services.length > 0 && (
          <p className="text-muted-foreground">
            {copy.notYourOwn(nameList(services, locale, "disjunction"))}
          </p>
        )}
      </div>
      {repeating === false && (
        <Button asChild variant="outline" className={CONTROL}>
          <Link
            aria-label={`${copy.setTime}: ${words}`}
            href={synthURL(synth, {
              tab: "work",
              assignment: "new",
              when: "repeats",
            })}
          >
            {copy.setTime}
          </Link>
        </Button>
      )}
    </li>
  );
}
