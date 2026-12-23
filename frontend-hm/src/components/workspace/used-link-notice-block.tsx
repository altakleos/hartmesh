import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef } from "react";

import { Button } from "@/components/ui/button";
import { StatusBlock } from "@/components/ui/status-block";
import {
  confirmOwnLinks,
  linkDay,
  linkTime,
  NotOffered,
  useOwnLinks,
} from "@/core/auth/own-links";
import { useI18n } from "@/core/i18n/hooks";

/**
 * Tells somebody that a password was chosen for them with a link. It stays
 * until the server has said that it knows they read it.
 */
export function UsedLinkNoticeBlock() {
  const { t, locale } = useI18n();
  const copy = t.ownLinks;
  const client = useQueryClient();
  const { links, queryKey } = useOwnLinks();
  // Two presses can come before the first one shows.
  const sending = useRef(false);
  const button = useRef<HTMLButtonElement>(null);
  const { mutate, isPending, isError } = useMutation({
    mutationFn: confirmOwnLinks,
    // Without a connection it fails and says so, and does not wait for one.
    networkMode: "always",
    onSuccess: async (next) => {
      // A list that was asked for before this one still has the old news.
      await client.cancelQueries({ queryKey });
      // The button goes away: its focus must not get lost, nobody else's moves.
      const focused = document.activeElement === button.current;
      client.setQueryData(queryKey, next);
      if (focused && !next.some(({ notice }) => notice))
        document
          .getElementById("workspace-content")
          ?.focus({ preventScroll: true });
      void client.invalidateQueries({ queryKey: ["features"] });
    },
    // Pressing again cannot help: show what there is now.
    onError: (reason) =>
      reason instanceof NotOffered
        ? client.invalidateQueries({ queryKey })
        : undefined,
    onSettled: () => {
      sending.current = false;
    },
  });
  const news = links?.filter(({ notice }) => notice) ?? [];
  if (!news.length) return null;

  return (
    <StatusBlock
      kind="incomplete"
      role="status"
      className="text-foreground [&_svg]:text-warn m-4 max-h-[45dvh] shrink-0 overflow-y-auto [--spacing:4px]"
      title={news.map((link) => (
        <span key={link.id} className="block not-first:mt-2">
          {copy.used(
            link.used_at
              ? {
                  day: linkDay(link.used_at, locale),
                  time: linkTime(link.used_at, locale),
                }
              : null,
            link.made_by,
            link.made_at && linkDay(link.made_at, locale),
          )}
        </span>
      ))}
      action={
        <Button
          ref={button}
          variant="outline"
          aria-disabled={isPending}
          onClick={() => {
            if (sending.current) return;
            sending.current = true;
            mutate(news.map(({ id }) => id));
          }}
        >
          {copy.ok}
        </Button>
      }
    >
      <p>{copy.notYou}</p>
      {isError && (
        <p role="alert" className="text-bad mt-2">
          {copy.failed}
        </p>
      )}
    </StatusBlock>
  );
}
