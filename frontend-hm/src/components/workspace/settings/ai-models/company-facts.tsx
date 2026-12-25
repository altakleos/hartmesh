import {
  factsOf,
  type Known,
  nameOf,
  readLine,
  type Words,
} from "@/core/ai-models/companies";
import { fillEntry } from "@/core/connections/presentation";

import { CompanyList } from "./company-list";

/** What is known of each company, one under the other; what isn't is said, too. */
export function CompanyFacts({
  companies,
  words,
  dated = true,
}: {
  companies: Known[];
  words: Words;
  /** Whether the day the facts were read stands under them. */
  dated?: boolean;
}) {
  if (!companies.length) return null;
  const { copy } = words;
  const read =
    dated &&
    readLine(
      companies.map(({ company }) => company),
      words,
    );
  return (
    <div className="space-y-2 text-sm [overflow-wrap:anywhere]">
      <CompanyList
        companies={companies.map((known) => ({
          name: nameOf(known.company, copy),
          from:
            known.from === null
              ? null
              : fillEntry(known.maybe ? copy.facts.viaMaybe : copy.facts.via, {
                  company: known.from,
                }),
          facts: factsOf(known, words),
        }))}
      />
      {read && <p className="text-muted-foreground text-xs">{read}</p>}
    </div>
  );
}
