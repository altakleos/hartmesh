import { useId, useRef, useState, type RefObject } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/core/i18n/hooks";
import { useRenameThread } from "@/core/threads/hooks";

export function ConversationRenameDialog({
  title,
  threadId,
  close,
  returnFocus,
}: {
  title: string;
  threadId: string;
  close: () => void;
  returnFocus: RefObject<HTMLElement | null>;
}) {
  const { t } = useI18n();
  const rename = useRenameThread();
  const field = useRef<HTMLInputElement>(null);
  const saving = useRef(false);
  const fieldId = useId();
  const errorId = useId();
  const [value, setValue] = useState(title);
  const [error, setError] = useState<string>();

  async function submit() {
    if (saving.current) return;
    const name = value.trim();
    if (!name) {
      setError(t.chatHeader.emptyName);
      field.current?.focus();
      return;
    }
    saving.current = true;
    setError(undefined);
    try {
      await rename.mutateAsync({ threadId, title: name });
      close();
    } catch (failure) {
      setError(
        failure instanceof Error ? failure.message : t.common.renameFailed,
      );
      field.current?.focus();
    } finally {
      saving.current = false;
    }
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !saving.current) close();
      }}
    >
      <DialogContent
        aria-describedby={undefined}
        returnFocus={returnFocus}
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          field.current?.focus();
          field.current?.select();
        }}
      >
        <DialogHeader>
          <DialogTitle className="text-base">{t.chatHeader.rename}</DialogTitle>
        </DialogHeader>
        <form
          className="grid gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            void submit();
          }}
        >
          <div className="grid gap-1.5">
            <label htmlFor={fieldId} className="text-sm font-medium">
              {t.chatHeader.name}
            </label>
            <Input
              id={fieldId}
              ref={field}
              value={value}
              onChange={(event) => {
                setValue(event.target.value);
                setError(undefined);
              }}
              aria-invalid={!!error}
              aria-describedby={error ? errorId : undefined}
            />
            {error && (
              <p className="text-destructive text-sm" id={errorId} role="alert">
                {error}
              </p>
            )}
          </div>
          <DialogFooter className="grid grid-cols-2 md:flex">
            <Button
              type="button"
              variant="outline"
              disabled={rename.isPending}
              onClick={close}
            >
              {t.common.cancel}
            </Button>
            <Button type="submit" disabled={rename.isPending}>
              {t.common.save}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
