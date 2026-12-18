"use client";
import { MessageCircle } from "lucide-react";
import Image from "next/image";
import { createContext, useContext, useState, type ReactNode } from "react";

import { useFeatures } from "@/core/features/hooks";
import { cn } from "@/lib/utils";
export const PictureContext = createContext<Record<string, string> | undefined>(
  undefined,
);
export function ChannelPictures({ children }: { children: ReactNode }) {
  const { data } = useFeatures((features) => features.channel_pictures);
  return (
    <PictureContext.Provider value={data}>{children}</PictureContext.Provider>
  );
}
export function ChannelProviderIcon({
  provider,
  className,
}: {
  provider: string;
  className?: string;
}) {
  const picture = useContext(PictureContext)?.[provider.toLowerCase()];
  const [failed, setFailed] = useState<string>();
  const size = cn("size-5 shrink-0", className);
  return picture && picture !== failed ? (
    <Image
      src={picture}
      width={20}
      height={20}
      unoptimized
      alt=""
      className={cn(size, "object-contain")}
      onError={() => setFailed(picture)}
    />
  ) : (
    <MessageCircle className={size} aria-hidden="true" />
  );
}
