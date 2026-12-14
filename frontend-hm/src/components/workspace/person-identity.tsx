"use client";

import type { ReactNode } from "react";

import { useAuth } from "@/core/auth/AuthProvider";
import { usePeople } from "@/core/people/hooks";
import { cn } from "@/lib/utils";

type Identity = { email: string; name?: string | null };

export function personInitials(value: string): string {
  return value
    .split(/\s+/)
    .slice(0, 2)
    .map((word) => Array.from(word)[0]?.toUpperCase() ?? "")
    .join("");
}

export function PersonIdentity({
  person,
  className,
  suffix,
  withInitials = false,
  showAddress = true,
  detail,
}: {
  person: Identity;
  className?: string;
  suffix?: string;
  withInitials?: boolean;
  showAddress?: boolean;
  detail?: ReactNode;
}) {
  const name = person.name?.trim();
  const label = name?.length ? name : person.email;
  const identity = (
    <span
      className={cn(
        "block min-w-0 text-left [overflow-wrap:anywhere] whitespace-normal",
        !withInitials && className,
      )}
    >
      <span
        className={cn("block", withInitials ? "font-semibold" : "font-medium")}
      >
        {label}
        {suffix && ` ${suffix}`}
      </span>
      {name && showAddress && (
        <span className="text-muted-foreground block text-sm">
          {person.email}
        </span>
      )}
      {detail && (
        <span className="text-muted-foreground block text-sm">{detail}</span>
      )}
    </span>
  );
  if (!withInitials) return identity;
  return (
    <span className={cn("flex min-w-0 items-center gap-2.5", className)}>
      <PersonInitialsBadge label={label} byAddress={!name} />
      {identity}
    </span>
  );
}

export function PersonInitialsBadge({
  label,
  byAddress = false,
}: {
  label: string;
  byAddress?: boolean;
}) {
  return (
    <span
      aria-hidden="true"
      className="bg-primary text-primary-foreground grid size-8 shrink-0 place-items-center rounded-full text-xs font-semibold"
    >
      {personInitials(byAddress ? label.replace(/[.@]+/g, " ") : label)}
    </span>
  );
}

export function PersonIdentityById({
  id,
  fallback,
  suffix,
  withInitials,
  detail,
}: {
  id: string;
  fallback: string;
  suffix?: string;
  withInitials?: boolean;
  detail?: ReactNode;
}) {
  const { user } = useAuth();
  const isSelf = user?.id === id;
  const directory = usePeople(isSelf ? [] : [id]);
  const peer = directory.get(id)?.person;
  const person = isSelf ? user : peer?.active ? peer : null;
  if (person?.email || withInitials || detail)
    return (
      <PersonIdentity
        person={person?.email ? person : { email: fallback }}
        suffix={suffix}
        withInitials={withInitials}
        detail={detail}
      />
    );
  return (
    <span className="min-w-0 [overflow-wrap:anywhere] whitespace-normal">
      {fallback}
      {suffix && ` ${suffix}`}
    </span>
  );
}
