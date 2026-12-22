import { Button } from "@/components/ui/button";
import { useFollowDirectory } from "@/core/channels/hooks";
import type { ChannelProvider } from "@/core/channels/types";

import { backFromChatApp } from "../settings/settings-dialog-store";

import { useAppText } from "./copy";
import { BOX, Copyable, FootBar, PackText } from "./guide-parts";
import { Notice } from "./parts";

/** What comes after an app is on, and what "Tell the others" opens. */
export function AppReady({
  p,
  connected,
  starting,
  connect,
}: {
  p: ChannelProvider;
  /** The reader has an account in this app already. */
  connected: boolean;
  /** Just switched on: it has its time to sign in before this is a fault. */
  starting: boolean;
  /** Leads to the connecting and starts it. */
  connect: () => void;
}) {
  const { say, product, stopped } = useAppText();
  const name = p.display_name;
  const bot = p.bot_name ?? product;
  const channel = p.guide?.channel;
  // An app that is not running yet shows by itself when it does.
  useFollowDirectory(!p.running);
  const message = say(
    `You can now write to ${product} from ${name}. In ${product}, open Settings, then Channels, then ${name}, and press Connect.`,
    `现在可以在 ${name} 中向 ${product} 发送消息。请在 ${product} 中依次打开“设置”、“渠道”、“${name}”，然后按“连接”。`,
  );
  return (
    <div className="flex grow flex-col gap-4 [&_strong]:font-bold">
      {p.running || starting ? (
        <Notice tone="ok" title={say(`${name} is on.`, `${name} 已开启。`)}>
          <p className="text-sm">
            {say(
              `In ${name} people find it under the name ${bot}.`,
              `在 ${name} 中，它的名称是 ${bot}。`,
            )}
          </p>
        </Notice>
      ) : (
        <Notice title={stopped} />
      )}
      {!connected && p.connectable !== false && (
        <section className="space-y-2">
          <h3 className="font-semibold [overflow-wrap:break-word]">
            {say("Connect your own account", "连接你自己的账号")}
          </h3>
          <p>
            {say(
              "It takes one message. You see at once whether everything works.",
              "只需发送一条消息，马上就能看到是否一切正常。",
            )}
          </p>
          <Button
            type="button"
            className="h-auto w-full whitespace-normal"
            onClick={connect}
          >
            {say("Connect my account", "连接我的账号")}
          </Button>
        </section>
      )}
      <section className="space-y-2">
        <h3 className="font-semibold [overflow-wrap:break-word]">
          {say("Tell the others", "告诉其他人")}
        </h3>
        <p>
          {say(
            "Each person connects their own account. A message you can send them:",
            "每个人连接自己的账号。你可以发送这条消息：",
          )}
        </p>
        <Copyable
          text={message}
          label={say("Copy", "复制")}
          refusal={say("Select the message and copy it.", "请选择并复制消息。")}
          box={(ref) => (
            <p
              ref={ref as React.RefObject<HTMLParagraphElement>}
              tabIndex={-1}
              className={`${BOX} [overflow-wrap:anywhere]`}
            >
              {message}
            </p>
          )}
        />
      </section>
      {channel && (
        <section className="space-y-2">
          <h3 className="font-semibold [overflow-wrap:break-word]">
            <PackText text={channel.title} />
          </h3>
          <p>
            <PackText text={channel.text} />
          </p>
        </section>
      )}
      <FootBar>
        <Button type="button" variant="outline" onClick={backFromChatApp}>
          {say("Done", "完成")}
        </Button>
      </FootBar>
    </div>
  );
}
