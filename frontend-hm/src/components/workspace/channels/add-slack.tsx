import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/core/auth/AuthProvider";
import {
  reconcileChannels,
  useFollowDirectory,
  useSavingApps,
  useStartingApps,
} from "@/core/channels/hooks";
import { isOn } from "@/core/channels/provider-state";
import {
  leaveOtherWorkspace,
  slackOutcome,
  slackRefusal,
  slackReturnQuery,
  takeOtherWorkspace,
  type SlackOutcome,
  type SlackQuestion,
  type SlackReturned,
} from "@/core/channels/slack-app";
import type { ChannelProvider, ChatWorkspace } from "@/core/channels/types";

import { ActionDialog, WaitingButton } from "../connections/parts";
import { TextButton } from "../connections/provider-app";
import {
  backFromChatApp,
  closeSettingsLayers,
  replaceChatApp,
} from "../settings/settings-dialog-store";

import { AppSetup } from "./app-setup";
import type { Removed } from "./company-list";
import { useAppText } from "./copy";
import { FootBar, PackText, scrollerOf } from "./guide-parts";
import { addsAgain, offersSimplerWay, usesProviders } from "./labels";
import { LoadFailed } from "./parts";
import {
  DisconnectButton,
  OldApp,
  SimplerWay,
  SlackDetails,
} from "./slack-details";
import {
  ActQuestion,
  SwitchQuestion,
  useStillButton,
  useWayToSlack,
} from "./slack-questions";
import { Condition, isStopped, useSlackWords } from "./slack-words";

const READY = "company/slack/ready";

/**
 * Slack's page: the provider's app with one button, its details while it is in
 * use, or the company's own.
 */
