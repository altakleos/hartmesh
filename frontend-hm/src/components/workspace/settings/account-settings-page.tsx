"use client";

import { useQuery } from "@tanstack/react-query";
import { ChevronRightIcon, LogOutIcon } from "lucide-react";
import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { AccountExportDialog } from "@/components/workspace/account-export-dialog";
import {
  PersonIdentity,
  personInitials,
} from "@/components/workspace/person-identity";
import { useAuth } from "@/core/auth/AuthProvider";
import { loadSignInProviders } from "@/core/auth/sign-in-providers";
import { useI18n } from "@/core/i18n/hooks";
import { useAccountExportCopy } from "@/core/i18n/locales/account-export";
import { isStaticWebsiteOnly } from "@/core/static-mode";

import { ChangePasswordDialog } from "./change-password-dialog";
import { LinksForMe } from "./links-for-me";
import { OwnName } from "./own-name";
import { WholeName } from "./whole-name";

export function AccountSettingsPage() {
  const { user, logout } = useAuth();
  const { t } = useI18n();
  const exportCopy = useAccountExportCopy();
  const copy = t.settings.account;
  const providerId = user?.oauth_provider;
  const { data: providers } = useQuery({
    queryKey: ["sign-in-providers"],
    queryFn: loadSignInProviders,
    enabled: Boolean(providerId),
    retry: false,
  });
  const provider = providers
    ?.find(({ id }) => id === providerId)
    ?.display_name?.trim();
  const [passwordOpen, setPasswordOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [changed, setChanged] = useState(false);
  const passwordRow = useRef<HTMLButtonElement>(null);
  const exportRow = useRef<HTMLButtonElement>(null);

  if (!user) {
    return <p role="status">{t.common.loading}</p>;
  }

  const name = user.name?.trim();
  const initialsFrom = name?.length
    ? name
    : user.email.replace(/@.*$|[._-]/g, " ");
  const row =
    "control-target hover:bg-muted flex w-full min-w-0 items-center justify-between gap-3 border-b py-2.5 text-left [overflow-wrap:anywhere]";
  return (
    <section className="space-y-5">
      <div className="flex min-w-0 items-center gap-3">
        <span
          aria-hidden
          className="bg-primary text-primary-foreground grid size-11 shrink-0 place-items-center rounded-full text-sm font-semibold"
        >
          {personInitials(initialsFrom)}
        </span>
        <div className="grid min-w-0 justify-items-start">
          <PersonIdentity
            person={user}
            className="[&>span:first-child]:font-semibold"
          />
          {!providerId && !isStaticWebsiteOnly() && <OwnName user={user} />}
        </div>
      </div>
      <div className="space-y-2 text-sm [overflow-wrap:anywhere]">
        <p>
          {providerId ? (
            provider ? (
              <WholeName name={provider} text={copy.companySignInNamed} />
            ) : (
              copy.companySignIn
            )
          ) : (
            copy.passwordSignIn
          )}
        </p>
        {user.system_role === "admin" && <p>{copy.administrator}</p>}
      </div>
      <div>
        {!providerId && (
          <button
            className={row}
            type="button"
            ref={passwordRow}
            onClick={() => {
              setChanged(false);
              setPasswordOpen(true);
            }}
          >
            <span className="text-sm font-semibold">
              {copy.changePasswordTitle}
            </span>
            <ChevronRightIcon
              aria-hidden
              className="text-muted-foreground size-4 shrink-0"
            />
          </button>
        )}
        {!isStaticWebsiteOnly() && (
          <button
            className={row}
            type="button"
            ref={exportRow}
            onClick={() => setExportOpen(true)}
          >
            <span>
              <span className="block text-sm font-semibold">
                {exportCopy.menuItem}
              </span>
              <span className="text-muted-foreground block text-sm">
                {copy.downloadHint}
              </span>
            </span>
            <ChevronRightIcon
              aria-hidden
              className="text-muted-foreground size-4 shrink-0"
            />
          </button>
        )}
      </div>
      <p role="status" className={changed ? "text-ok text-sm" : "sr-only"}>
        {changed && copy.passwordChangedSuccess}
      </p>
      <LinksForMe />
      <div className="space-y-2 border-t pt-4">
        <Button type="button" variant="outline" onClick={() => void logout()}>
          <LogOutIcon aria-hidden />
          {copy.signOut}
        </Button>
        <p className="text-muted-foreground text-sm">{copy.signOutHint}</p>
      </div>
      {passwordOpen && (
        <ChangePasswordDialog
          opener={passwordRow}
          close={() => setPasswordOpen(false)}
          changed={() => {
            setPasswordOpen(false);
            setChanged(true);
          }}
        />
      )}
      {exportOpen && (
        <AccountExportDialog
          open
          onOpenChange={setExportOpen}
          returnFocus={exportRow}
        />
      )}
    </section>
  );
}
