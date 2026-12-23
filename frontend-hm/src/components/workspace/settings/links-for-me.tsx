import { Button } from "@/components/ui/button";
import { useAuth } from "@/core/auth/AuthProvider";
import { linkMoment, useOwnLinks } from "@/core/auth/own-links";
import { selectPasswordLinks } from "@/core/features/api";
import { useFeatures } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";

/** What administrators can do with the reader's account, and what they did. */
export function LinksForMe() {
  const { t, locale } = useI18n();
  const { user } = useAuth();
  const copy = t.ownLinks;
  // The workspace has asked already; this part must not cause another request.
  const open = useFeatures(selectPasswordLinks, { refetchOnMount: false }).data;
  const { links, failed, offered, refetch } = useOwnLinks(!!open);
  // Said to everybody: it is as true where nobody has a password.
  const listed = !!open && offered;
  const moment = (value: string | null) =>
    value && linkMoment(value, locale, copy);

  return (
    <section
      aria-labelledby="administrators-can"
      className="space-y-2 text-sm [overflow-wrap:anywhere]"
    >
      <h3 id="administrators-can" className="font-semibold">
        {copy.title}
      </h3>
      <p>{copy.cannot}</p>
      {user?.oauth_provider && <p>{copy.company}</p>}
      {listed && <p>{copy.about}</p>}
      {!listed ? null : links ? (
        links.length ? (
          <ul>
            {links.map((link) => (
              <li key={link.id} className="border-t py-2.5">
                <p>{copy.madeBy(link.made_by, moment(link.made_at))}</p>
                <p>
                  {link.state === "used"
                    ? copy.usedAt(moment(link.used_at))
                    : link.state === "open"
                      ? copy.notUsed
                      : link.state === "over"
                        ? copy.over
                        : null}
                </p>
              </li>
            ))}
          </ul>
        ) : (
          <p>{copy.none}</p>
        )
      ) : failed ? (
        <div role="alert" className="space-y-2">
          <p className="text-bad">{copy.notLoaded}</p>
          <Button variant="outline" onClick={() => void refetch()}>
            {t.login.retry}
          </Button>
        </div>
      ) : (
        <p role="status" className="text-muted-foreground">
          {t.common.loading}
        </p>
      )}
    </section>
  );
}
