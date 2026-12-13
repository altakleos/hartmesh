"use client";

import { createContext, useContext, useRef, type ReactNode } from "react";

type NavigationGuard = (destination: string, opener: HTMLElement) => boolean;

const WorkspaceNavigation =
  createContext<React.RefObject<NavigationGuard | null> | null>(null);

export function WorkspaceNavigationProvider({
  children,
}: {
  children: ReactNode;
}) {
  const guard = useRef<NavigationGuard | null>(null);
  return (
    <WorkspaceNavigation.Provider value={guard}>
      {children}
    </WorkspaceNavigation.Provider>
  );
}

export function useWorkspaceNavigationGuard() {
  return useContext(WorkspaceNavigation);
}
