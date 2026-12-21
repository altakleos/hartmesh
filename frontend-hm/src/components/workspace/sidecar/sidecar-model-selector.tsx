import { CheckIcon } from "lucide-react";

import { PromptInputButton } from "@/components/ai-elements/prompt-input";
import { useI18n } from "@/core/i18n/hooks";
import { useRefreshModels } from "@/core/models/hooks";
import { modelOptionLabel } from "@/core/models/pick";
import type { Model } from "@/core/models/types";
import { cn } from "@/lib/utils";

import {
  ModelSelector,
  ModelSelectorContent,
  ModelSelectorInput,
  ModelSelectorItem,
  ModelSelectorList,
  ModelSelectorName,
  ModelSelectorTrigger,
} from "../../ai-elements/model-selector";

export function SidecarModelSelector({
  className,
  models,
  open,
  selectedModel,
  onModelSelect,
  onOpenChange,
}: {
  className?: string;
  models: Model[];
  open: boolean;
  selectedModel?: Model;
  onModelSelect: (modelName: string) => void;
  onOpenChange: (open: boolean) => void;
}) {
  const { t } = useI18n();
  const refreshModels = useRefreshModels();

  if (!selectedModel) {
    return null;
  }

  return (
    <ModelSelector
      open={open}
      onOpenChange={(next) => {
        // The marks change on the server; read them again at each opening.
        if (next) refreshModels();
        onOpenChange(next);
      }}
    >
      <ModelSelectorTrigger asChild>
        <PromptInputButton className={cn("min-w-0 px-2!", className)}>
          <div className="flex min-w-0 flex-col text-left">
            <ModelSelectorName className="truncate text-xs font-normal">
              {selectedModel.display_name}
            </ModelSelectorName>
          </div>
        </PromptInputButton>
      </ModelSelectorTrigger>
      <ModelSelectorContent>
        <ModelSelectorInput placeholder={t.inputBox.searchModels} />
        <ModelSelectorList>
          {models.map((model) => (
            <ModelSelectorItem
              key={model.name}
              value={model.name}
              onSelect={() => onModelSelect(model.name)}
            >
              <ModelSelectorName className="min-w-0 whitespace-normal">
                {modelOptionLabel(model, models, t.chatModels)}
              </ModelSelectorName>
              {model.name === selectedModel.name ? (
                <CheckIcon className="ml-auto size-4" />
              ) : (
                <div className="ml-auto size-4" />
              )}
            </ModelSelectorItem>
          ))}
        </ModelSelectorList>
      </ModelSelectorContent>
    </ModelSelector>
  );
}
