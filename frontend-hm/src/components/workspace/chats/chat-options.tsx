/**
 * The parts of the options window that are there once the server keeps a
 * chat's model and thinking time: the headings of the list, how long a choice
 * holds, the tick for new chats, and where the text goes.
 */
import { useEffect, useId, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/core/i18n/hooks";
import { NOTHING } from "@/core/models/chat-choice";
import type { Choice } from "@/core/models/chat-choice-api";
import { shownModel } from "@/core/models/pick";
import type { Model } from "@/core/models/types";
import type { ChatChoice } from "@/core/models/use-chat-choice";
import {
  companiesSentence,
  useWhereTextGoes,
} from "@/core/models/where-text-goes";
import { resolveChatMode, type ChatMode } from "@/core/threads/run-context";
import { cn } from "@/lib/utils";

type OptionModel = Pick<
  Model,
  | "name"
  | "display_name"
  | "default"
  | "good_for"
  | "supports_thinking"
  | "supports_reasoning_effort"
>;

/** The headings, in the server's order; with one group alone there is none. */
export function ModelGroups<T extends Pick<Model, "name" | "good_for">>({
  models,
  children,
}: {
  models: readonly T[];
  children: (model: T) => ReactNode;
}) {
  const { headings } = useI18n().t.chatOptions;
  const groups = new Map<keyof typeof headings, T[]>();
  for (const model of models) {
    const heading =
      model.good_for && model.good_for in headings ? model.good_for : "others";
    groups.set(heading, [...(groups.get(heading) ?? []), model]);
  }
  if (groups.size < 2) return models.map(children);
  return [...groups].map(([heading, rows]) => (
    <optgroup key={heading} label={headings[heading]}>
      {rows.map(children)}
    </optgroup>
  ));
}

export interface KeptOptions {
  chatChoice: ChatChoice;
  /** Set for an agent with a fixed model. */
  agent?: { name: string; model: string } | null;
}

/**
 * What new chats start with, against this chat: null where both are as they
 * are without any choice, or where it isn't known.
 */
function newChatsAgainst(
  choice: Choice,
  { chatChoice, agent }: KeptOptions,
  models: readonly OptionModel[],
): { model: OptionModel; mode: ChatMode; same: boolean } | null {
  const usual = agent ? NOTHING : chatChoice.newChats;
  if (!usual || chatChoice.isLoading || chatChoice.isUnread) return null;
  const answers = ({ model_name, mode }: Choice) => {
    const model = shownModel(models, model_name ?? undefined, agent?.model);
    return { model, mode: resolveChatMode(mode ?? "pro", model) };
  };
  const chat = answers(choice);
  const next = answers(usual);
  const none = answers(NOTHING);
  const equal = (one: typeof chat, other: typeof chat) =>
    one.model?.name === other.model?.name && one.mode === other.mode;
  if (!next.model || (equal(chat, none) && equal(next, none))) return null;
  return { model: next.model, mode: next.mode, same: equal(chat, next) };
}

/** True once a save takes so long that somebody would wonder. */
function useTakesLong(saving: boolean) {
  const [long, setLong] = useState(false);
  useEffect(() => {
    if (!saving) return;
    const timer = setTimeout(() => setLong(true), 2000);
    return () => {
      clearTimeout(timer);
      setLong(false);
    };
  }, [saving]);
  return saving && long;
}

function NewChatsCheckbox({
  checked,
  line,
  onChange,
}: {
  checked: boolean;
  line: string;
  onChange: (checked: boolean) => void;
}) {
  // Describe the choice on focus. After a toggle, let the live line
  // announce the change once, without also changing a focused description.
  const [toggled, setToggled] = useState(false);
  return (
    <input
      type="checkbox"
      className="shrink-0"
      checked={checked}
      aria-describedby={toggled ? undefined : line}
      onBlur={() => setToggled(false)}
      onChange={({ currentTarget }) => {
        if (currentTarget === document.activeElement) setToggled(true);
        onChange(currentTarget.checked);
      }}
    />
  );
}

export function ChatOptions({
  models,
  thinkingName,
  openWho,
  ...kept
}: KeptOptions & {
  models: readonly OptionModel[];
  /** Null if the model has no thinking times. */
  thinkingName: (mode: ChatMode, model: OptionModel) => string | null;
  /** Opens the privacy page at `models`. */
  openWho: () => void;
}) {
  const { locale, t } = useI18n();
  const copy = t.chatOptions;
  const line = useId();
  const { chatChoice, agent } = kept;
  const { choice, isUnread, newChatsState, unsaved, setNewChats, retry } =
    chatChoice;
  const failed = isUnread
    ? copy.notKnown
    : unsaved === "failed"
      ? copy.notSaved
      : newChatsState === "unread"
        ? copy.newChatsNotKnown
        : null;
  const next = newChatsAgainst(choice, kept, models);
  // What the server doesn't have yet is nothing to promise.
  const says = newChatsState === "failed" ? null : next;
  const takesLong = useTakesLong(unsaved === "saving");
  const goes = useWhereTextGoes(locale);
  const muted = "text-muted-foreground text-sm";
  return (
    <>
      {/* Always there, so that a line that comes or changes is announced. */}
      <p id={line} aria-live="polite" className={cn(muted, !says && "sr-only")}>
        {says &&
          (says.same
            ? copy.newChatsToo
            : copy.holds(
                {
                  model: says.model.display_name,
                  thinking: thinkingName(says.mode, says.model),
                },
                agent?.name ?? null,
              ))}
      </p>
      {next && !agent && (
        <label className="hover:bg-muted flex min-h-11 cursor-pointer items-center gap-3 rounded-lg border px-3 py-2 font-medium">
          <NewChatsCheckbox
            checked={next.same}
            line={line}
            onChange={(checked) => setNewChats(checked ? choice : NOTHING)}
          />
          {copy.useForNewChats}
        </label>
      )}
      <div
        role="status"
        className={cn(
          "flex flex-wrap items-center gap-x-2 text-sm",
          !failed && !takesLong && "sr-only",
        )}
      >
        {failed ? (
          <>
            <span>{failed}</span>
            <Button
              type="button"
              variant="outline"
              className="min-h-11"
              onClick={retry}
            >
              {copy.retry}
            </Button>
          </>
        ) : (
          takesLong && copy.saving
        )}
      </div>
      {(goes.data ?? goes.isError) && (
        <p className={muted} data-testid="chat-options-companies">
          {goes.data
            ? companiesSentence(goes.data, copy)
            : copy.companiesNotLoaded}{" "}
          <button
            type="button"
            className="control-target text-primary underline underline-offset-2"
            onClick={openWho}
          >
            {copy.whoLink}
          </button>
        </p>
      )}
    </>
  );
}
