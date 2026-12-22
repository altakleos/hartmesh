import { useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { useSlow } from "@/core/ai-models/hooks";
import {
  searchCache,
  searchesIn,
  type SearchRow,
  type Searches,
  useWebSearch,
} from "@/core/ai-models/web-search";
import { useAuth } from "@/core/auth/AuthProvider";
import { fill } from "@/core/connections/presentation";
import { useBranding } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import { webSearchCopy } from "@/core/i18n/locales/web-search";

import { modelSettingsCopy } from "./copy";
import { Notice } from "./notice";

export function useSearchCopy() {
  const { t, locale } = useI18n();
  const { providerName, supportURL } = useBranding();
  const words = modelSettingsCopy(locale);
  const company = words.company;
  const copy = webSearchCopy(locale);
  const provider = providerName ?? company.fallback;
  const name = (row: SearchRow) =>
    row.source === "builtin" ? copy.builtin : row.name;
  function source(row: SearchRow) {
    if (row.source === "builtin") return copy.none;
    if (row.source === "provider") return fill(copy.from, { provider });
    return row.last_four
      ? fill(copy.ending, { four: row.last_four })
      : copy.your;
  }
  function title(row: SearchRow) {
    return fill(row.last_four ? company.four : company.field, {
      name: row.name,
      four: row.last_four ?? "",
    });
  }
  const clock = (date: Date) =>
    date.toLocaleTimeString(locale, { hour: "numeric", minute: "2-digit" });
  const day = (date: Date) =>
    date.toLocaleDateString(locale, { month: "short", day: "numeric" });
  function since(when: string | null) {
    const date = new Date(when ?? NaN);
    if (!Number.isFinite(date.getTime())) return "";
    return (
      fill(
        date.toDateString() === new Date().toDateString()
          ? words.notices.today
          : words.notices.earlier,
        { time: clock(date), day: day(date) },
      ) + (locale === "zh-CN" ? "。" : ".")
    );
  }
  function history(row: SearchRow, detail = false, dataManaged = false) {
    const date = new Date(row.added_at ?? NaN);
    const added = Number.isFinite(date.getTime())
      ? fill(row.added_by ? company.by : company.date, {
          day: day(date),
          person: row.added_by ?? "",
        })
      : "";
    const tail =
      detail && row.last_four && fill(company.ends, { four: row.last_four });
    const label =
      row.state === "needs_replacing" && dataManaged
        ? fill(company.unreadable, { provider })
        : company.state[row.state];
    return [label, tail, added].filter(Boolean).join(" · ");
  }
  function status(data: Searches) {
    const chosen = data.rows.find((r) => r.id === data.chosen)!;
    const native = data.rows.find((r) => r.source === "builtin")!;
    const down =
      native.state !== "working" &&
      (chosen.source === "builtin" || chosen.state !== "working");
    const issue = down ? native : chosen;
    const sentence =
      issue.state === "working"
        ? null
        : down
          ? copy.nobody
          : issue.state === "needs_replacing"
            ? fill(words.lead.keyReplace, { modelProvider: issue.name })
            : fill(
                issue.state === "at_limit"
                  ? copy.limit
                  : issue.state === "not_answering"
                    ? copy.down
                    : copy.refused,
                { name: issue.name },
              );
    // When nobody can search, either of the two would end that.
    const about = [...new Set([issue, chosen])];
    return { chosen, issue, about, sentence, when: since(issue.since) };
  }
  return {
    locale,
    providerName,
    provider,
    supportURL,
    words,
    company,
    copy,
    name,
    source,
    status,
    title,
    history,
    clock,
    product: t.pages.appName,
  };
}

/** Use as the second line of the search row, with Retry outside its button. */
export function useSearchLead() {
  const { user } = useAuth();
  const query = useWebSearch();
  const client = useQueryClient();
  const slow = useSlow(query.isFetching, 3000);
  const { words, copy, provider, status, name, source } = useSearchCopy();
  if (!query.data || query.isError)
    return {
      text: query.isError
        ? words.load.searchFailed
        : slow
          ? words.load.slow
          : words.load.search,
      warning: query.isError,
      retry:
        query.isError || slow
          ? () =>
              client.resetQueries({
                queryKey: searchCache(user?.id ?? ""),
                exact: true,
              })
          : null,
    };
  const data = searchesIn(query.data);
  if (!data)
    return {
      text: fill(copy.from, { provider }),
      warning: false,
      retry: null,
    };
  const { chosen, sentence, when } = status(data);
  return {
    text: sentence
      ? [sentence, when].join(" ")
      : [name(chosen), source(chosen)].join(" · "),
    warning: !!sentence,
    retry: null,
  };
}

export function SearchNotice({
  data,
  add,
  replace,
  check,
  busy,
  checking,
  feedback,
}: {
  data: Searches;
  add: () => void;
  replace: () => void;
  check: (rows: SearchRow[]) => void;
  busy: boolean;
  checking: boolean;
  feedback: React.ReactNode;
}) {
  const { providerName, provider, supportURL, words, copy, status, company } =
    useSearchCopy();
  const { sentence, issue, about, chosen, when } = status(data);
  if (!sentence) return null;
  const restricted = data.provider_keeps_keys || !!data.problem;
  const own = chosen.source === "company";
  const broken = own && chosen.state === "needs_replacing";
  const refused = broken || (own && chosen.state === "refused");
  const needsAlternative =
    issue.source === "builtin" &&
    (chosen.source === "builtin" || (own && chosen.state === "not_answering"));
  const spare = needsAlternative && !restricted && data.offers.length > 0;
  const contact = chosen.source === "provider" || (needsAlternative && !spare);
  const link = contact && providerName && supportURL;
  const notices = words.notices;
  const hint =
    own && chosen.state === "at_limit"
      ? fill(copy.credit, { name: chosen.name })
      : broken
        ? restricted
          ? fill(company.unreadable, { provider })
          : company.state.needs_replacing
        : refused && restricted
          ? fill(notices.managed, { provider })
          : contact && !link
            ? providerName
              ? fill(notices.ask, { provider })
              : notices.askUnnamed
            : null;
  return (
    <Notice title={sentence}>
      <p>
        {when} {hint}
      </p>
      <div className="flex flex-wrap gap-2 [&_button]:px-2">
        {spare && (
          <Button type="button" onClick={add} disabled={busy}>
            {copy.add}
          </Button>
        )}
        {refused && !restricted && (
          <Button type="button" onClick={replace} disabled={busy}>
            {copy.replace}
          </Button>
        )}
        {link && (
          <Button asChild variant="outline">
            <a href={link} target="_blank" rel="noopener noreferrer">
              {fill(notices.contact, { provider })}
            </a>
          </Button>
        )}
        <Button
          type="button"
          variant="outline"
          aria-disabled={busy}
          onClick={() => check(about)}
        >
          {checking ? company.checking : notices.check}
        </Button>
      </div>
      {feedback}
    </Notice>
  );
}
