"use client";

import dynamic from "next/dynamic";

import { selectReturnedWork } from "@/core/features/api";
import { useFeatures } from "@/core/features/hooks";

const Notice = dynamic(() =>
  import("./returned-work-notice").then((module) => module.ReturnedWorkNotice),
);

/** Loads and asks nothing, except for somebody who was turned on again. */
export function ReturnedWork() {
  return useFeatures(selectReturnedWork).data === true ? <Notice /> : null;
}