export function SlackSetup({
  p,
  own,
  focusTitle,
  forget,
  removed,
}: {
  p: ChannelProvider;
  /** The steps for a company's own app were asked for. */
  own: boolean;
  focusTitle?: () => void;
  forget: () => void;
  /** Tells the list what became of the app that was in use. */
  removed: (how?: Removed["how"]) => void;
}) {
  const client = useQueryClient();
  const { user } = useAuth();
  const { say } = useAppText();
  const { begin } = useStartingApps();
  const saves = useSavingApps();
  const shared = p.shared_app;
  const query = slackReturnQuery(client, user?.id);
  // Of somebody who comes back, the answer is here before the list says that
  // the app is offered.
  const { data, isError, refetch } = useQuery({ ...query, enabled: !!shared });
  const [told, setTold] = useState<SlackOutcome>();
  // Somebody else was faster than what was asked for on this page.
  const [overtaken, setOvertaken] = useState(false);
  const tell = (outcome: SlackOutcome | undefined) => {
    setOvertaken(false);
    setTold(outcome);
  };
  const outcome = data?.returned?.outcome;
  useEffect(() => {
    if (!outcome) return;
    setOvertaken(false);
    setTold(slackOutcome(outcome));
    client.setQueryData<SlackReturned>(
      slackReturnQuery(client, user?.id).queryKey,
      (old) => old && { ...old, returned: null },
    );
  }, [outcome, client, user?.id]);
  const words = useSlackWords();
  const accounts = p.connected_count ?? 0;
  const again = addsAgain(p, own);
  const simpler =
    again ||
    offersSimplerWay(p, own) ||
    (isStopped(told) && !own && !p.configured);
  const open = shared?.state === "open" && !isStopped(told);
  const said = words.condition(told, accounts, simpler);
  const refusal = overtaken
    ? words.changed
    : // Where the button is gone, nobody is asked to try again.
      simpler && !open && told === "sign-in-unreachable"
      ? undefined
      : words.refusal(told, simpler && open);

  // A fault that ends, and what somebody else does, shows by itself.
  const theirs = usesProviders(p, own);
  useFollowDirectory(theirs && isOn(p) && !p.running);

  // Somebody else added it while this page was open.
  const [fresh] = useState(!p.configured);
  const added = fresh && !own && !!shared && isOn(p);
  useEffect(() => {
    if (added) closeSettingsLayers(() => replaceChatApp(READY));
  }, [added]);

  // Without a second way there is no page of its own for the company's app. An
  // offer that ends while somebody fills that page in does not take it away.
  const [offered, setOffered] = useState(!!shared);
  if (shared && !offered) setOffered(true);
  const nowhere = own && !offered;
  useEffect(() => {
    if (nowhere) replaceChatApp("company");
  }, [nowhere]);

  // A question that somebody answered stays until the page knows what came of
  // it: another read can say already that it is no longer open.
  const [answered, setAnswered] = useState<SlackQuestion>();
  const question = answered ?? data?.question;
  // The questions of this page. What was pressed gets the focus back.
  const [asking, setAsking] = useState<{
    act: "switch" | "back" | "disconnect";
  }>();
  const opener = useRef<HTMLElement>(null);
  const ask = (act: "switch" | "back" | "disconnect") => {
    opener.current = document.activeElement as HTMLElement | null;
    setAsking({ act });
  };
  const toTitle = () => requestAnimationFrame(() => focusTitle?.());
  const changed = () => {
    setAsking(undefined);
    setTold(undefined);
    setOvertaken(true);
    toTitle();
  };
  if (nowhere) return null;

  const takesOver = own && p.configured && shared?.in_use === "provider";
  const toOwn =
    shared?.own_offered === false
      ? undefined
      : () => {
          if (refusal) tell(undefined);
          replaceChatApp("company/slack/own");
        };
  const old = theirs && (
    <OldApp
      p={p}
      own={again && open ? undefined : toOwn}
      onBack={() => ask("back")}
      changed={changed}
      focusTitle={focusTitle}
    />
  );
  const disconnect = theirs && (
    <DisconnectButton onPress={() => ask("disconnect")} />
  );
  const page = simpler ? (
    <AddSlack
      p={p}
      closed={!open}
      condition={
        shared && shared.state !== "open"
          ? words.condition("sign-in-stopped", accounts)
          : said
      }
      sentence={again ? words.removed : undefined}
      refusal={refusal}
      tell={tell}
      own={theirs ? undefined : toOwn}
      old={old}
      disconnect={disconnect}
      focusTitle={focusTitle}
    />
  ) : (
    <>
      {!own && (said ?? refusal) && (
        <div role="alert" className="[overflow-wrap:anywhere]">
          {said ? <Condition {...said} /> : refusal}
        </div>
      )}
      {own && (!p.configured || takesOver) && (shared ?? isStopped(told)) && (
        <TextButton onClick={() => replaceChatApp("company/slack/setup")}>
          {open || (takesOver && shared.state !== "ended" && !shared.removed)
            ? say("Back to the simple way", "返回更简单的方式")
            : say("Back", "返回")}
        </TextButton>
      )}
      {theirs ? (
        <SlackDetails p={p} old={old} disconnect={disconnect} />
      ) : (
        <>
          {p.configured && shared?.in_use === "own" && open && (
            <SimplerWay
              p={p}
              held={saves.isSaving("slack")}
              onSwitch={() => ask("switch")}
            />
          )}
          <AppSetup
            key={p.provider}
            p={p}
            takesOver={takesOver}
            focusTitle={focusTitle}
            forget={forget}
            removed={removed}
          />
        </>
      )}
    </>
  );
  return (
    <>
      {isError && <LoadFailed again={() => void refetch()} />}
      {page}
      {question ? (
        <OtherWorkspace
          key={question.id}
          question={question}
          now={shared?.workspace}
          forget={forget}
          focusTitle={focusTitle}
          keep={() => setAnswered(question)}
          close={(outcome) => {
            client.setQueryData<SlackReturned>(query.queryKey, (old) =>
              old?.question?.id === question.id
                ? { ...old, question: null }
                : old,
            );
            setAnswered(undefined);
            if (outcome) tell(outcome);
          }}
        />
      ) : asking?.act === "switch" ? (
        <SwitchQuestion
          accounts={accounts}
          opener={opener}
          stopped={(reason) => {
            setAsking(undefined);
            tell(reason);
            toTitle();
          }}
          close={() => setAsking(undefined)}
        />
      ) : asking ? (
        <ActQuestion
          act={asking.act}
          p={p}
          opener={opener}
          changed={changed}
          close={() => setAsking(undefined)}
          done={() => {
            // A code that nobody has used yet ends with the app it was for.
            forget();
            if (asking.act === "back" && isOn(p)) begin("slack");
            removed(asking.act === "disconnect" ? "disconnected" : "own-app");
            // The question has an entry of its own, which goes first.
            closeSettingsLayers(backFromChatApp);
            setAsking(undefined);
            toTitle();
          }}
        />
      ) : null}
    </>
  );
}

