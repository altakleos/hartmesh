import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { writeTextToClipboard } from "@/core/clipboard";

import { backFromChatApp } from "../settings-dialog-store";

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
  const text = copy.message.text(
    product,
    window.location.origin,
    signIn && t.login.continueWith(signIn),
  );
  const [sends, setSends] = useState(canSend);
  const [copied, setCopied] = useState<boolean | null>(null);
  const copyButton = useRef<HTMLButtonElement>(null);
  return (
    <div className="flex flex-1 flex-col gap-4 text-sm">
      <p>{copy.message.explains(product)}</p>
      <p className="bg-accent max-w-xl rounded-[var(--card-radius)] p-4 whitespace-pre-wrap">
        {text}
      </p>
      <div className="mt-auto grid gap-3 md:max-w-60 [&>button]:h-auto [&>button]:whitespace-normal">
        {copied === false && (
          <p role="alert" className="text-bad">
            {t.clipboard.failedToCopyToClipboard}
          </p>
        )}
        {sends && (
          <Button
            onClick={() =>
              void navigator.share({ text }).catch((error: unknown) => {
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
          onClick={() => void writeTextToClipboard(text).then(setCopied)}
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
