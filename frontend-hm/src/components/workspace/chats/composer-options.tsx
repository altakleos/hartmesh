import { ChevronDown, Sparkles, Undo2 } from "lucide-react";
import { useId, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { useI18n } from "@/core/i18n/hooks";
import type { Model } from "@/core/models/types";
import {
  modelSupportsThinking,
  offersReasoningMode,
} from "@/core/threads/run-context";
import { cn } from "@/lib/utils";

type Mode = "flash" | "pro" | "ultra" | "thinking";
type Effort = "minimal" | "low" | "medium" | "high";
type OptionModel = Pick<
  Model,
  "name" | "display_name" | "supports_thinking" | "supports_reasoning_effort"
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
}) {
  const { t } = useI18n();
  const copy = t.composer;
  const group = useId();
  const modelField = useId();
  const modelHelp = useId();
  const canThink = modelSupportsThinking(selectedModel);
  const canReason = offersReasoningMode(selectedModel);
  const canChooseModel = models.length > 1;
  const otherModelsCanThink = models.some(modelSupportsThinking);
  const showModelHelp =
    canChooseModel && selectedModel && !canThink && otherModelsCanThink;
  const [open, setOpen] = useState(false);
  const choices = [
    { value: "flash", name: copy.quick, help: copy.quickHelp },
    { value: "pro", name: copy.careful, help: copy.carefulHelp },
    { value: "ultra", name: copy.thorough, help: copy.thoroughHelp },
  ] as const;
  const current =
    choices.find(({ value }) => value === selectedMode)?.name ??
    (admin ? t.inputBox.reasoningMode : copy.careful);
  const selectClass =
    "bg-surface border-input mt-1 block min-h-11 w-full rounded-lg border px-2";

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          className={cn("min-h-11 gap-1 px-2", !canThink && "has-[>svg]:px-2")}
          aria-label={canThink ? copy.answering(current) : copy.options}
          disabled={disabled}
          data-testid="composer-options"
        >
          {canThink ? current : copy.optionsShort}
          <ChevronDown />
        </Button>
      </DialogTrigger>
      <DialogContent aria-describedby={undefined} className="gap-3 text-sm">
        <DialogHeader>
          <DialogTitle>{copy.options}</DialogTitle>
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
              aria-describedby={showModelHelp ? modelHelp : undefined}
              onChange={(event) => onModel(event.target.value)}
            >
              {models.map((model) => (
                <option key={model.name} value={model.name}>
                  {model.display_name}
                </option>
              ))}
            </select>
            {showModelHelp && (
              <p id={modelHelp} className="text-muted-foreground mt-1 text-sm">
                {copy.modelAnswersOneWay(selectedModel.display_name)}
              </p>
            )}
          </div>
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
        {admin && (canReason || onEffort) && (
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
