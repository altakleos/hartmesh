"use client";

import { useContext } from "react";

import { useAuth } from "@/core/auth/AuthProvider";
import { useBranding } from "@/core/features/hooks";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US-base";

import { ProviderSupportLink } from "./support-link";

/** Role-only checks must not depend on feature discovery. */
export function usePublicProvider() {
  return { administrator: useAuth(true)?.user?.system_role === "admin" };
}

export function ProviderIdentity() {
  // A failure screen may reuse support already read by this session.
  // It must not initiate another request during an outage.
  const { profile } = useBranding({ enabled: false });
  const copy = (useContext(I18nContext)?.t ?? enUS).blocking;
  return profile ? (
    <ProviderSupportLink provider={profile} copy={copy} />
  ) : null;
}
