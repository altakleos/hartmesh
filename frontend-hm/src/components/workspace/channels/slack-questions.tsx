import { useQueryClient } from "@tanstack/react-query";
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";

import {
  channelConnectionsQueryKey,
  channelProviderQueryKey,
  reconcileChannels,
} from "@/core/channels/hooks";
import { isOn } from "@/core/channels/provider-state";
import {
  disconnectSlackApp,
  removeOldSlackKeys,
  returnToOldSlackApp,
  slackRefusal,
  slackSignInAddress,
  type SlackOutcome,
} from "@/core/channels/slack-app";
import type {
  ChannelConnection,
  ChannelProvider,
  ChannelProvidersResponse,
} from "@/core/channels/types";

import { ActionDialog } from "../connections/parts";

import { useAppText } from "./copy";
import { PackText } from "./guide-parts";
import { isStopped, useSlackWords } from "./slack-words";

/** How long the button waits for a page of Slack that does not open. */
const OPENING_MS = 10_000;

/** Leads to Slack in this window. `refused` hears why it did not. */
export function useWayToSlack(refused: (reason: SlackOutcome) => void) {
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  const work = useRef<AbortController>(undefined);
  useLayoutEffect(() => () => work.current?.abort(), []);
  // A browser can show this page again as it was when Slack opened.
  useEffect(() => {
    const back = (event: PageTransitionEvent) => {
      if (!event.persisted) return;
      setBusy(false);
      void reconcileChannels(client);
    };
    window.addEventListener("pageshow", back);
    return () => window.removeEventListener("pageshow", back);
  }, [client]);

  async function go() {
    const attempt = new AbortController();
    work.current = attempt;
    setBusy(true);
    try {
      const address = await slackSignInAddress(attempt.signal);
      if (attempt.signal.aborted) return;
      setTimeout(() => {
        if (!attempt.signal.aborted) setBusy(false);
      }, OPENING_MS);
      window.location.assign(address);
    } catch (error) {
      if (attempt.signal.aborted) return;
      const reason = slackRefusal(error) ?? "sign-in-unreachable";
      refused(reason);
      setBusy(false);
      if (reason !== "sign-in-unreachable") void reconcileChannels(client);
    }
  }
  return { busy, go };
}

/**
 * What a question comes to say does not move its button away from under a
 * pointer. `text` is the element before the place of the refusal.
 */
export function useStillButton(busy: boolean, error: string) {
  const text = useRef<HTMLDivElement>(null);
  const pressedAt = useRef<number>(undefined);
  const confirm = () =>
    text.current
      ?.closest("[role=dialog]")
      ?.querySelector<HTMLElement>("[type=submit]");
  useLayoutEffect(() => {
    const button = confirm();
    const sheet = button?.closest<HTMLElement>("[role=dialog]");
    if (!button || !sheet || pressedAt.current === undefined) return;
    const moved = () =>
      button.getBoundingClientRect().top - (pressedAt.current ?? 0);
    const hold = () => {
      text.current?.nextElementSibling?.scrollIntoView?.({ block: "nearest" });
      // With large text the whole window scrolls; else it stands in the middle.
      sheet.scrollTop += moved();
      sheet.style.marginTop = `${(parseFloat(sheet.style.marginTop) || 0) - moved()}px`;
    };
    hold();
    // It grew past the top of the screen: what it says scrolls inside instead.
    const above = 8 - sheet.getBoundingClientRect().top;
    if (above > 0) {
      sheet.style.maxHeight = `${sheet.offsetHeight - above}px`;
      hold();
    }
  }, [busy, error]);
  return {
    text,
    pressed: () => {
      pressedAt.current = confirm()?.getBoundingClientRect().top;
    },
    released: () => {
      pressedAt.current = undefined;
    },
  };
}

/** What an administrator does about the provider's app in use. */
export type SlackAct = "back" | "keys" | "disconnect";
const ACTS: Record<SlackAct, () => Promise<unknown>> = {
  back: returnToOldSlackApp,
  keys: removeOldSlackKeys,
  disconnect: disconnectSlackApp,
};

/** Whether it holds what was asked for, by whomever that was done. */
function stands(act: SlackAct, p: ChannelProvider | undefined) {
  const app = p?.configured ? p.shared_app : null;
  const provider = app?.in_use === "provider";
  switch (act) {
    case "back":
      // Beside an own app, one that is not offered is not spoken of any more.
      if (!provider) return p?.configured ? "done" : "changed";
      return app.kept ? "open" : "changed";
    case "keys":
      return !provider ? "changed" : app.kept ? "open" : "done";
    case "disconnect":
      return provider ? "open" : p?.configured ? "changed" : "done";
  }
}