/** One sentence and one button, or why there is none. */
function AddSlack({
  p,
  closed,
  condition,
  sentence,
  refusal,
  tell,
  own,
  old,
  disconnect,
  focusTitle,
}: {
  p: ChannelProvider;
  closed: boolean;
  condition: { title: string; text: string } | undefined;
  /** Why it is to be added, where it was there before. */
  sentence: string | undefined;
  refusal: string | undefined;
  tell: (told: SlackOutcome | undefined) => void;
  /** Leads to the steps for a company's own app, where that is offered. */
  own: (() => void) | undefined;
  old: ReactNode;
  disconnect: ReactNode;
  focusTitle?: () => void;
}) {
  const { say } = useAppText();
  const [tries, setTries] = useState(0);
  const button = useRef<HTMLButtonElement>(null);
  const pressedAt = useRef<number>(undefined);
  // What is said above the button does not push it away from under a finger.
  useLayoutEffect(() => {
    const element = button.current;
    const before = pressedAt.current;
    pressedAt.current = undefined;
    if (!element || before === undefined) return;
    const page = scrollerOf(element);
    if (page) page.scrollTop += element.getBoundingClientRect().top - before;
  }, [tries]);
  // The button that was pressed is gone where the answer takes it away.
  const had = useRef(!closed);
  // Before the dialog sees that the focus is lost, and takes it itself.
  useLayoutEffect(() => {
    if (had.current && closed && document.activeElement === document.body)
      focusTitle?.();
    had.current = !closed;
  }, [closed, focusTitle]);
  const { busy, go } = useWayToSlack((reason) => {
    pressedAt.current = button.current?.getBoundingClientRect().top;
    tell(reason);
    setTries((count) => count + 1);
  });
  const opening = say("Opening Slack…", "正在打开 Slack…");
  return (
    <div className="flex grow flex-col gap-4 [&_strong]:font-bold">
      <div className="flex flex-wrap items-center gap-2">
        {condition ? (
          <div role="alert" className="w-full">
            <Condition {...condition} />
          </div>
        ) : (
          <p className="min-w-0 [overflow-wrap:anywhere]">
            {sentence ?? (
              <PackText
                text={{
                  en: "Slack opens. Press **Allow**, and that's it.",
                  zh: "Slack 将打开。点击 **Allow** 即可。",
                }}
              />
            )}
          </p>
        )}
        {p.shared_app?.tested === false && (
          <Badge variant="outline" className="max-w-full whitespace-normal">
            {say("Not tested yet", "尚未测试")}
          </Badge>
        )}
      </div>
      {own && (
        <div className="max-w-xl border-t pt-3">
          <TextButton held={busy} onClick={own}>
            {say("Use your own Slack app instead", "改用自己的 Slack 应用")}
          </TextButton>
        </div>
      )}
      {old}
      <p role="status" className="sr-only">
        {busy ? opening : ""}
      </p>
      <FootBar>
        {refusal && (
          // Read out again when a second press ends the same way.
          <p key={tries} role="alert" className="[overflow-wrap:anywhere]">
            {refusal}
          </p>
        )}
        {closed ? (
          <Button
            key="done"
            type="button"
            variant="outline"
            onClick={backFromChatApp}
          >
            {say("Done", "完成")}
          </Button>
        ) : (
          <WaitingButton
            key="add"
            ref={button}
            type="button"
            className="h-auto whitespace-normal"
            busy={busy}
            onPress={() => void go()}
          >
            {busy ? opening : say("Add to Slack", "添加到 Slack")}
          </WaitingButton>
        )}
        {disconnect}
      </FootBar>
    </div>
  );
}

