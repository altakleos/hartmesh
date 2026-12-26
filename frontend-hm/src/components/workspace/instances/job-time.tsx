import { Clock } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef } from "react";

import { Button } from "@/components/ui/button";
import { synthURL } from "@/core/agent-instances/addresses";
import { mayGiveTask } from "@/core/agent-instances/presentation";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { nameList } from "@/core/i18n/name-list";
import type { useHasRepeating } from "@/core/synth-tasks/hooks";
import { leaving } from "@/core/threads/kept-draft";

import { CONTROL, ROW, WORDS } from "./job-services";
import { useSynthStartCopy } from "./use-synth-start-copy";

/** The synth whose form was opened from here: the way back leads to the row again. */
let leftFor: string | null = null;

/** When the person wants the work done, and the way to a task that does it then. */
export function TimeRow({
  words,
  synth,
  repeating,
  services,
}: {
  words: string;
  synth: string;
  /** Whether it has such a task, as far as that is known. */
  repeating: ReturnType<typeof useHasRepeating>;
  /** The person's own services the job uses, which a task never does. */
  services: string[];
}) {
  const copy = useSynthStartCopy().card;
  const { locale } = useI18n();
  const said =
    repeating === null
      ? copy.notByItself(words)
      : repeating === true
        ? copy.repeats
        : repeating === false
          ? copy.untilTask(words)
          : copy.youSaid(words);
  const { user } = useAuth();
  const router = useRouter();
  const href = synthURL(synth, {
    tab: "work",
    assignment: "new",
    when: "repeats",
  });
  const going = useRef(false);
  const here = useRef(false);
  const item = useRef<HTMLLIElement>(null);
  useEffect(() => {
    here.current = true;
    if (leftFor === synth) {
      leftFor = null;
      item.current?.scrollIntoView({ block: "center" });
    }
    return () => {
      here.current = false;
    };
  }, [synth]);
  /** What is attached to the message is kept, as before a sign-in. */
  async function go() {
    if (going.current) return;
    going.current = true;
    try {
      if ((await leaving()) && here.current) {
        leftFor = synth;
        router.push(href);
      }
    } finally {
      going.current = false;
    }
  }
  return (
    <li ref={item} className={ROW}>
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
      {repeating === false && mayGiveTask(user?.permissions) && (
        <Button asChild variant="outline" className={CONTROL}>
          <Link
            aria-label={`${copy.setTime}: ${words}`}
            href={href}
            onClick={(event) => {
              // Into another tab nothing here is left.
              if (
                event.metaKey ||
                event.ctrlKey ||
                event.shiftKey ||
                event.altKey
              )
                return;
              event.preventDefault();
              void go();
            }}
          >
            {copy.setTime}
          </Link>
        </Button>
      )}
    </li>
  );
}