/** How the entry looks after an act, for when the list cannot be read. */
function after(act: SlackAct, p: ChannelProvider): ChannelProvider {
  const app = p.shared_app!;
  if (act === "keys") return { ...p, shared_app: { ...app, kept: false } };
  const shared_app = { ...app, workspace: null, removed: false, kept: false };
  return act === "back"
    ? {
        ...p,
        connected_count: app.back_keeps_accounts ? p.connected_count : 0,
        shared_app: { ...shared_app, in_use: "own" },
      }
    : {
        ...p,
        configured: false,
        running: false,
        connected_count: 0,
        shared_app: { ...shared_app, in_use: null },
      };
}

/** Does it, and answers with what holds then: a lost answer is read again. */
export function useSlackActs() {
  const client = useQueryClient();
  // An answer was lost before: a refusal can mean that it was done then.
  const unheard = useRef(false);
  async function look(act: SlackAct) {
    const read = await reconcileChannels(client);
    return {
      ...read,
      now:
        read.directory?.enabled &&
        stands(
          act,
          read.directory.providers.find((x) => x.provider === "slack"),
        ),
    };
  }
  async function run(
    act: SlackAct,
  ): Promise<"done" | "changed" | "lost" | SlackOutcome> {
    let refused: SlackOutcome | undefined;
    let accepted = false;
    try {
      await ACTS[act]();
      accepted = true;
    } catch (error) {
      refused = slackRefusal(error);
      if (refused === "not-administrator") return refused;
    }
    const { now, accounts } = await look(act);
    if (accepted && !accounts && act === "disconnect")
      client.setQueryData<ChannelConnection[]>(
        channelConnectionsQueryKey,
        (old) => old?.filter((row) => row.provider !== "slack"),
      );
    // Whatever somebody else did since, this was done.
    if (accepted) {
      if (now) return "done";
      client.setQueryData<ChannelProvidersResponse>(
        channelProviderQueryKey,
        (old) =>
          old && {
            ...old,
            providers: old.providers.map((x) =>
              x.provider === "slack" && x.shared_app ? after(act, x) : x,
            ),
          },
      );
      return "done";
    }
    // An own app in use can be somebody else's doing, with other keys.
    if (now === "done" && act === "back" && refused && !unheard.current)
      return "changed";
    if (now === "done" || now === "changed") return now;
    unheard.current ||= !refused;
    return refused && refused !== "app-changed" ? refused : "lost";
  }
  return {
    run,
    isDone: async (act: SlackAct) => (await look(act)).now === "done",
  };
}

const Refusal = ({ children }: { children: ReactNode }) => (
  <p role="alert" className="[overflow-wrap:anywhere]">
    {children}
  </p>
);

/** Asked before the way to Slack, while the company's own app is in use. */
export function SwitchQuestion({
  accounts,
  opener,
  stopped,
  close,
}: {
  accounts: number;
  opener: RefObject<HTMLElement | null>;
  /** The provider's app cannot be added any more. */
  stopped: (reason: SlackOutcome) => void;
  close: () => void;
}) {
  const { say, product } = useAppText();
  const words = useSlackWords();
  const [error, setError] = useState("");
  const { busy, go } = useWayToSlack((reason) => {
    if (isStopped(reason)) stopped(reason);
    else setError(words.refusal(reason, false) ?? words.lost);
  });
  const { text, pressed } = useStillButton(busy, error);
  return (
    <ActionDialog
      title={say("Switch to the simpler way?", "切换到更简单的方式？")}
      confirm={say("Go on to Slack", "前往 Slack")}
      pending={say("Opening Slack…", "正在打开 Slack…")}
      cancelBelow
      busy={busy}
      returnFocus={opener}
      onConfirm={() => {
        pressed();
        setError("");
        void go();
      }}
      onClose={close}
    >
      <div ref={text} className="[overflow-wrap:anywhere] [&_strong]:font-bold">
        <p>
          <PackText
            text={{
              en: `${accounts ? "Everyone stays connected. " : ""}In each channel, type **/invite @${product}** once more.`,
              zh: `${accounts ? "所有人保持连接。" : ""}请在每个频道中再次输入 **/invite @${product}**。`,
            }}
          />
        </p>
      </div>
      {error && <Refusal>{error}</Refusal>}
    </ActionDialog>
  );
}

