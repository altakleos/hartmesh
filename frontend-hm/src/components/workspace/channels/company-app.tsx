import { useQueryClient } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import { useState, useRef } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { GatewayApiError } from "@/core/api/errors";
import { useAuth } from "@/core/auth/AuthProvider";
import { configureChannelProvider, switchSharedApp } from "@/core/channels/api";
import {
  channelProviderQueryKey,
  reconcileChannels,
  withDeadline,
} from "@/core/channels/hooks";
import type {
  ChannelProvidersResponse,
  ChannelProvider,
} from "@/core/channels/types";
import { useBranding } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import { usePeople } from "@/core/people/hooks";

import { CompanyRow } from "./company-row";
import { useAppText } from "./copy";
import { RemoveDialog, RemoveLink } from "./remove-link";
const Pair = dynamic(() => import("./pair-wechat"));
const names: Record<string, string> = {
  bot_token: "机器人令牌",
  app_token: "应用令牌",
  bot_username: "机器人用户名",
  app_id: "应用 ID",
  app_secret: "应用密钥",
  client_id: "客户端 ID",
  client_secret: "客户端密钥",
  bot_secret: "机器人密钥",
  bot_id: "机器人 ID",
  private_key: "私钥（十六进制或 nsec）",
  relay_url: "中继地址",
};
/** One app of the company: its row, its setup and the removal of its keys. */
export function CompanyApp({
  p,
  focusTitle,
  forget,
  removed,
}: {
  p: ChannelProvider;
  focusTitle?: () => void;
  /** The codes handed out for this app no longer work. */
  forget: () => void;
  removed: () => void;
}) {
  const client = useQueryClient();
  const { providerName } = useBranding();
  const { say, zh, common } = useAppText();
  const name = p.display_name;
  const opener = useRef<HTMLButtonElement>(null);
  const gone = useRef(false);
  const [form, setForm] = useState(false),
    [asking, setAsking] = useState(false),
    [busy, setBusy] = useState(false),
    [failure, setFailure] = useState("");
  const on = !p.withdrawn && p.configured && p.switched_on !== false;
  const title = p.configured
    ? say(`Change setup: ${name}`, `更改设置：${name}`)
    : say(`Set up ${name}`, `设置 ${name}`);
  const support = providerName ?? say("your provider", "你的服务提供方");
  const { user } = useAuth();
  const { t } = useI18n();
  // Looked up with the list, so the line does not push an open form about.
  const by = p.switched_by;
  const known = usePeople(by && by !== user?.id ? [by] : []);
  const person = by ? known.get(by)?.person : undefined;
  const who =
    by && by === user?.id
      ? t.people.youInline
      : person?.active
        ? person.name?.trim()
          ? person.name
          : person.email
        : person && t.people.former;
  const day = (locale: string) =>
    new Date(p.switched_at!).toLocaleDateString(locale, {
      dateStyle: "medium",
    });
  const removal = {
    p,
    focusTitle,
    done: () => {
      gone.current = true;
      forget();
      removed();
      setForm(false);
    },
  };
  async function change(next: boolean) {
    let accepted = false;
    try {
      await withDeadline(
        (signal) => switchSharedApp(p.provider, next, signal),
        20_000,
      );
      accepted = true;
    } catch {
      /* A lost answer can follow a stored change, so the read below decides. */
    }
    await reconcileChannels(client);
    const state = client.getQueryState<ChannelProvidersResponse>(
      channelProviderQueryKey,
    );
    const row = state?.data?.providers.find((x) => x.provider === p.provider);
    if (state?.status === "success")
      accepted =
        ((row?.configured && row.switched_on !== false) ?? false) === next;
    else if (accepted)
      client.setQueryData<ChannelProvidersResponse>(
        channelProviderQueryKey,
        (old) =>
          old && {
            ...old,
            providers: old.providers.map((x) =>
              x.provider === p.provider
                ? { ...x, switched_on: next, running: next }
                : x,
            ),
          },
      );
    if (accepted && !next) forget();
    return accepted;
  }
  async function save(values: Record<string, string>) {
    setBusy(true);
    setFailure("");
    try {
      await withDeadline(
        (signal) => configureChannelProvider(p.provider, values, signal),
        20000,
      );

      await reconcileChannels(client);
      setForm(false);
    } catch (error) {
      if (!(error instanceof GatewayApiError)) {
        // An unknown outcome needs a read. A definite refusal keeps the form
        // intact even when fetching the app list would also fail.
        await reconcileChannels(client);
        const state = client.getQueryState<ChannelProvidersResponse>(
          channelProviderQueryKey,
        );
        if (
          !p.configured &&
          state?.status === "success" &&
          state.data?.providers.some(
            (row) => row.provider === p.provider && row.running,
          )
        ) {
          setForm(false);
          return;
        }
        setFailure(
          say(
            "The key change could not be confirmed. Check the app and try again.",
            "无法确认密钥是否已更改。请检查应用并重试。",
          ),
        );
        return;
      }
      setFailure(
        error.status === 424
          ? say(
              `${name} could not be reached, so the keys were not saved. Try again.`,
              `无法连接 ${name}，密钥未保存。请重试。`,
            )
          : error.status === 503
            ? say(
                `The keys cannot be stored on this installation. Ask ${support}.`,
                `此安装无法保存密钥。请咨询${support}。`,
              )
            : say(
                `${name} did not start with these keys. Check them and save again.`,
                `${name} 未能使用这些密钥启动。请检查后重新保存。`,
              ),
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <CompanyRow
        name={name}
        picture={p.picture_url}
        count={p.connected_count ?? 0}
        configured={p.configured}
        withdrawn={p.withdrawn}
        unverified={p.unverified}
        on={on}
        change={change}
        open={(button) => {
          opener.current = button;
          gone.current = false;
          setFailure("");
          if (p.withdrawn) setAsking(true);
          else setForm(true);
        }}
        warning={
          on && !p.running
            ? say(
                `Not running. Check the keys. If they are right, ask ${support}.`,
                `未运行。请检查密钥。如果密钥正确，请咨询${support}。`,
              )
            : undefined
        }
      />
      <RemoveDialog
        {...removal}
        open={asking}
        setOpen={setAsking}
        opener={opener}
      />
      <Dialog
        open={form}
        lockBack={busy}
        onOpenChange={(next) => {
          if (!busy) setForm(next);
        }}
      >
        <DialogContent
          showCloseButton={false}
          returnFocus={opener}
          onCloseAutoFocus={(event) => {
            if (!gone.current) return;
            event.preventDefault();
            focusTitle?.();
          }}
        >
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>
            {say(
              `Enter the keys of your company's ${name} app. Secret keys are not shown again.`,
              `输入公司 ${name} 应用的密钥。秘密密钥不会再次显示。`,
            )}
          </DialogDescription>
          <form
            className="space-y-3"
            onSubmit={(event) => {
              event.preventDefault();
              if (!busy)
                void save(
                  Object.fromEntries(
                    new FormData(event.currentTarget),
                  ) as Record<string, string>,
                );
            }}
          >
            {p.credential_fields?.map((field) => (
              <label key={field.name} className="block">
                {zh ? (names[field.name] ?? field.label) : field.label}
                <Input
                  type={field.type === "password" ? "password" : "text"}
                  required={field.required}
                  readOnly={busy}
                  autoComplete={
                    field.type === "password" ? "new-password" : "off"
                  }
                  name={field.name}
                  defaultValue={
                    field.type === "password"
                      ? ""
                      : (p.credential_values?.[field.name] ?? "")
                  }
                />
              </label>
            ))}
            {on && who && p.switched_at && (
              <p className="text-muted-foreground text-sm [overflow-wrap:anywhere]">
                {say(
                  `Switched on by ${who} on ${day("en-US")}.`,
                  `${who} 于 ${day("zh-CN")} 开启。`,
                )}
              </p>
            )}
            {failure && <p role="alert">{failure}</p>}
            <div className="flex flex-wrap gap-2">
              <Button aria-disabled={busy} type="submit">
                {busy
                  ? common.loading
                  : p.configured
                    ? say("Save", "保存")
                    : say("Save and start", "保存并启动")}
              </Button>
              <Button
                disabled={busy}
                type="button"
                variant="outline"
                onClick={() => setForm(false)}
              >
                {common.cancel}
              </Button>
            </div>
          </form>
          {p.provider === "wechat" && <Pair />}
          {p.configured && <RemoveLink {...removal} />}
        </DialogContent>
      </Dialog>
    </>
  );
}
