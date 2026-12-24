import { type ReactNode, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { writeTextToClipboard } from "@/core/clipboard";
import { plain } from "@/core/i18n/unbroken";
import { firstName, lastDayText } from "@/core/people/accounts";
import type { MadeLink } from "@/core/people/links";

import { backFromChatApp } from "../settings-dialog-store";
import { WholeName } from "../whole-name";

import { usePeopleCopy } from "./copy";

/** A phone or a tablet that can hand a text to another app. */
const canSend = () =>
  typeof navigator.share === "function" &&
  window.matchMedia("(pointer: coarse)").matches;

/** What an administrator sends to somebody new, who then signs in alone. */
export function MessagePage({
  signIn,
}: {
  /** The company sign-in, where there is a single one that has a name. */
  signIn: string | null;
}) {
  const { copy, t } = usePeopleCopy();
  const product = t.pages.appName;
  const text = (name: string | null) =>
    copy.message.text(
      product,
      window.location.origin,
      name && t.login.continueWith(name),
    );
  return (
    <Message
      explains={copy.message.explains(product)}
      text={text(signIn)}
      shown={signIn && <WholeName name={signIn} text={text} />}
    />
  );
}

/** The only time a link is seen. */
export function LinkMessage({ link }: { link: MadeLink }) {
  const { copy, t, locale } = usePeopleCopy();
  const { person, kind } = link;
  const product = t.pages.appName;
  const { origin } = window.location;
  return (
    <Message
      explains={copy.message.explainsFor(firstName(person), product)}
      text={copy.message.withLink({
        kind,
        name: person.name && firstName(person),
        product,
        link: `${origin}/start#${link.key}`,
        date: lastDayText(link.lastDay, locale),
        address: origin,
        email: person.email,
      })}
    >
      <p className="text-muted-foreground max-w-xl">
        {copy.message.onlyNow}
        {link.another && (locale === "zh-CN" ? "" : " ") + copy.message.another}
      </p>
    </Message>
  );
}

function Message({
  explains,
  text,
  shown,
  children,
}: {
  explains: string;
  text: string;
  /** The same words, where the page breaks their lines in its own way. */
  shown?: ReactNode;
  children?: ReactNode;
}) {
  const { copy, t } = usePeopleCopy();
  const sent = plain(text);
  const [sends, setSends] = useState(canSend);
  const [copied, setCopied] = useState<boolean | null>(null);
  const copyButton = useRef<HTMLButtonElement>(null);
  return (
    <div className="flex flex-1 flex-col gap-4 text-sm">
      <p>{explains}</p>
      <p className="bg-accent max-w-xl rounded-[var(--card-radius)] p-4 whitespace-pre-wrap">
        {shown ?? text}
      </p>
      {children}
      <div className="mt-auto grid gap-3 md:max-w-60 [&>button]:h-auto [&>button]:whitespace-normal">
        {copied === false && (
          <p role="alert" className="text-bad">
            {t.clipboard.failedToCopyToClipboard}
          </p>
        )}
        {sends && (
          <Button
            onClick={() =>
              void navigator.share({ text: sent }).catch((error: unknown) => {
                // Closed without choosing an app, or pressed twice while the
                // sheet opens: nothing went wrong.
                const name = (error as Error | null)?.name;
                if (name === "AbortError" || name === "InvalidStateError")
                  return;
                copyButton.current?.focus();
                setSends(false);
              })
            }
          >
            {copy.message.send}
          </Button>
        )}
        <Button
          ref={copyButton}
          variant={sends ? "outline" : "default"}
          onClick={() => void writeTextToClipboard(sent).then(setCopied)}
        >
          {copied ? copy.message.copied : copy.message.copy}
        </Button>
        <Button variant="outline" onClick={backFromChatApp}>
          {copy.done}
        </Button>
        <span role="status" className="sr-only">
          {copied && copy.message.copied}
        </span>
      </div>
    </div>
  );
}
