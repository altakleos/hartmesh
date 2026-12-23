import { useQueryClient } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import {
  Fragment,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { GatewayApiError } from "@/core/api/errors";
import { useAuth } from "@/core/auth/AuthProvider";
import {
  CHANNEL_SAVE_TIMEOUT_MS,
  configureChannelProvider,
} from "@/core/channels/api";
import {
  reconcileChannels,
  useSavingApps,
  withDeadline,
} from "@/core/channels/hooks";
import { isOn, providerUsesWechatQr } from "@/core/channels/provider-state";
import type {
  ChannelGuideStep,
  ChannelProvider,
  ChannelSetupReason,
} from "@/core/channels/types";
import { useBranding } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import { usePeople } from "@/core/people/hooks";

import {
  activeSettingsLayer,
  backFromChatApp,
  closeSettingsLayers,
  replaceChatApp,
} from "../settings/settings-dialog-store";

import { useAppText } from "./copy";
import { BOX, Copyable, FootBar, PackText } from "./guide-parts";
import {
  checkKeys,
  fieldLabel,
  keySentence,
  refusalSentence,
} from "./key-checks";
import { RemoveLink } from "./remove-link";

const Pair = dynamic(() => import("./pair-wechat"));

interface Failure {
  text: React.ReactNode;
  /** The field to correct; without one the focus is on the button. */
  field?: string;
  /** The bar would be too high with the reason: it stands under the field. */
  below?: boolean;
}

/** Settings that a person pastes by hand where the link brought none. */
function Paste({ paste }: { paste: NonNullable<ChannelGuideStep["paste"]> }) {
  const { say, zh } = useAppText();
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <div className="space-y-2">
      <Button
        type="button"
        variant="link"
        className="h-auto max-w-full justify-start p-0 text-left whitespace-normal underline"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen(!open)}
      >
        <PackText text={paste.label} />
      </Button>
      {open && (
        <div id={id} className="space-y-2">
          <p>
            <PackText text={paste.text} />
          </p>
          <Copyable
            text={paste.settings}
            label={say("Copy the settings", "复制设置")}
            refusal={say(
              "Select the settings and copy them.",
              "请选择并复制设置。",
            )}
            box={(ref) => (
              <pre
                ref={ref as React.RefObject<HTMLPreElement>}
                tabIndex={0}
                aria-label={zh ? paste.label.zh : paste.label.en}
                className={`${BOX} max-h-64 overflow-auto text-xs whitespace-pre-wrap`}
              >
                {paste.settings}
              </pre>
            )}
          />
        </div>
      )}
    </div>
  );
}

