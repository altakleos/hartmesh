"use client";

import { type FormEvent, type RefObject, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { fetch } from "@/core/api/fetcher";
import { useI18n } from "@/core/i18n/hooks";

export function ChangePasswordDialog({
  opener,
  close,
  changed,
}: {
  opener: RefObject<HTMLButtonElement | null>;
  close: () => void;
  changed: () => void;
}) {
  const { t } = useI18n();
  const copy = t.settings.account;
  const current = useRef<HTMLInputElement>(null);
  const next = useRef<HTMLInputElement>(null);
  const saving = useRef(false);
  const [show, setShow] = useState(false);
  const [currentError, setCurrentError] = useState("");
  const [newError, setNewError] = useState("");
  const [requestError, setRequestError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving.current || !current.current || !next.current) return;
    const currentPassword = current.current.value;
    const newPassword = next.current.value;
    setCurrentError(currentPassword ? "" : copy.passwordCurrentRequired);
    setNewError(newPassword.length < 8 ? copy.passwordTooShort : "");
    setRequestError("");
    if (!currentPassword || newPassword.length < 8) {
      (currentPassword ? next : current).current?.focus();
      return;
    }

    saving.current = true;
    try {
      const response = await fetch("/api/v1/auth/change-password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          current_password: currentPassword,
          new_password: newPassword,
        }),
      });
      if (response.ok) {
        changed();
        return;
      }
      if (response.status === 400) {
        const body = await response.json();
        if ((body?.detail?.code ?? body?.code) === "invalid_credentials") {
          setCurrentError(copy.passwordCurrentWrong);
          if (current.current) {
            current.current.value = "";
            current.current.focus();
          }
          return;
        }
      }
      if (response.status === 422) {
        const body = await response.json();
        if (
          Array.isArray(body?.detail) &&
          body.detail.some(
            (item: { loc?: unknown }) =>
              Array.isArray(item?.loc) && item.loc.at(-1) === "new_password",
          )
        ) {
          setNewError(copy.passwordTooCommon);
          next.current?.focus();
          return;
        }
      }
      setRequestError(
        response.status === 429
          ? t.login.tooManyTries.join(" ")
          : copy.passwordFailed,
      );
    } catch {
      setRequestError(copy.passwordFailed);
    } finally {
      saving.current = false;
    }
  }

  const type = show ? "text" : "password";
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) close();
      }}
    >
      <DialogContent
        returnFocus={opener}
        aria-describedby={undefined}
        onOpenAutoFocus={(event) => {
          if (current.current) {
            event.preventDefault();
            current.current.focus();
          }
        }}
      >
        <DialogHeader className="min-h-11 justify-center border-b">
          <DialogTitle>{copy.changePasswordTitle}</DialogTitle>
        </DialogHeader>
        <form
          className="min-w-0 space-y-4"
          onSubmit={(event) => void submit(event)}
          noValidate
        >
          {requestError && (
            <p
              className="border-bad bg-bad-bg text-bad rounded-md border p-3 text-sm"
              role="alert"
            >
              {requestError}
            </p>
          )}
          <div className="space-y-1.5">
            <label
              htmlFor="account-current-password"
              className="text-sm font-semibold"
            >
              {copy.currentPassword}
            </label>
            <Input
              id="account-current-password"
              ref={current}
              type={type}
              autoComplete="current-password"
              aria-invalid={Boolean(currentError)}
              aria-describedby={
                currentError ? "account-current-password-error" : undefined
              }
              onChange={() => setCurrentError("")}
            />
            {currentError && (
              <p
                id="account-current-password-error"
                className="text-bad text-sm"
                role="alert"
              >
                {currentError}
              </p>
            )}
          </div>
          <div className="space-y-1.5">
            <label
              htmlFor="account-new-password"
              className="text-sm font-semibold"
            >
              {copy.newPassword}
            </label>
            <Input
              id="account-new-password"
              ref={next}
              type={type}
              autoComplete="new-password"
              aria-invalid={Boolean(newError)}
              aria-describedby={
                newError
                  ? "account-new-password-hint account-new-password-error"
                  : "account-new-password-hint"
              }
              onChange={() => setNewError("")}
            />
            <p
              id="account-new-password-hint"
              className="text-muted-foreground text-sm"
            >
              {copy.passwordHint}
            </p>
            {newError && (
              <p
                id="account-new-password-error"
                className="text-bad text-sm"
                role="alert"
              >
                {newError}
              </p>
            )}
          </div>
          <div>
            <label className="flex items-center gap-1 text-sm">
              <input
                type="checkbox"
                checked={show}
                onChange={(event) => setShow(event.target.checked)}
              />
              {copy.showPasswords}
            </label>
            <p className="text-muted-foreground text-sm">
              {copy.passwordSessions}
            </p>
          </div>
          <DialogFooter className="grid grid-cols-2 border-t pt-3 md:flex">
            <Button
              className="h-auto px-2 whitespace-normal"
              variant="outline"
              type="button"
              onClick={close}
            >
              {t.common.cancel}
            </Button>
            <Button className="h-auto px-2 whitespace-normal" type="submit">
              {copy.changePasswordTitle}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
