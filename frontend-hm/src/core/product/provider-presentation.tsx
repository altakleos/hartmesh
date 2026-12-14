"use client";

import { useContext } from "react";

import { useAuth } from "@/core/auth/AuthProvider";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US-base";

import { useProductIdentity } from "./context";
import { providerForReader } from "./provider-display";
import { ProviderSupportLink } from "./support-link";

/** Read provider details from the public identity without a new request. */
export function usePublicProvider() {
  const identity = useProductIdentity();
  const role = useAuth(true)?.user?.system_role;
  const t = useContext(I18nContext)?.t ?? enUS;
  return providerForReader(role, identity, t.agentInstances.providerFallback);
}

export function ProviderIdentity() {
  const { profile } = usePublicProvider();
  const copy = (useContext(I18nContext)?.t ?? enUS).blocking;
  return profile ? (
    <ProviderSupportLink provider={profile} copy={copy} />
  ) : null;
}
