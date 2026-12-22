import { useQueryClient } from "@tanstack/react-query";
import { useLayoutEffect, useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { GatewayApiError } from "@/core/api/errors";
import { useAuth } from "@/core/auth/AuthProvider";
import {
  connectChannelProvider,
  getChannelConnectStatus,
  listChannelConnections,
} from "@/core/channels/api";
import type { Ticket } from "@/core/channels/code-store";
import {
  reconcileChannels,
  useFollowDirectory,
  useStartingApps,
  withDeadline,
} from "@/core/channels/hooks";
import type { ChannelConnection, ChannelProvider } from "@/core/channels/types";

import {
  backFromChatApp,
  openChatApp,
} from "../settings/settings-dialog-store";

import { useAppText } from "./copy";
import { FootBar } from "./guide-parts";
import { CompanyButton, Notice } from "./parts";
import { RemoveLink } from "./remove-link";
import { openApp, SendMessage } from "./send-message";

type Props = {
  p: ChannelProvider;
  rows: ChannelConnection[];
  connecting: boolean;
  pendingList?: boolean;
  ticket?: Ticket;
  update: (ticket?: Ticket) => void;
  focusTitle?: () => void;
  /** Says once that the person already asked to connect, on another page. */
  take?: () => boolean;
};
function fingerprint(row: ChannelConnection) {
  return JSON.stringify([row.id, row.connected_at]);
}
export function PersonalApp({
  p,
  rows,
  connecting,
  pendingList,
  ticket,
  update,
  focusTitle,
  take,
}: Props) {
  const {
    say,
    zh,
    product,
    group,
    threaded,
    account,
    gone,
    common,
    retry,
    time,
    waiting,
  } = useAppText();
  const client = useQueryClient();
  const id = p.provider,
    name = p.display_name;
  const [groupName, setGroupName] = useState("");
  const [busy, setBusy] = useState(false),
    [problem, setProblem] = useState("");
  const [result, setResult] = useState(""),
    [removed, setRemoved] = useState<{ title: string; index: number }>();
  const displayRows: (ChannelConnection | null)[] = [...rows];
  if (removed) displayRows.splice(removed.index, 0, null);
  const admin = useAuth().user?.system_role === "admin";
  const off = !p.withdrawn && p.configured && p.switched_on === false;
  const unset = !p.withdrawn && !p.configured && !pendingList;
  const stopped = !p.running || !!p.withdrawn || off || unset;
  // Just switched on: it has its time to sign in before this is a fault.
  const { isStarting } = useStartingApps();
  const starting =
    !p.running && !p.withdrawn && !off && !unset && isStarting(p.provider);
  /** Why no code can work any more, whatever time it has left. */
  const dead = pendingList
    ? undefined
    : off
      ? "off"
      : unset || p.withdrawn
        ? "removed"
        : undefined;
  const [ended, setEnded] = useState<{
    why: "time" | "off" | "removed";
    empty: boolean;
  }>();
  useFollowDirectory(!pendingList && (!!ticket || stopped));
  const [lost, setLost] = useState(false);
  const [retryRead, setRetryRead] = useState(0);
  const active = useRef(false);
  useLayoutEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
    };
  }, []);
  const [validated, setValidated] = useState("");
  const steps = useRef<HTMLParagraphElement>(null);
  const currentCode = ticket?.code && ticket.attempt === validated;
  useEffect(() => {
    if (connecting && currentCode)
      steps.current?.focus({ preventScroll: true });
  }, [connecting, currentCode]);
  const tryIt = useRef<HTMLHeadingElement>(null);
  // What was pressed goes with the wait: the focus moves to what came instead.
  useLayoutEffect(() => {
    const heading = tryIt.current;
    if (result && heading && document.activeElement?.contains(heading))
      heading.focus({ preventScroll: true });
  }, [result]);
  const callbacks = useRef({ account, update, p });
  useEffect(() => {
    callbacks.current = { account, update, p };
  });
  useEffect(() => {
    if (!ticket) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const expire = setTimeout(
      () => {
        setValidated("");
        if (ticket.code) callbacks.current.update({ ...ticket, code: "" });
      },
      Math.max(0, ticket.until - Date.now()),
    );
    async function poll(current: Ticket) {
      // An account may have connected just before the code ended.
      const final = !!dead || Date.now() >= current.until;
      const why = dead ?? "time";
      try {
        const receipt = await withDeadline(
          (signal) => getChannelConnectStatus(id, current.attempt, signal),
          8000,
        );
        if (controller.signal.aborted) return;
        if (!receipt.connection_id && !final) setValidated(current.attempt);
        if (receipt.connection_id || final) {
          const latest = await withDeadline(listChannelConnections, 8000);
          if (controller.signal.aborted) return;
          const row = latest.find(
            (r) =>
              r.provider === id &&
              r.id === receipt.connection_id &&
              r.status === "connected",
          );
          if (row || final) {
            const cb = callbacks.current;
            if (row) {
              setRemoved(undefined);
              setResult(cb.account(row, cb.p).title);
            } else {
              const changed = latest.some(
                (x) =>
                  x.provider === id &&
                  x.status === "connected" &&
                  !current.previous.includes(fingerprint(x)),
              );
              setEnded({ why, empty: !receipt.connection_id && !changed });
            }
            cb.update();
            void reconcileChannels(client);
            return;
          }
        }
        setLost(false);
      } catch {
        if (controller.signal.aborted) return;
        setLost(true);
        if (final) {
          setEnded({ why, empty: false });
          callbacks.current.update();
          return;
        }
      }
      timer = setTimeout(
        () => void poll(current),
        Math.min(2000, Math.max(0, current.until - Date.now())),
      );
    }
    void poll(ticket);
    return () => {
      controller.abort();
      clearTimeout(timer);
      clearTimeout(expire);
    };
  }, [ticket, id, client, retryRead, dead]);
  // The code and its steps are gone, and with them what held the focus.
  useLayoutEffect(() => {
    if (
      connecting &&
      (dead ?? ended) &&
      document.activeElement === document.body
    )
      focusTitle?.();
    // Only when the wait ends.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [connecting, dead, ended]);
  async function issue() {
    if (ticket) {
      openChatApp(id + "/connect");
      return;
    }
    setProblem("");
    setBusy(true);
    setLost(false);
    try {
      const response = await withDeadline(
        (signal) =>
          connectChannelProvider(id, { signal, groupName: groupName.trim() }),
        15000,
      );
      if (!active.current) return;
      if (!response.attempt_id) throw new Error();
      setValidated(response.attempt_id);
      update({
        group: groupName.trim(),
        previous: rows.map(fingerprint),
        attempt: response.attempt_id,
        code: response.code,
        until: Date.now() + response.expires_in * 1000,
      });
      setResult("");
      setEnded(undefined);
      if (!connecting) openChatApp(id + "/connect");
    } catch (e) {
      if (!active.current) return;
      await reconcileChannels(client);
      const value = e instanceof GatewayApiError ? e.params.expiry : null;
      if (typeof value === "string" && Number.isFinite(Date.parse(value))) {
        const end = time(Date.parse(value));
        setProblem(
          say(
            `Too many codes are waiting. The first runs out at ${end}; then you can get a new one.`,
            `等待中的验证码过多。第一个验证码将在 ${end} 过期，届时可获取新验证码。`,
          ),
        );
      } else
        setProblem(
          e instanceof GatewayApiError && e.status === 409
            ? say(
                `${name} was changed a moment ago. No code was made.`,
                `${name} 刚刚发生了更改。未生成验证码。`,
              )
            : say("A code could not be made.", "无法生成验证码。"),
        );
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    // A group can be named first, so there the page waits for the press.
    if (
      connecting &&
      !stopped &&
      take?.() &&
      !ticket &&
      !p.proactive_group_notifications
    )
      void issue();
    // Once, when the app can be connected.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [connecting, stopped]);
  const actions = stopped ? null : (
    <>
      {problem && <p role="alert">{problem}</p>}
      {p.proactive_group_notifications && !ticket && (
        <label>
          {say(
            "Group for task messages (optional)",
            "接收任务消息的群组（可选）",
          )}
          <Input
            maxLength={256}
            value={groupName}
            onChange={(e) => setGroupName(e.target.value)}
          />
        </label>
      )}
      <Button
        className="h-auto whitespace-normal"
        variant={rows.length ? "outline" : "default"}
        disabled={busy}
        onClick={() => void issue()}
      >
        {busy
          ? common.loading
          : problem
            ? retry
            : ended
              ? say("Get a new code", "获取新验证码")
              : ticket
                ? waiting
                : rows.length
                  ? say("Connect another account", "连接其他账号")
                  : say(`Connect ${name}`, `连接 ${name}`)}
      </Button>
    </>
  );
  const action = actions && (
    <div className="bg-background mt-auto grid gap-2 border-t py-3">
      {actions}
    </div>
  );
  const outcome = result
    ? say(`Connected: ${result}.`, `已连接：${result}。`)
    : "";
  const waitLine = say(
    `Waiting for your message in ${name}…`,
    `正在等待你在 ${name} 中发送消息…`,
  );
  const [announcement, announce] = useState("");
  const cut = dead && connecting && !!(ticket ?? ended);
  const cutTitle =
    dead === "off"
      ? say(
          `${name} was switched off for your company.`,
          `你的公司已关闭 ${name}。`,
        )
      : say("This code no longer works.", "此验证码已失效。");
  const endedTitle =
    ended?.why === "time"
      ? say("This code has run out.", "验证码已过期。")
      : say("This code no longer works.", "此验证码已失效。");
  const line =
    outcome ||
    (cut
      ? cutTitle
      : connecting && currentCode
        ? waitLine
        : ended
          ? endedTitle
          : "");
  useEffect(() => {
    announce(line);
  }, [line]);
  const live = (
    <span
      role="status"
      aria-atomic="true"
      className={
        result
          ? "bg-accent before:bg-primary flex items-center gap-2.5 rounded-xl p-3 font-semibold before:size-2.5 before:shrink-0 before:rounded-full"
          : "sr-only"
      }
    >
      {announcement}
    </span>
  );
  const bot = p.bot_name ?? product;
  const writeTo = say(
    `Write to ${bot} in ${name}`,
    `在 ${name} 中向 ${bot} 发送消息`,
  );
  const success = result && (
    <section className="flex flex-col gap-2">
      <h3 ref={tryIt} tabIndex={-1} className="font-semibold">
        {say("Try it now", "现在试一试")}
      </h3>
      <p>{say(`${writeTo}, for example:`, `${writeTo}，例如：`)}</p>
      <SendMessage
        p={p}
        text={say("What can you help me with?", "你能帮我做什么？")}
        box="bg-muted rounded-lg p-3 font-sans"
      >
        <p className="text-muted-foreground">
          {threaded(id) &&
            say(
              "The answer comes as a reply under your message. To go on, reply there. ",
              "回答会以回复的形式出现在你的消息下方。要继续对话，请在那里回复。",
            )}
          {say(
            "The conversation is in Chats here too.",
            "此对话也会显示在这里的聊天中。",
          )}
        </p>
      </SendMessage>
    </section>
  );
  const expiryNotice = ended && !dead && (
    <div className="bg-warn-bg rounded-xl p-3">
      <span aria-hidden="true">{endedTitle}</span>
      {ended.empty && (
        <p>
          {ended.why === "time"
            ? say(
                "A code works for 10 minutes. Nothing was connected.",
                "验证码有效期为 10 分钟。未连接任何账号。",
              )
            : say("Nothing was connected.", "未连接任何账号。")}
        </p>
      )}
    </div>
  );
  const askAdmin = say("Ask an administrator.", "请咨询管理员。");
  if (cut)
    return (
      <>
        {live}
        <Notice title={cutTitle}>
          <div className="space-y-2 text-sm">
            {ended && (ended.empty || !admin) && (
              <p>
                {!ended.empty
                  ? null
                  : dead === "off"
                    ? say("Nothing was connected.", "未连接任何账号。")
                    : say(
                        `${name} is not set up here any more, so nothing was connected.`,
                        `${name} 已不在此设置，因此未连接任何账号。`,
                      )}
                {!admin && (zh ? "" : " ") + askAdmin}
              </p>
            )}
            {admin && <CompanyButton />}
          </div>
        </Notice>
        <Button
          variant="outline"
          onClick={() => {
            setEnded(undefined);
            backFromChatApp();
          }}
        >
          {common.close}
        </Button>
      </>
    );
  if (connecting && !stopped) {
    const text = (ticket?.group ? "/connect " : "connect ") + ticket?.code;
    // A sentence that says "it" stands under the message it speaks of.
    const before = !ticket?.group && !!p.bot_name;
    const where = (
      <p ref={steps} tabIndex={-1}>
        {ticket?.group ? (
          say(
            `Send it in the ${ticket.group} group in ${name}.`,
            `请发送至 ${name} 中的 ${ticket.group} 群组。`,
          )
        ) : p.bot_name ? (
          <>
            {say(
              "Send this message to ",
              `在 ${name} 中通过私信将这条消息发送给 `,
            )}
            <strong className="font-bold">{p.bot_name}</strong>
            {say(` in ${name}, as a direct message.`, "。")}
          </>
        ) : (
          say(
            `Open ${name} and send it as a direct message to your company's bot. An administrator can tell you the bot's name.`,
            `打开 ${name}，通过私信发送给公司的机器人。管理员可以告诉你机器人的名称。`,
          )
        )}
      </p>
    );
    if (ticket && !currentCode)
      return (
        <>
          {live}
          <p>
            {lost
              ? say("The connection could not be checked.", "无法检查连接。")
              : common.loading}
          </p>
          {lost && (
            <Button onClick={() => setRetryRead((n) => n + 1)}>{retry}</Button>
          )}
        </>
      );
    return (
      <>
        {live}
        {success ||
          (ticket ? (
            <>
              {before && where}
              <SendMessage
                key={ticket.code}
                // The bot's own address would not lead to a group.
                p={ticket.group ? { ...p, open: null } : p}
                text={text}
                box="bg-muted rounded-lg p-3"
                main
                otherDevice={!ticket.group}
              >
                {!before && where}
              </SendMessage>
              <div className="bg-accent rounded-xl p-3">
                <span aria-hidden="true">{waitLine}</span>
                <p className="text-sm">
                  {say(
                    `The code works once, until ${time(ticket.until)}. You can close this and come back.`,
                    `验证码仅可使用一次，在 ${time(ticket.until)} 前有效。你可以关闭此页，稍后返回。`,
                  )}
                </p>
              </div>
              {lost && (
                <p role="alert">
                  {say(
                    "The connection could not be checked.",
                    "无法检查连接。",
                  )}{" "}
                  <Button onClick={() => setRetryRead((n) => n + 1)}>
                    {retry}
                  </Button>
                </p>
              )}
              <p className="text-sm">
                {ticket.group
                  ? say(
                      "Use only your own code in the intended group.",
                      "请仅在目标群组中使用自己生成的验证码。",
                    )
                  : say(
                      "Send only a code you made yourself, and only to the bot. Whoever sends it is connected as you.",
                      "仅向机器人发送你自己生成的验证码。发送者会以你的身份连接。",
                    )}
              </p>
            </>
          ) : (
            expiryNotice
          ))}
        <FootBar>
          {!success && !ticket && actions}
          <Button
            variant={success ? "default" : "outline"}
            onClick={() => {
              setResult("");
              backFromChatApp();
            }}
          >
            {success ? say("Done", "完成") : common.close}
          </Button>
        </FootBar>
      </>
    );
  }
  return (
    <>
      {live}
      {expiryNotice}
      {stopped && problem && (
        <p role="alert">
          {problem}{" "}
          <Button onClick={() => void reconcileChannels(client)}>
            {retry}
          </Button>
        </p>
      )}
      {pendingList ? null : starting ? (
        <p role="status">{common.loading}</p>
      ) : stopped ? (
        <Notice
          title={
            p.withdrawn
              ? gone
              : unset
                ? say(`${name} is not set up here.`, `${name} 尚未在此设置。`)
                : off
                  ? say(
                      `${name} is switched off for your company.`,
                      `你的公司已关闭 ${name}。`,
                    )
                  : say(
                      `${name} is not working at the moment.`,
                      `${name} 暂时无法使用。`,
                    )
          }
        >
          {(rows.length > 0 || (!p.withdrawn && !admin)) && (
            <p className="text-sm">
              {rows.length > 0 &&
                (off
                  ? say(
                      "Your account is kept, and works again when it is switched on. ",
                      "你的账号会保留，开启后即可恢复使用。",
                    )
                  : say(
                      "Your account stays connected. ",
                      "你的账号仍保持连接。",
                    ))}
              {!p.withdrawn &&
                !admin &&
                (off
                  ? say(
                      "Ask an administrator to switch it on.",
                      "请联系管理员开启。",
                    )
                  : askAdmin)}
            </p>
          )}
          {!p.withdrawn && admin && <CompanyButton />}
        </Notice>
      ) : result || rows.length ? (
        <>
          {/* Who closed the wait and came back reads it here instead. */}
          {success || <p>{say(`${writeTo}.`, `${writeTo}。`)}</p>}
          {!result && p.open && (
            <Button
              type="button"
              variant="outline"
              className="h-auto max-w-full self-start whitespace-normal"
              onClick={() => openApp(p.open!)}
            >
              {say(`Open ${name}`, `打开 ${name}`)}
            </Button>
          )}
          {threaded(id) && (
            <p className="text-muted-foreground">
              {say(
                `To go on with a conversation, reply in its thread; in a channel, mention @${bot} again. A new message starts a new conversation.`,
                `要继续对话，请在其消息列中回复；在频道中还需要再次提及 @${bot}。新消息会开始新的对话。`,
              )}
            </p>
          )}
        </>
      ) : (
        <>
          <p>
            {say(
              `Connect your ${name} account, and you can write to ${product} from ${name}. The conversations also appear in Chats.`,
              `连接你的 ${name} 账号后，就可以在 ${name} 中向 ${product} 发送消息。对话也会显示在聊天中。`,
            )}
          </p>
          <h3 className="font-semibold">
            {say("Before you connect", "连接前须知")}
          </h3>
          <ul className="list-disc space-y-2 pl-5">
            <li>
              {say(
                `What you send there passes through ${name} and stays in ${name}.`,
                `你发送的内容经过 ${name} 并保存在 ${name} 中。`,
              )}
            </li>
            {id !== "wechat" && (
              <li>
                {say(
                  `In a ${name} ${["slack", "discord"].includes(id) ? "channel" : "group"}, everyone there can read the answers. Use a direct message for what is not for everyone.`,
                  `${name} 群组中的所有人都能看到回复。请通过私信发送非公开内容。`,
                )}
              </li>
            )}
            <li>
              {say(
                `Anyone who can open your ${name} can write to ${product} as you.`,
                `任何能打开你的 ${name} 的人都能以你的身份向 ${product} 发送消息。`,
              )}
            </li>
          </ul>
        </>
      )}
      {!!displayRows.length && (
        <>
          <h3 className="font-semibold">
            {group(id)
              ? say("Your chats", "你的聊天")
              : say("Your accounts", "你的账号")}
          </h3>
          <div className="bg-card divide-border divide-y rounded-xl border">
            {displayRows.map((row) => {
              if (!row)
                return (
                  <p key="disconnected" className="p-3" role="status">
                    {say(
                      `${removed?.title} is disconnected.`,
                      `${removed?.title} 已断开连接。`,
                    )}
                  </p>
                );
              const description = "account-" + row.id;
              const { title, detail } = account(row, p);
              return (
                <div
                  key={row.id}
                  className="flex flex-wrap items-center gap-2 p-3"
                >
                  <div className="min-w-24 flex-1">
                    <div id={description}>
                      <strong>{title}</strong>
                      <p className="text-muted-foreground text-sm">{detail}</p>
                    </div>
                    <details>
                      <summary
                        aria-describedby={description}
                        className="control-target flex cursor-pointer items-center text-sm"
                      >
                        {say("Details", "详情")}
                      </summary>
                      <span>
                        {[row.workspace_id, row.external_account_id, row.id]
                          .filter(Boolean)
                          .join(" · ")}
                      </span>
                    </details>
                  </div>
                  <RemoveLink
                    p={p}
                    row={row}
                    other={rows.length > 1}
                    done={() => {
                      setResult("");
                      setRemoved({ title, index: rows.indexOf(row) });
                    }}
                    focusTitle={focusTitle}
                  >
                    <strong className="[overflow-wrap:anywhere]">
                      {title}
                      <span className="block text-sm font-normal">
                        {detail}
                      </span>
                    </strong>
                  </RemoveLink>
                </div>
              );
            })}
          </div>
        </>
      )}
      {group(id) && !off && !unset && (
        <p>
          {say(
            "To use it in a group, send a new code there.",
            "要在群组中使用，请将新验证码发送到群组。",
          )}
        </p>
      )}
      {action}
    </>
  );
}