/** "Switch back" and "Disconnect Slack": asked, done, and shown as it is then. */
export function ActQuestion({
  act,
  p,
  opener,
  done,
  changed,
  close,
}: {
  act: "back" | "disconnect";
  p: ChannelProvider;
  opener: RefObject<HTMLElement | null>;
  done: () => void;
  /** Somebody else was faster, and it cannot be done any more. */
  changed: () => void;
  close: () => void;
}) {
  const { say, product } = useAppText();
  const words = useSlackWords();
  const { run, isDone } = useSlackActs();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [cancelled, setCancelled] = useState(false);
  // What it speaks of does not change while it is being done.
  const [shown, setShown] = useState(p);
  if (!busy && shown !== p) setShown(p);
  const { text, pressed } = useStillButton(busy, error);
  const alive = useRef(false);
  useLayoutEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  async function confirm() {
    pressed();
    setBusy(true);
    setError("");
    const told = await run(act);
    if (!alive.current) return;
    if (told === "done") return done();
    if (told === "changed") return changed();
    setBusy(false);
    setError(
      told === "sign-in-unreachable" && act === "disconnect"
        ? words.notDisconnected
        : told === "not-administrator"
          ? words.refusal(told)!
          : words.lost,
    );
  }
  async function cancel() {
    if (!error) return close();
    // What was not heard may have been stored since.
    setCancelled(true);
    const stored = await isDone(act);
    if (!alive.current) return;
    if (stored) done();
    else close();
  }

  const n = shown.connected_count ?? 0;
  const { removed, kept, state } = shown.shared_app ?? {};
  const back = act === "back";
  const who =
    n === 1
      ? say("the connected account is", "已连接的 1 个账号将")
      : say(`all ${n} accounts are`, `全部 ${n} 个账号将`);
  const leaves = removed
    ? n > 0 &&
      say(
        `${who[0]!.toUpperCase()}${who.slice(1)} disconnected.`,
        `${who}断开连接。`,
      )
    : say(
        `${product} leaves your company's Slack${n ? `, and ${who} disconnected` : ""}.`,
        `${product} 将离开贵公司的 Slack${n ? `，${who}断开连接` : ""}。`,
      );
  // A press on "Cancel" is answered at once; what it finds comes after.
  if (cancelled) return null;
  return (
    <ActionDialog
      title={
        back
          ? say("Switch back to your old Slack app?", "切换回旧的 Slack 应用？")
          : say("Disconnect Slack?", "断开 Slack？")
      }
      confirm={
        back
          ? say("Switch back", "切换回去")
          : say("Disconnect Slack", "断开 Slack")
      }
      pending={
        back
          ? say("Switching…", "正在切换…")
          : say("Disconnecting…", "正在断开连接…")
      }
      destructive={!back}
      cancelBelow
      busy={busy}
      returnFocus={opener}
      onConfirm={() => void confirm()}
      onClose={() => void cancel()}
    >
      <div ref={text} className="space-y-3 [overflow-wrap:anywhere]">
        {back ? (
          <p>
            {n > 0 &&
              (shown.shared_app?.back_keeps_accounts
                ? say("Everyone stays connected. ", "所有人保持连接。")
                : say(
                    `People who use ${product} in Slack will have to connect their accounts again. `,
                    `在 Slack 中使用 ${product} 的人需要重新连接自己的账号。`,
                  ))}
            {say(
              "It is still in the channels it was in.",
              "它仍在原来的频道中。",
            )}
          </p>
        ) : (
          <>
            <p>
              {[
                leaves,
                say("Conversations stay in Chats.", "对话仍保留在“对话”中。"),
                kept &&
                  say(
                    "The old app's keys are removed too.",
                    "旧应用的密钥也会移除。",
                  ),
              ]
                .filter(Boolean)
                .join(say(" ", ""))}
            </p>
            {isOn(shown) && !removed && state !== "ended" && (
              <p>
                {say(
                  "To stop for a while, switch Slack off instead.",
                  "如需暂停，请改为关闭 Slack。",
                )}
              </p>
            )}
          </>
        )}
      </div>
      {error && <Refusal>{error}</Refusal>}
    </ActionDialog>
  );
}
