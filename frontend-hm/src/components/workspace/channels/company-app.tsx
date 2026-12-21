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
import { configureChannelProvider } from "@/core/channels/api";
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

import { useAppText } from "./copy";
import { RemoveLink } from "./remove-link";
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
export function CompanyApp({
  p,
  pendingList,
  focusTitle,
  clearTicket,
}: {
  p: ChannelProvider;
  pendingList: boolean;
  focusTitle?: () => void;
  clearTicket: () => void;
}) {
  const client = useQueryClient();
  const { providerName } = useBranding();
  const { companyStatus, say, zh, common } = useAppText();
  const name = p.display_name;
  const opener = useRef<HTMLButtonElement>(null);
  const [form, setForm] = useState(false),
    [busy, setBusy] = useState(false),
    [failure, setFailure] = useState(""),
    [disabled, setDisabled] = useState(false);
  const title = p.configured
    ? say("Change keys", "更改密钥")
    : say(`Set up ${name}`, `设置 ${name}`);
  const support = providerName ?? say("your provider", "你的服务提供方");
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
      setDisabled(false);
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
          setDisabled(false);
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
  // A failed background refresh must not discard an open key form.
  if (pendingList && !form) return null;
  return (
    <>
      {!pendingList && (
        <p role="status">
          {disabled &&
            !p.configured &&
            say(
              `${name} is turned off for everyone. `,
              `已为所有人关闭 ${name}。`,
            )}
          {companyStatus(p)}
        </p>
      )}
      {!p.withdrawn && (
        <>
          {!pendingList && p.configured && !p.running && (
            <p>
              {say(
                `${name} is set up, but it is not running. Check the keys. If they are right, ask ${support}.`,
                `${name} 已设置，但未运行。请检查密钥。如果密钥正确，请咨询${support}。`,
              )}
            </p>
          )}
          <Button
            variant={p.configured ? "outline" : "default"}
            ref={opener}
            onClick={() => {
              setFailure("");
              setForm(true);
            }}
          >
            {title}
          </Button>
          {!pendingList && p.provider === "wechat" && <Pair />}
          <Dialog
            open={form}
            lockBack={busy}
            onOpenChange={(next) => {
              if (!busy) setForm(next);
            }}
          >
            <DialogContent showCloseButton={false} returnFocus={opener}>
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
                {failure && <p role="alert">{failure}</p>}
                <div className="flex flex-wrap gap-2">
                  <Button disabled={busy} type="submit">
                    {busy
                      ? common.loading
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
            </DialogContent>
          </Dialog>
        </>
      )}
      {!pendingList &&
        (p.configured || p.withdrawn) &&
        p.connected_count !== undefined && (
          <RemoveLink
            p={p}
            done={() => {
              clearTicket();
              setDisabled(true);
            }}
            focusTitle={focusTitle}
          />
        )}
    </>
  );
}
