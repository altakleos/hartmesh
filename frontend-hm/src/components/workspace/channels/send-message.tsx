import { useRef, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import type { ChannelProvider } from "@/core/channels/types";

import { useAppText } from "./copy";
import { PackText } from "./guide-parts";

/**
 * Opens the address from the server: a web address in a new tab, which keeps this
 * page open, and one of an installed program in place.
 */
export function openApp(url: string) {
  const link = document.createElement("a");
  link.href = url;
  if (url.startsWith("https:")) {
    link.target = "_blank";
    link.rel = "noopener noreferrer";
  }
  document.body.append(link);
  link.click();
  link.remove();
}

/**
 * Copies within the press itself. A browser may forget the press while a
 * promise is awaited, and then refuses to open a new window.
 */
function copyNow(element: HTMLElement, text: string) {
  const selection = window.getSelection()!;
  selection.selectAllChildren(element);
  const give = (event: ClipboardEvent) => {
    event.clipboardData?.setData("text/plain", text);
    event.preventDefault();
  };
  document.addEventListener("copy", give);
  try {
    const copied = document.execCommand("copy");
    if (copied) selection.removeAllRanges();
    return copied;
  } catch {
    return false;
  } finally {
    document.removeEventListener("copy", give);
  }
}

/**
 * A message to send in a chat app: the text, one button that copies it and
 * opens the app where the server says how, and the way for another device.
 */
export function SendMessage({
  p,
  text,
  box,
  main,
  otherDevice,
  children,
}: {
  p: ChannelProvider;
  text: string;
  box: string;
  /** The button is what the page is for. */
  main?: boolean;
  otherDevice?: boolean;
  /** Stands between the message and the button. */
  children?: ReactNode;
}) {
  const { say } = useAppText();
  const name = p.display_name;
  const ref = useRef<HTMLElement>(null);
  // Copied and left at that, or copied and the app opened with it.
  const [copied, setCopied] = useState(false);
  const [opened, setOpened] = useState(false);
  const [refused, setRefused] = useState(false);
  function send(open?: string | null) {
    const done = () => {
      setRefused(false);
      if (!open) return setCopied(true);
      setOpened(true);
      openApp(open);
    };
    const element = ref.current!;
    if (copyNow(element, text)) return done();
    const refuse = () => {
      setCopied(false);
      setOpened(false);
      setRefused(true);
      element.focus();
      window.getSelection()?.selectAllChildren(element);
    };
    if (!navigator.clipboard) return refuse();
    void navigator.clipboard.writeText(text).then(done, refuse);
  }
  const copyIt = say("Copy the message", "复制消息");
  const done = say("Copied", "已复制");
  const elsewhere = !!(otherDevice && p.open && p.find);
  const status = (
    <span role="status" className={elsewhere ? "font-semibold" : "sr-only"}>
      {copied ? done : ""}
    </span>
  );
  return (
    <>
      <code
        ref={ref}
        tabIndex={-1}
        className={`${box} [overflow-wrap:anywhere] select-all`}
      >
        {text}
      </code>
      {children}
      <Button
        type="button"
        variant={main ? "default" : "outline"}
        className="h-auto max-w-full whitespace-normal"
        onClick={() => send(p.open)}
      >
        {p.open
          ? opened
            ? say(`Copied. Open ${name} again`, `已复制。再次打开 ${name}`)
            : say(`Copy and open ${name}`, `复制并打开 ${name}`)
          : copied
            ? done
            : copyIt}
      </Button>
      {refused && (
        <p role="alert">
          {say("Select the message and copy it.", "请选择并复制消息。")}
        </p>
      )}
      {!elsewhere && status}
      {elsewhere && (
        <p className="text-muted-foreground text-sm">
          {say(`${name} is on another device? `, `${name} 在另一台设备上？请`)}
          <button
            type="button"
            // The area for a finger reaches over the lines around, unseen.
            className="text-primary relative cursor-pointer underline underline-offset-2 before:absolute before:inset-x-0 before:-inset-y-3 before:content-['']"
            onClick={() => send()}
          >
            {copyIt}
          </button>
          {say(" and ", "，然后")}
          <PackText text={p.find!} />
          {say(".", "。")} {status}
        </p>
      )}
    </>
  );
}