/** Asked before anything is changed. Every way out but "Use" is a Cancel. */
function OtherWorkspace({
  question,
  now,
  keep,
  close,
  forget,
  focusTitle,
}: {
  question: SlackQuestion;
  /** The one in use, where that is known. */
  now?: ChatWorkspace | null;
  /** Until `close`, whatever the server says of the question meanwhile. */
  keep: () => void;
  /** With why it could not be answered any more. */
  close: (outcome?: SlackOutcome) => void;
  forget: () => void;
  focusTitle?: () => void;
}) {
  const client = useQueryClient();
  const { say, common } = useAppText();
  const { begin } = useStartingApps();
  const { user } = useAuth();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [cancelled, setCancelled] = useState(false);
  const { id } = question.workspace;
  // Two can have one name: then Slack's own ID tells them apart.
  const [name] = useState(
    now?.name === question.workspace.name && now.id !== id
      ? `${question.workspace.name} (${id})`
      : question.workspace.name,
  );
  const words = useSlackWords();
  const { lost } = words;
  const toTitle = () => requestAnimationFrame(() => focusTitle?.());
  const { text, pressed, released } = useStillButton(busy, error);

  /** What became of an answer that was not heard, or came too late. */
  async function truth(refused: "app-changed" | "lost") {
    const { directory } = await reconcileChannels(client);
    const now =
      refused === "lost"
        ? await client
            .fetchQuery({ ...slackReturnQuery(client, user?.id), staleTime: 0 })
            .catch(() => undefined)
        : undefined;
    if (now?.question?.id === question.id) return "lost";
    const app = directory?.providers.find((x) => x.provider === "slack");
    if (
      app?.shared_app?.in_use === "provider" &&
      app.shared_app.workspace?.id === id
    )
      return undefined;
    return directory && (now ?? refused === "app-changed")
      ? "app-changed"
      : "lost";
  }
  function done() {
    forget();
    begin("slack");
    // The question has an entry of its own, which goes first.
    closeSettingsLayers(() => replaceChatApp(READY));
    close();
  }

  async function use() {
    keep();
    pressed();
    setBusy(true);
    setError("");
    let refused: SlackOutcome | "lost" | undefined;
    try {
      await takeOtherWorkspace(question.id);
    } catch (reason) {
      refused = slackRefusal(reason) ?? "lost";
    }
    if (refused === "lost" || refused === "app-changed")
      refused = await truth(refused);
    else await reconcileChannels(client);
    setBusy(false);
    if (refused === "app-changed") {
      close(refused);
      toTitle();
    } else if (refused === "lost") setError(lost);
    else if (refused) {
      const stopped = words.condition(refused, 0);
      setError(
        stopped
          ? `${stopped.title} ${stopped.text}`
          : (words.refusal(refused) ?? lost),
      );
    } else done();
  }
  async function cancel() {
    // Nothing here waits for it: as a rule the app in use was never touched.
    keep();
    setCancelled(true);
    toTitle();
    let refused: "app-changed" | "lost" | undefined;
    try {
      await leaveOtherWorkspace(question.id);
      close();
      return;
    } catch (reason) {
      const why = slackRefusal(reason);
      // Nor can they answer it later.
      if (why === "not-administrator") return close(why);
      refused = why === "app-changed" ? why : "lost";
    }
    if (refused === "app-changed") refused = await truth(refused);
    if (refused === "lost") {
      released();
      setError(lost);
      setCancelled(false);
    } else if (refused) close(refused);
    else {
      // An earlier "Use", here or in another window, was stored after all.
      toast(
        say(
          `Slack was already changed to ${name}. Everyone connects again.`,
          `Slack 已改为 ${name}。每个人需要重新连接。`,
        ),
      );
      done();
    }
  }
  if (cancelled) return null;
  return (
    <ActionDialog
      title={say("Use another Slack?", "使用另一个 Slack？")}
      confirm={say(`Use ${name}`, `使用 ${name}`)}
      pending={common.loading}
      destructive
      cancelBelow
      busy={busy}
      onConfirm={() => void use()}
      onClose={() => void cancel()}
    >
      <div ref={text} className="[overflow-wrap:anywhere]">
        <p>
          {say(
            `${name} is not the Slack you used before. Everyone connects again.`,
            `${name} 不是之前使用的 Slack。每个人需要重新连接。`,
          )}
        </p>
      </div>
      {error && <p role="alert">{error}</p>}
    </ActionDialog>
  );
}
