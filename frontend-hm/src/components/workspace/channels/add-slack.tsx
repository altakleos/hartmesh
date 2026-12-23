import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/core/auth/AuthProvider";
import { reconcileChannels, useStartingApps } from "@/core/channels/hooks";
import { isOn } from "@/core/channels/provider-state";
import {
  leaveOtherWorkspace,
  slackOutcome,
  slackRefusal,
  slackReturnQuery,
  slackSignInAddress,
  takeOtherWorkspace,
  type SlackOutcome,
  type SlackQuestion,
  type SlackReturned,
} from "@/core/channels/slack-app";
import type { ChannelProvider } from "@/core/channels/types";
import { useBranding } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";

import { ActionDialog, WaitingButton } from "../connections/parts";
import { TextButton } from "../connections/provider-app";
import {
  backFromChatApp,
  closeSettingsLayers,
  replaceChatApp,
} from "../settings/settings-dialog-store";

import { AppSetup } from "./app-setup";
import { useAppText } from "./copy";
import { FootBar, PackText, scrollerOf } from "./guide-parts";
import { offersSimplerWay } from "./labels";
import { LoadFailed, Notice } from "./parts";

const READY = "company/slack/ready";
/** How long the button waits for a page of Slack that does not open. */
const OPENING_MS = 10_000;

const isStopped = (told: SlackOutcome | undefined) =>
  told === "sign-in-stopped" || told === "way-not-offered";

/** What is said of each thing that can come of the way to Slack. */
function useSlackWords() {
  const { say, product } = useAppText();
  const { t } = useI18n();
  const provider =
    useBranding().providerName ??
    say("your service provider", "你的服务提供方");
  /**
   * True until somebody acts on it: it stands in the page. `again`: the button
   * to press is there; with keys in use the page has none.
   */
  function condition(
    told: SlackOutcome | undefined,
    accounts: number,
    again = true,
  ) {
    switch (told) {
      case "approval":
        return {
          title: say("Waiting for approval", "等待批准"),
          text:
            say(
              "An owner of your Slack was asked. Slack tells you when it is approved.",
              "已向贵公司 Slack 的所有者发出请求。批准后 Slack 会通知你",
            ) +
            (again
              ? say(" Then press the button again.", "，然后请再次点击按钮。")
              : say("", "。")),
        };
      case "workspace-taken":
        return {
          title: say(
            "This Slack is already connected elsewhere.",
            "此 Slack 已在别处连接。",
          ),
          text: say(
            `It can belong to one ${product} only. Disconnect it there first, or ask ${provider}.`,
            `它只能属于一个 ${product}。请先在那里断开，或联系 ${provider}。`,
          ),
        };
      case "organisation":
        return {
          title: say(
            `${product} can't be added to a whole Slack organisation.`,
            `无法将 ${product} 添加到整个 Slack 组织。`,
          ),
          text: say(
            "Choose one workspace in Slack.",
            "请在 Slack 中选择一个工作区。",
          ),
        };
      case "sign-in-stopped":
      case "way-not-offered":
        return {
          title: say(
            `${product} can't be added to Slack right now.`,
            `目前无法将 ${product} 添加到 Slack。`,
          ),
          text:
            // Whoever disconnected Slack has no accounts that could be kept.
            (accounts
              ? say("Every account is kept. ", "所有账号都会保留。")
              : "") +
            say(
              `Ask ${provider} when it comes back.`,
              `请向 ${provider} 询问何时恢复。`,
            ),
        };
    }
  }
  /** Answers a press, or a return: it stands beside the button. */
  function refusal(told: SlackOutcome | undefined, again = true) {
    const press = again
      ? say(" Press the button again.", "请再次点击按钮。")
      : "";
    switch (told) {
      case "declined":
        return say(
          "Slack was not added. You pressed Cancel there.",
          "未添加 Slack。你在 Slack 中点击了取消。",
        );
      case "state-expired":
        return (
          say(
            "Slack was not added, because it took longer than 15 minutes.",
            "未添加 Slack，因为操作超过了 15 分钟。",
          ) + press
        );
      case "state-invalid":
        return (
          say(
            "Slack was not added, and nothing was changed.",
            "未添加 Slack，也未做任何更改。",
          ) + press
        );
      case "app-changed":
        return say(
          "Nothing was done, because this question is no longer open. This page shows how Slack is now.",
          "未执行任何操作，因为这个问题已失效。此页面显示的是 Slack 当前的状态。",
        );
      case "not-administrator":
        return t.connections.refusals["not-administrator"];
      case "sign-in-unreachable":
        return say(
          `Slack cannot be added right now, so nothing was changed. Try again in a few minutes. If it goes on, tell ${provider}.`,
          `目前无法添加 Slack，因此未做任何更改。请几分钟后重试。如果问题持续，请告知 ${provider}。`,
        );
    }
  }
  return { condition, refusal };
}