/** "Set up {app}", or the change of its keys once it has them. */
export function AppSetup({
  p,
  takesOver = false,
  focusTitle,
  forget,
  removed,
}: {
  p: ChannelProvider;
  /** The provider's app is in use, and what is saved here takes its place. */
  takesOver?: boolean;
  focusTitle?: () => void;
  /** The codes handed out for this app no longer work. */
  forget: () => void;
  removed: () => void;
}) {
  const client = useQueryClient();
  const { providerName } = useBranding();
  const { say, zh, product } = useAppText();
  const { user } = useAuth();
  const { t } = useI18n();
  const id = useId();
  const name = p.display_name;
  const guide = p.guide;
  // What the page is does not change under the person who fills it in.
  const [changing] = useState(p.configured && !takesOver);
  // The entry holds the settings of the app in use, which are not of this page.
  const stored = takesOver ? {} : p.credential_values;
  // The wait is the app's: it is here again for who comes back during it.
  const saves = useSavingApps();
  const busy = saves.isSaving(p.provider);
  const [failure, setFailure] = useState<Failure>();
  const form = useRef<HTMLFormElement>(null);
  const submit = useRef<HTMLButtonElement>(null);
  const bar = useRef<HTMLDivElement>(null);
  // Where a save that ended under the open question leads once it is closed.
  const asking = useRef(false);
  const due = useRef<() => void>(undefined);
  const asked = useCallback((open: boolean) => {
    asking.current = open;
    const go = due.current;
    if (open || !go) return;
    due.current = undefined;
    // The question's own step back comes first.
    if (activeSettingsLayer())
      window.addEventListener("popstate", go, { once: true });
    else go();
  }, []);
  const alive = useRef(false);
  useLayoutEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const fields = p.credential_fields ?? [];
  const begins = Object.fromEntries(
    fields.flatMap(({ name: key }) => {
      const start = guide?.keys[key]?.begins;
      return start ? [[key, start]] : [];
    }),
  );
  const checked = Object.keys(begins).length > 0;
  const steps = guide?.steps ?? [];
  const named = steps.flatMap(
    (step) => fields.find((field) => field.name === step.key) ?? [],
  );
  // The order of the screen: the steps' fields, then those no step names.
  const ordered = [
    ...named,
    ...fields.filter((field) => !named.includes(field)),
  ];

  // After the bar has been measured with the reason in it.
  useLayoutEffect(() => {
    if (
      failure?.field &&
      !failure.below &&
      bar.current?.style.position === "static"
    )
      setFailure({ ...failure, below: true });
  }, [failure]);
  useEffect(() => {
    if (!failure) return;
    const target = failure.field
      ? form.current?.querySelector<HTMLElement>(`[name="${failure.field}"]`)
      : submit.current;
    target?.focus();
    // It may have had the focus already, and the bar has grown since. A bar
    // that stands in the page is scrolled to where nothing else says why.
    const shown = failure.field
      ? failure.below
        ? target?.parentElement
        : target
      : bar.current?.style.position === "static"
        ? bar.current
        : null;
    shown?.scrollIntoView?.({ block: "nearest" });
  }, [failure]);
  // WeChat's pairing, or a save begun before the page was left, brings an app
  // on without this form hearing of it.
  const on = isOn(p);
  useEffect(() => {
    if (!changing && !takesOver && on && !busy)
      closeSettingsLayers(() => replaceChatApp(`company/${p.provider}/ready`));
  }, [changing, takesOver, on, busy, p.provider]);

  const by = p.switched_by;
  const known = usePeople(changing && by && by !== user?.id ? [by] : []);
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

  function keyFailure(
    code: ChannelSetupReason,
    at: string[],
    values: Record<string, string>,
  ): Failure | undefined {
    const order = ordered.map((field) => field.name);
    const text = keySentence(
      { code, fields: at },
      fields,
      begins,
      values,
      order,
      zh,
    );
    return text
      ? { text, field: order.find((x) => at.includes(x)) }
      : undefined;
  }

  function refusal(
    error: GatewayApiError,
    values: Record<string, string>,
  ): Failure {
    if (error.status === 424)
      return {
        text: say(
          `${name} could not be reached, so the keys were not saved. Try again.`,
          `无法连接 ${name}，密钥未保存。请重试。`,
        ),
      };
    const support =
      providerName ?? say("your service provider", "你的服务提供方");
    if (error.code === "way-not-offered")
      return {
        text: say(
          `The keys were not saved, because an app of your own can't be used here any more. Ask ${support}.`,
          `密钥未保存，因为这里已不能再使用自己的应用。请咨询${support}。`,
        ),
      };
    if (error.status === 503) {
      return {
        text: say(
          `The keys cannot be stored on this installation. Ask ${support}.`,
          `此安装无法保存密钥。请咨询${support}。`,
        ),
      };
    }
    const reason = error.params.reason as ChannelSetupReason | undefined;
    const at = (error.params.fields as string[] | undefined) ?? [];
    const local = reason && keyFailure(reason, at, values);
    if (local) return local;
    const own = reason && guide?.refusals[reason];
    return {
      text: own ? <PackText text={own} /> : refusalSentence(reason, name, zh),
      field: at[0],
    };
  }

  async function save(values: Record<string, string>) {
    saves.begin(p.provider);
    setFailure(undefined);
    const next = (running: boolean) => {
      if (!alive.current) return;
      const go = () => {
        if (!changing && running) replaceChatApp(`company/${p.provider}/ready`);
        else backFromChatApp();
      };
      // A question open over the page is answered first.
      if (asking.current) due.current = go;
      else if (!activeSettingsLayer()) go();
    };
    const row = async () =>
      (await reconcileChannels(client)).directory?.providers.find(
        (item) => item.provider === p.provider,
      );
    try {
      await withDeadline(
        (signal) => configureChannelProvider(p.provider, values, signal),
        CHANNEL_SAVE_TIMEOUT_MS,
      );
      const now = await row();
      next(!!now && isOn(now) && !!now.running);
    } catch (error) {
      if (error instanceof GatewayApiError) {
        // A definite refusal keeps what was typed, whatever the list says.
        setFailure(refusal(error, values));
        return;
      }
      // An unknown outcome needs a read.
      const now = await row();
      if (!changing && now?.running && now.shared_app?.in_use !== "provider")
        next(true);
      else
        setFailure({
          text: say(
            "The key change could not be confirmed. Check the app and try again.",
            "无法确认密钥是否已更改。请检查应用并重试。",
          ),
        });
    } finally {
      saves.end(p.provider);
    }
  }

  function send(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const values = Object.fromEntries(
      [...new FormData(event.currentTarget)].map(([key, value]) => [
        key,
        (value as string).trim(),
      ]),
    );
    const fault = checkKeys(fields, begins, values, stored);
    if (fault) setFailure(keyFailure(fault.code, fault.fields, values));
    else void save(values);
  }

  const reason = failure && (
    <p id={`${id}-error`} role="alert" className="text-bad">
      {failure.text}
    </p>
  );

  function input(key: string) {
    const field = fields.find((item) => item.name === key);
    if (!field) return null;
    const start = begins[key];
    const wrong = failure?.field === key;
    const described = [
      start && `${id}-${key}-begins`,
      wrong && `${id}-error`,
    ].filter(Boolean);
    return (
      <div className="space-y-1">
        <label htmlFor={`${id}-${key}`} className="block font-semibold">
          {fieldLabel(field, zh)}
        </label>
        <Input
          id={`${id}-${key}`}
          name={key}
          type={field.type === "password" ? "password" : "text"}
          required={field.required && !checked}
          aria-required={field.required}
          aria-invalid={wrong || undefined}
          aria-describedby={described.join(" ") || undefined}
          readOnly={busy}
          autoComplete={field.type === "password" ? "new-password" : "off"}
          defaultValue={field.type === "password" ? "" : (stored?.[key] ?? "")}
        />
        {wrong && failure.below && reason}
        {start && (
          <p
            id={`${id}-${key}-begins`}
            className="text-muted-foreground text-xs"
          >
            {say(`Begins with ${start}`, `以 ${start} 开头`)}
          </p>
        )}
      </div>
    );
  }

  // A save can take well over a minute.
  const waiting = say("Checking the connection…", "正在检查连接…");
  const released = say(
    `Enter the keys of your company's ${name} app. Secret keys are not shown again.`,
    `输入公司 ${name} 应用的密钥。秘密密钥不会再次显示。`,
  );
  return (
    <div className="flex grow flex-col gap-4 [&_strong]:font-bold">
      {takesOver && (
        <p>
          <PackText
            text={{
              en: `When you save, your own app takes over. ${p.connected_count ? "Everyone stays connected if your app is in the same workspace. " : ""}In each channel, type **/invite @${product}** once more.`,
              zh: `保存后将由自己的应用接管。${p.connected_count ? "如果该应用属于同一工作区，所有人保持连接。" : ""}请在每个频道中再次输入 **/invite @${product}**。`,
            }}
          />
        </p>
      )}
      {changing && (
        <p className="text-muted-foreground">
          {say(
            "The keys in use stay until new ones work.",
            "新密钥可用之前，继续使用现有密钥。",
          )}
        </p>
      )}
      {!guide ? (
        <p className="text-muted-foreground">{released}</p>
      ) : (
        !changing &&
        guide.intro && (
          <p className="text-muted-foreground">
            <PackText text={guide.intro} />
          </p>
        )
      )}
      <form
        id={id}
        ref={form}
        method="post"
        noValidate={checked}
        className="max-w-xl space-y-5"
        onSubmit={send}
      >
        {changing ? (
          ordered.map((field) => {
            const again = guide?.keys[field.name]?.again;
            return (
              <div key={field.name} className="space-y-2">
                {again && (
                  <p>
                    <PackText text={again} />
                  </p>
                )}
                {input(field.name)}
              </div>
            );
          })
        ) : (
          <>
            {steps.length > 0 && (
              <ol className="space-y-6">
                {steps.map((step, index) => (
                  <li key={index} className="flex gap-3">
                    <span
                      aria-hidden="true"
                      className="bg-accent grid size-6 shrink-0 place-items-center rounded-full text-xs font-semibold"
                    >
                      {index + 1}
                    </span>
                    <div className="min-w-0 flex-1 space-y-2">
                      <h3 className="font-semibold [overflow-wrap:break-word]">
                        <PackText text={step.title} />
                      </h3>
                      {step.text && (
                        <p>
                          <PackText text={step.text} />
                        </p>
                      )}
                      {step.link?.url.startsWith("https://") && (
                        <Button
                          asChild
                          variant="outline"
                          className="h-auto max-w-full whitespace-normal"
                        >
                          <a
                            href={step.link.url}
                            target="_blank"
                            rel="noopener noreferrer"
                          >
                            <PackText text={step.link.label} />
                          </a>
                        </Button>
                      )}
                      {step.do.length > 0 && (
                        <ol className="list-[lower-alpha] space-y-1 pl-5">
                          {step.do.map((line, at) => (
                            <li key={at}>
                              <PackText text={line} />
                            </li>
                          ))}
                        </ol>
                      )}
                      {step.note && (
                        <p className="text-muted-foreground text-xs">
                          <PackText text={step.note} />
                        </p>
                      )}
                      {step.paste && <Paste paste={step.paste} />}
                      {step.key && input(step.key)}
                    </div>
                  </li>
                ))}
              </ol>
            )}
            {ordered.slice(named.length).map((field) => (
              <Fragment key={field.name}>{input(field.name)}</Fragment>
            ))}
          </>
        )}
      </form>
      {guide && (
        <p className="text-muted-foreground text-xs">
          {say("Secret keys are not shown again.", "秘密密钥不会再次显示。")}
        </p>
      )}
      {changing && isOn(p) && who && p.switched_at && (
        <p className="text-muted-foreground text-xs [overflow-wrap:anywhere]">
          {say(
            `Switched on by ${who} on ${day("en-US")}.`,
            `${who} 于 ${day("zh-CN")} 开启。`,
          )}
        </p>
      )}
      {providerUsesWechatQr(p) && <Pair />}
      <p role="status" className="sr-only">
        {busy ? waiting : ""}
      </p>
      <FootBar ref={bar}>
        {!failure?.below && reason}
        <Button
          ref={submit}
          form={id}
          type="submit"
          className="h-auto whitespace-normal"
          aria-disabled={busy}
        >
          {busy
            ? waiting
            : // Slack that is switched off stays off when its app changes.
              changing || (takesOver && p.switched_on === false)
              ? say("Save", "保存")
              : say("Save and start", "保存并启动")}
        </Button>
        {changing && (
          <RemoveLink
            p={p}
            focusTitle={focusTitle}
            asked={asked}
            done={() => {
              // What a save had still to do is undone with the keys.
              due.current = undefined;
              forget();
              removed();
              // The question has an entry of its own, which goes first.
              closeSettingsLayers(backFromChatApp);
            }}
          />
        )}
      </FootBar>
    </div>
  );
}
