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

type Mode = "flash" | "pro" | "ultra" | "thinking";
type Effort = "minimal" | "low" | "medium" | "high";

export function ComposerOptions({
  selectedMode,
  selectedModel,
  models,
  onMode,
  onModel,
  admin,
  canReason,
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
  selectedModel?: string;
  models: { name: string; display_name: string }[];
  onMode: (mode: Mode) => void;
  onModel: (model: string) => void;
  admin: boolean;
  canReason: boolean;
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
          className="min-h-11 gap-1 px-2"
          aria-label={copy.answering(current)}
          disabled={disabled}
          data-testid="composer-options"
        >
          {current}
          <ChevronDown />
        </Button>
      </DialogTrigger>
      <DialogContent aria-describedby={undefined} className="gap-3 text-sm">
        <DialogHeader>
          <DialogTitle>{copy.options}</DialogTitle>
        </DialogHeader>
        <fieldset className="grid gap-1">
          <legend className="mb-1 font-semibold">{copy.care}</legend>
          {choices.map(({ value, name, help }) => (
            <label
              key={value}
              className="hover:bg-muted flex min-h-11 cursor-pointer items-start gap-3 rounded-lg px-2 py-1"
            >
              <input
                className="accent-primary mt-1 size-4 shrink-0"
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
        {models.length > 1 && (
          <label className="font-medium">
            {copy.model}
            <select
              className={selectClass}
              value={selectedModel}
              onChange={(event) => onModel(event.target.value)}
            >
              {models.map((model) => (
                <option key={model.name} value={model.name}>
                  {model.display_name}
                </option>
              ))}
            </select>
          </label>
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
        {admin && (
          <div className="grid gap-2 border-t pt-2">
            <h3 className="font-semibold">{copy.advanced}</h3>
            {canReason && (
              <label className="flex min-h-11 items-center gap-3 px-2">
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
