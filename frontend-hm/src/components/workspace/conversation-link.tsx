import Link from "next/link";

import {
  ThreadChannelBadge,
  ThreadChannelIcon,
} from "@/components/workspace/thread-channel-source";
import type { ChannelThreadSource } from "@/core/threads/utils";
import { formatTimeAgo } from "@/core/utils/datetime";

export function ConversationLink({
  href,
  title,
  updatedAt,
  source,
}: {
  href: string;
  title: string;
  updatedAt?: string;
  source: ChannelThreadSource | null;
}) {
  return (
    <Link href={href} className="flex flex-col gap-2 border-b p-4">
      <div className="flex min-w-0 items-center gap-2">
        <ThreadChannelIcon source={source} />
        <div className="min-w-0 flex-1 truncate">{title}</div>
        <ThreadChannelBadge source={source} className="hidden sm:inline-flex" />
      </div>
      {updatedAt && (
        <div className="text-muted-foreground text-sm">
          {formatTimeAgo(updatedAt)}
        </div>
      )}
    </Link>
  );
}
