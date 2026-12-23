"use client";

import dynamic from "next/dynamic";
import { type ReactNode, useState } from "react";

import { selectReturnedWork } from "@/core/features/api";
import { useFeatures } from "@/core/features/hooks";

const Notice = dynamic(() =>
  import("./returned-work-notice").then((module) => module.ReturnedWorkNotice),
);

/**
 * Loads and asks nothing, except for somebody who was turned on again. Two
 * notices leave no room for the message box on a small phone, so the next one,
 * `children`, waits until this one has nothing to say.
 */
export function ReturnedWork({ children }: { children?: ReactNode }) {
  const flagged = useFeatures(selectReturnedWork).data === true;
  const [quiet, setQuiet] = useState(false);
  return (
    <>
      {flagged && <Notice onQuiet={setQuiet} />}
      {(!flagged || quiet) && children}
    </>
  );
}