const Condition = ({ title, text }: { title: string; text: string }) => (
  <Notice title={title}>
    <p className="text-sm [overflow-wrap:anywhere]">{text}</p>
  </Notice>
);

/** Slack's set-up: the provider's app with one button, or the company's own. */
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
  removed: () => void;
}) {
  const client = useQueryClient();
  const { user } = useAuth();
  const { say } = useAppText();
  const shared = p.shared_app;
  const query = slackReturnQuery(client, user?.id);
  // Of somebody who comes back, the answer is here before the list says that
  // the app is offered.
  const { data, isError, refetch } = useQuery({ ...query, enabled: !!shared });
  const [told, setTold] = useState<SlackOutcome>();
  const outcome = data?.returned?.outcome;
  useEffect(() => {
    if (!outcome) return;
    setTold(slackOutcome(outcome));
    client.setQueryData<SlackReturned>(
      slackReturnQuery(client, user?.id).queryKey,
      (old) => old && { ...old, returned: null },
    );
  }, [outcome, client, user?.id]);
  const words = useSlackWords();
  const accounts = p.connected_count ?? 0;
  const simpler =
    offersSimplerWay(p, own) || (isStopped(told) && !own && !p.configured);
  const said = words.condition(told, accounts, simpler);
  const refusal = words.refusal(told, simpler);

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
  if (nowhere) return null;
  const page = simpler ? (
    <AddSlack
      p={p}
      closed={isStopped(told) || shared?.state !== "open"}
      condition={
        shared && shared.state !== "open"
          ? words.condition("sign-in-stopped", accounts)
          : said
      }
      refusal={refusal}
      tell={setTold}
      own={
        shared?.own_offered === false
          ? undefined
          : () => {
              if (refusal) setTold(undefined);
              replaceChatApp("company/slack/own");
            }
      }
      focusTitle={focusTitle}
    />
  ) : (
    <>
      {!own && (said ?? refusal) && (
        <div role="alert" className="[overflow-wrap:anywhere]">
          {said ? <Condition {...said} /> : refusal}
        </div>
      )}
      {own && !p.configured && (shared ?? isStopped(told)) && (
        <TextButton onClick={() => replaceChatApp("company/slack/setup")}>
          {shared?.state === "open" && !isStopped(told)
            ? say("Back to the simple way", "返回更简单的方式")
            : say("Back", "返回")}
        </TextButton>
      )}
      <AppSetup
        key={p.provider}
        p={p}
        focusTitle={focusTitle}
        forget={forget}
        removed={removed}
      />
    </>
  );
  return (
    <>
      {isError && <LoadFailed again={() => void refetch()} />}
      {page}
      {question && (
        <OtherWorkspace
          key={question.id}
          question={question}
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
            if (outcome) setTold(outcome);
          }}
        />
      )}
    </>
  );
}

