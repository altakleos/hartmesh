import { Clock } from "lucide-react";

import { ROW, WORDS } from "./job-services";
import { useSynthStartCopy } from "./use-synth-start-copy";

/** When the person wants the work done. Nothing can be pressed: no synth starts by itself yet. */
export function TimeRow({ words }: { words: string }) {
  const copy = useSynthStartCopy().card;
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
        <p className="text-muted-foreground">{copy.notByItself(words)}</p>
      </div>
    </li>
  );
}
