"use client";

import { LoaderCircleIcon } from "lucide-react";
import {
  type CSSProperties,
  type FormEvent,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import type {
  ChannelProvider,
  ChannelRuntimeConfigValues,
} from "@/core/channels/types";
import { useI18n } from "@/core/i18n/hooks";
import { useChannelsCopy } from "@/core/i18n/locales/channels";

type ChannelRuntimeConfigDialogProps = {
  provider: ChannelProvider | null;
  open: boolean;
  submitting: boolean;
  error?: string;
  onOpenChange: (open: boolean) => void;
  onCloseAutoFocus?: (event: Event) => void;
  onSubmit: (
    provider: ChannelProvider,
    values: ChannelRuntimeConfigValues,
  ) => void;
};

type SecretInputStyle = CSSProperties & {
  WebkitTextSecurity?: "disc";
};

const SECRET_INPUT_STYLE: SecretInputStyle = {
  WebkitTextSecurity: "disc",
};

export function ChannelRuntimeConfigDialog({
  provider,
  open,
  submitting,
  error,
  onOpenChange,
  onCloseAutoFocus,
  onSubmit,
}: ChannelRuntimeConfigDialogProps) {
  const { t } = useI18n();
  const channelCopy = useChannelsCopy();
  const alert = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    if (error) alert.current?.focus();
  }, [error]);
  const [values, setValues] = useState<ChannelRuntimeConfigValues>({});
  const fields = useMemo(
    () => provider?.credential_fields ?? [],
    [provider?.credential_fields],
  );
  const credentialValues = useMemo<ChannelRuntimeConfigValues>(
    () => provider?.credential_values ?? {},
    [provider?.credential_values],
  );

  useEffect(() => {
    if (!open || !provider) {
      setValues({});
      return;
    }
    setValues(
      Object.fromEntries(
        fields.map((field) => [field.name, credentialValues[field.name] ?? ""]),
      ) as ChannelRuntimeConfigValues,
    );
  }, [credentialValues, fields, open, provider]);

  if (!provider) {
    return null;
  }

  const isEditing = provider.configured;

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    onSubmit(provider, values);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent onCloseAutoFocus={onCloseAutoFocus}>
        <form onSubmit={handleSubmit} className="space-y-4">
          <DialogHeader>
            <DialogTitle>
              {isEditing
                ? channelCopy.setupEditTitle(provider.display_name)
                : channelCopy.setupTitle(provider.display_name)}
            </DialogTitle>
            <DialogDescription>
              {channelCopy.setupDescription}
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-3">
            {fields.map((field) => {
              const inputId = `channel-${provider.provider}-${field.name}`;
              const isSecretField = field.type === "password";
              return (
                <div key={field.name} className="space-y-1.5">
                  <label
                    htmlFor={inputId}
                    className="text-sm leading-none font-medium"
                  >
                    {field.label}
                  </label>
                  <Input
                    id={inputId}
                    type="text"
                    value={values[field.name] ?? ""}
                    required={field.required}
                    autoComplete="off"
                    autoCorrect="off"
                    autoCapitalize="none"
                    spellCheck={false}
                    data-1p-ignore={isSecretField ? "true" : undefined}
                    data-bwignore={isSecretField ? "true" : undefined}
                    data-form-type={isSecretField ? "other" : undefined}
                    data-lpignore={isSecretField ? "true" : undefined}
                    style={isSecretField ? SECRET_INPUT_STYLE : undefined}
                    onChange={(event) => {
                      setValues((current) => ({
                        ...current,
                        [field.name]: event.target.value,
                      }));
                    }}
                  />
                </div>
              );
            })}
          </div>

          {error && (
            <p
              role="alert"
              ref={alert}
              tabIndex={-1}
              className="text-bad text-sm"
            >
              {error}
            </p>
          )}
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={submitting}
              onClick={() => onOpenChange(false)}
            >
              {t.common.cancel}
            </Button>
            <Button type="submit" disabled={submitting}>
              {submitting ? (
                <LoaderCircleIcon className="animate-spin" />
              ) : null}
              {isEditing ? channelCopy.saveChanges : channelCopy.saveAndConnect}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
