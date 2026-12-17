import { createContext, type RefObject } from "react";
export type Position = { scope: string; id: string; scroll: number };
export const ListPosition = createContext<RefObject<Position | null> | null>(
  null,
);
