"use client";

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
}: {
  person: Identity;
  className?: string;
  suffix?: string;
}) {
  const name = person.name?.trim();
  const label = name?.length ? name : person.email;
  return (
    <span
      className={cn(
        "block min-w-0 text-left [overflow-wrap:anywhere] whitespace-normal",
        className,
      )}
    >
      <span className="block font-medium">
        {label}
        {suffix && ` ${suffix}`}
      </span>
      {name && (
        <span className="text-muted-foreground block text-sm">
          {person.email}
        </span>
      )}
    </span>
  );
}

export function PersonIdentityById({
  id,
  fallback,
  suffix,
}: {
  id: string;
  fallback: string;
  suffix?: string;
}) {
  const { user } = useAuth();
  const isSelf = user?.id === id;
  const directory = usePeople(isSelf ? [] : [id]);
  const peer = directory.get(id)?.person;
  const person = isSelf ? user : peer?.active ? peer : null;
  return person?.email ? (
    <PersonIdentity person={person} suffix={suffix} />
  ) : (
    <span className="min-w-0 [overflow-wrap:anywhere] whitespace-normal">
      {fallback}
      {suffix && ` ${suffix}`}
    </span>
  );
}
