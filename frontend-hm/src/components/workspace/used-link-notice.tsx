"use client";

import dynamic from "next/dynamic";

import { selectPasswordLinks } from "@/core/features/api";
import { useFeatures } from "@/core/features/hooks";

const Block = dynamic(() =>
  import("./used-link-notice-block").then(
    (module) => module.UsedLinkNoticeBlock,
  ),
);

/** Loads and asks nothing, except for somebody who has to be told. */
export function UsedLinkNotice() {
  return useFeatures(selectPasswordLinks).data?.news ? <Block /> : null;
}
