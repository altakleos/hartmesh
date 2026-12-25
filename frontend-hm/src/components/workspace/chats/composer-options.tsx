import { ChevronDown, Settings2, Sparkles, Undo2 } from "lucide-react";
import { useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { closeWorkspaceDialogThen } from "@/components/ui/dialog-history";
import { Tooltip } from "@/components/workspace/tooltip";
import { useI18n } from "@/core/i18n/hooks";
import { useRefreshModels } from "@/core/models/hooks";
import { modelOptionLabel, notAnsweringLine } from "@/core/models/pick";
import type { Model } from "@/core/models/types";
import {
  modelSupportsThinking,
  offersReasoningMode,
} from "@/core/threads/run-context";
import { cn } from "@/lib/utils";

import { openWhoCanSee } from "../settings/who-can-see";

import { ChatOptions, ModelGroups, type KeptOptions } from "./chat-options";

type Mode = "flash" | "pro" | "ultra" | "thinking";
type Effort = "minimal" | "low" | "medium" | "high";
type OptionModel = Pick<
  Model,
  | "name"
  | "display_name"
  | "supports_thinking"
  | "supports_reasoning_effort"
  | "default"
  | "answering"
  | "good_for"
>;

export function ComposerOptions({
  selectedMode,
  selectedModel,
  models,
  onMode,
  onModel,
  admin,
  currentEffort,
  minimumEffort,
  onEffort,
  disabled,
  polishDisabled,
  canUndoPolish,
  onPolish,
  onUndoPolish,
  kept,
}: {
  selectedMode: Mode;
  selectedModel?: OptionModel;
  models: OptionModel[];
  onMode: (mode: Mode) => void;
  onModel: (model: string) => void;
  admin: boolean;
  currentEffort?: Effort;
  minimumEffort: boolean;
  onEffort?: (effort: Effort) => void;
  disabled?: boolean;
  polishDisabled: boolean;
  canUndoPolish: boolean;
  onPolish: () => void;
  onUndoPolish: () => void;
  /** Once the server keeps the chat's model and thinking time. */
  kept?: KeptOptions | null;
}) {
  const { t } = useI18n();
  const copy = t.composer;
  const group = useId();
  const modelField = useId();
  const modelHelp = useId();
  const modelState = useId();
  const canThink = modelSupportsThinking(selectedModel);
  const canReason = offersReasoningMode(selectedModel);
  // Nothing is set beside a choice that is not known.
  const known = !kept?.chatChoice.isLoading && !kept?.chatChoice.isUnread;
  const canChooseModel = known && models.length > 1;
  const otherModelsCanThink = models.some(modelSupportsThinking);
  const showModelHelp =
    canChooseModel && selectedModel && !canThink && otherModelsCanThink;
  const stateLine = canChooseModel
    ? notAnsweringLine(models, selectedModel, t.chatModels)
    : null;
  const describedBy =
    [stateLine ? modelState : null, showModelHelp ? modelHelp : null]
      .filter(Boolean)
      .join(" ") || undefined;
  const refreshModels = useRefreshModels();
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const openChange = (next: boolean) => {
    // The marks change on the server; read them again each time the field opens.
    if (next) refreshModels();
    setOpen(next);
  };
  const choices = [
    { value: "flash", name: copy.quick, help: copy.quickHelp },
    { value: "pro", name: copy.normal, help: copy.normalHelp },
    { value: "ultra", name: copy.thorough, help: copy.thoroughHelp },
  ] as const;
  const nameOf = (mode: Mode) =>
    choices.find(({ value }) => value === mode)?.name ??
    (admin ? t.inputBox.reasoningMode : copy.normal);
  const current = nameOf(selectedMode);
  // The usual setting goes without a word: only a choice away from it is named.
  const named =
    canThink &&
    selectedMode !== "pro" &&
    (admin || selectedMode !== "thinking");
  // Kept with the chat: the button always names what answers, once it is known.
  const answers = kept ? selectedModel?.display_name : undefined;
  const title = kept ? t.chatOptions.title : copy.options;
  const label = answers
    ? t.chatOptions.button(answers, canThink ? current : null)
    : kept
      ? title
      : canThink
        ? copy.answering(current)
        : title;
  const option = (model: OptionModel) => (
    <option key={model.name} value={model.name}>
      {modelOptionLabel(model, models, t.chatModels)}
    </option>
  );
  const selectClass =
    "bg-surface border-input mt-1 block min-h-11 w-full rounded-lg border px-2";

  return (
    <Dialog open={open} onOpenChange={openChange}>
      <Tooltip content={kept ? label : title}>
        <DialogTrigger asChild>
          <Button
            ref={trigger}
            type="button"
            variant="ghost"
            className={cn(
              "min-h-11 min-w-11 gap-1 px-1.5 has-[>svg]:px-1.5 @max-[16rem]/bar:h-[44px] @max-[16rem]/bar:min-h-[44px] @max-[16rem]/bar:min-w-[44px] @max-[16rem]/bar:gap-[4px] @max-[16rem]/bar:px-[2px]!",
              answers && "h-11 max-w-56 shrink py-0",
            )}
            aria-label={label}
            disabled={disabled}
            data-testid="composer-options"
            data-named={!kept && named ? selectedMode : undefined}
            data-answers={answers ? "" : undefined}
            // The hint repeats the name, so a screen reader hears it once.
            aria-describedby={undefined}
            onFocus={(event) => {
              // Focus handed back after a pointer press brings up no hint.
              if (!event.currentTarget.matches(":focus-visible"))
                event.preventDefault();
            }}
          >
            {/* Where room is short the icons stop growing with the text. */}
            <Settings2 className="size-5 @max-[16rem]/bar:size-[20px]" />
            {answers && (
              <>
                {/* There the name stops growing, too, or no letter of it fits. */}
                <span className="flex min-w-0 flex-col text-left leading-tight @max-[16rem]/bar:text-[14px]">
                  <span className="truncate">{answers}</span>
                  {named && (
                    <span className="truncate text-xs font-normal @max-[16rem]/bar:text-[12px]">
                      {current}
                    </span>
                  )}
                </span>
                {/* On a phone its room goes to the name. */}
                <ChevronDown className="@max-[21rem]/bar:hidden" />
              </>
            )}
            {!kept && named && (
              <>
                <span>{current}</span>
                <ChevronDown className="@max-[16rem]/bar:size-[16px]" />
              </>
            )}
          </Button>
        </DialogTrigger>
      </Tooltip>
      <DialogContent aria-describedby={undefined} className="gap-3 text-sm">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
        </DialogHeader>
        {canThink && (
          <fieldset className="grid gap-1">
            <legend className="mb-1 font-semibold">{copy.care}</legend>
            {choices.map(({ value, name, help }) => (
              <label
                key={value}
                className="hover:bg-muted flex cursor-pointer items-start gap-3 rounded-lg px-2 py-2"
              >
                <input
                  className="mt-0.5"
                  type="radio"
                  name={group}
                  checked={
                    selectedMode === value ||
                    (!admin && selectedMode === "thinking" && value === "pro")
                  }
                  onChange={() => onMode(value)}
                />
                <span>
                  <span className="block font-medium">{name}</span>
                  <span className="text-muted-foreground block">{help}</span>
                </span>
              </label>
            ))}
          </fieldset>
        )}
        {canChooseModel && (
          <div>
            <label htmlFor={modelField} className="font-medium">
              {copy.model}
            </label>
            <select
              data-theme-part="field"
              id={modelField}
              className={selectClass}
              value={selectedModel?.name}
              aria-describedby={describedBy}
              onChange={(event) => onModel(event.target.value)}
            >
              {kept ? (
                <ModelGroups models={models}>{option}</ModelGroups>
              ) : (
                models.map(option)
              )}
            </select>
            {/* Mounted while the field shows, so a line that appears is announced. */}
            <p
              id={modelState}
              aria-live="polite"
              className={cn(
                "text-muted-foreground text-sm",
                stateLine && "mt-1",
              )}
            >
              {stateLine}
            </p>
            {showModelHelp && (
              <p id={modelHelp} className="text-muted-foreground mt-1 text-sm">
                {copy.modelAnswersOneWay(selectedModel.display_name)}
              </p>
            )}
          </div>
        )}
        {kept && (
          <ChatOptions
            {...kept}
            models={models}
            thinkingName={(mode, model) =>
              modelSupportsThinking(model) ? nameOf(mode) : null
            }
            openWho={() =>
              closeWorkspaceDialogThen(
                () => setOpen(false),
                () =>
                  trigger.current && openWhoCanSee(trigger.current, "models"),
              )
            }
          />
        )}
        <div className="border-t pt-1">
          <Button
            type="button"
            variant="ghost"
            className="h-auto min-h-11 w-full justify-start gap-3 px-2 text-left whitespace-normal"
            disabled={polishDisabled}
            aria-label={
              canUndoPolish ? t.inputBox.inputPolishUndo : copy.polish
            }
            data-testid="polish-input-button"
            onClick={() => {
              setOpen(false);
              if (canUndoPolish) onUndoPolish();
              else onPolish();
            }}
          >
            {canUndoPolish ? <Undo2 /> : <Sparkles />}
            <span>
              <span className="block">
                {canUndoPolish ? t.inputBox.inputPolishUndo : copy.polish}
              </span>
              <span className="text-muted-foreground block text-xs">
                {copy.polishHelp}
              </span>
            </span>
          </Button>
        </div>
        {admin && known && (canReason || onEffort) && (
          <div className="grid gap-2 border-t pt-2">
            <h3 className="font-semibold">{copy.advanced}</h3>
            {canReason && (
              <label className="flex items-center gap-3 px-2">
                <input
                  type="radio"
                  name={group}
                  checked={selectedMode === "thinking"}
                  onChange={() => onMode("thinking")}
                />
                {t.inputBox.reasoningMode}
              </label>
            )}
            {onEffort && (
              <label>
                {t.inputBox.reasoningEffort}
                <select
                  data-theme-part="field"
                  className={selectClass}
                  value={currentEffort ?? "medium"}
                  onChange={(event) => onEffort(event.target.value as Effort)}
                >
                  {minimumEffort && (
                    <option value="minimal">
                      {t.inputBox.reasoningEffortMinimal}
                    </option>
                  )}
                  <option value="low">{t.inputBox.reasoningEffortLow}</option>
                  <option value="medium">
                    {t.inputBox.reasoningEffortMedium}
                  </option>
                  <option value="high">{t.inputBox.reasoningEffortHigh}</option>
                </select>
              </label>
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
