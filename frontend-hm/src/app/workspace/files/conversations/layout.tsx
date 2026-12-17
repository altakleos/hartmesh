"use client";

import { type ReactNode, useRef } from "react";

import { useSharing, useSnapshotList } from "@/core/shared-conversations/hooks";

import { ListPosition, type Position } from "./position";

export default function ConversationsLayout({
  children,
}: {
  children: ReactNode;
}) {
  const { scope } = useSharing();
  // A disabled observer keeps the existing pages only while this route
  // or its reader is mounted. The list still rechecks access on return.
  useSnapshotList(false, scope);
  const position = useRef<Position | null>(null);
  return (
    <ListPosition.Provider value={position}>{children}</ListPosition.Provider>
  );
}