/** One sentence and one button, or why there is none. */
function AddSlack({
  p,
  closed,
  condition,
  refusal,
  tell,
  own,
  focusTitle,
}: {
  p: ChannelProvider;
  closed: boolean;
  condition: { title: string; text: string } | undefined;
  refusal: string | undefined;
  tell: (told: SlackOutcome | undefined) => void;
  /** Leads to the steps for a company's own app, where that is offered. */
  own: (() => void) | undefined;
  focusTitle?: () => void;
}) {
  const client = useQueryClient();
  const { say } = useAppText();
  const [busy, setBusy] = useState(false);
  const [tries, setTries] = useState(0);
  const button = useRef<HTMLButtonElement>(null);
  const work = useRef<AbortController>(undefined);
  const pressedAt = useRef<number>(undefined);
  useLayoutEffect(() => () => work.current?.abort(), []);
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

  async function add() {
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
      pressedAt.current = button.current?.getBoundingClientRect().top;
      tell(reason);
      setTries((count) => count + 1);
      setBusy(false);
      if (reason !== "sign-in-unreachable") void reconcileChannels(client);
    }
  }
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
            <PackText
              text={{
                en: "Slack opens. Press **Allow**, and that's it.",
                zh: "Slack 将打开。点击 **Allow** 即可。",
              }}
            />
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
      <p role="status" className="sr-only">
        {busy ? opening : ""}
      </p>
      <FootBar>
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
          <>
            {refusal && (
              // Read out again when a second press ends the same way.
              <p key={tries} role="alert" className="[overflow-wrap:anywhere]">
                {refusal}
              </p>
            )}
            <WaitingButton
              key="add"
              ref={button}
              type="button"
              className="h-auto whitespace-normal"
              busy={busy}
              onPress={() => void add()}
            >
              {busy ? opening : say("Add to Slack", "添加到 Slack")}
            </WaitingButton>
          </>
        )}
      </FootBar>
    </div>
  );
}

/** Asked before anything is changed. Every way out but "Use" is a Cancel. */
function OtherWorkspace({
  question,
  keep,
  close,
  forget,
  focusTitle,
}: {
  question: SlackQuestion;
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
  const { workspace } = question;
  const lost = say("That did not work. Try again.", "操作未成功。请重试。");
  const words = useSlackWords();
  const toTitle = () => requestAnimationFrame(() => focusTitle?.());
  // What is said does not move the button away from under a pointer.
  const text = useRef<HTMLParagraphElement>(null);
  const pressedAt = useRef<number>(undefined);
  const confirm = () =>
    text.current
      ?.closest("[role=dialog]")
      ?.querySelector<HTMLElement>("[type=submit]");
  useLayoutEffect(() => {
    const button = confirm();
    const sheet = button?.closest<HTMLElement>("[role=dialog]");
    if (!button || !sheet || pressedAt.current === undefined) return;
    text.current?.nextElementSibling?.scrollIntoView?.({ block: "nearest" });
    const moved = () =>
      button.getBoundingClientRect().top - (pressedAt.current ?? 0);
    // With large text the whole window scrolls; else it stands in the middle.
    sheet.scrollTop += moved();
    sheet.style.marginTop = `${(parseFloat(sheet.style.marginTop) || 0) - moved()}px`;
  }, [busy, error]);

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
      app.shared_app.workspace === workspace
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
    pressedAt.current = confirm()?.getBoundingClientRect().top;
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
      refused = slackRefusal(reason) === "app-changed" ? "app-changed" : "lost";
    }
    if (refused === "app-changed") refused = await truth(refused);
    if (refused === "lost") {
      pressedAt.current = undefined;
      setError(lost);
      setCancelled(false);
    } else if (refused) close(refused);
    else {
      // An earlier "Use", here or in another window, was stored after all.
      toast(
        say(
          `Slack was already changed to ${workspace}. Everyone connects again.`,
          `Slack 已改为 ${workspace}。每个人需要重新连接。`,
        ),
      );
      done();
    }
  }
  if (cancelled) return null;
  return (
    <ActionDialog
      title={say("Use another Slack?", "使用另一个 Slack？")}
      confirm={say(`Use ${workspace}`, `使用 ${workspace}`)}
      pending={common.loading}
      destructive
      busy={busy}
      onConfirm={() => void use()}
      onClose={() => void cancel()}
    >
      <p ref={text} className="[overflow-wrap:anywhere]">
        {say(
          `${workspace} is not the Slack you used before. Everyone connects again.`,
          `${workspace} 不是之前使用的 Slack。每个人需要重新连接。`,
        )}
      </p>
      {error && <p role="alert">{error}</p>}
    </ActionDialog>
  );
}
