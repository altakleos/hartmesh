import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import { waitFor } from "@testing-library/react";

rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "" }));
const auth = rs.hoisted(() => ({
  user: { id: "admin-1", system_role: "admin", permissions: [] as string[] },
}));
rs.mock("@/core/auth/AuthProvider", () => ({ useAuth: () => auth }));
rs.mock("@/core/agents/hooks", () => ({
  useAgents: () => ({ agents: [], isLoading: false }),
}));
rs.mock("next/navigation", () => ({
  usePathname: () => "/workspace",
  useRouter: () => ({ replace: rs.fn(), push: rs.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

import { fetch } from "@/core/api/fetcher";
import type { ChannelGuide, ChannelProvider } from "@/core/channels/types";

import {
  account,
  app,
  closeChannels,
  Installation,
  openChannels,
  queries,
} from "./support";

const both = (en: string) => ({ en, zh: `中 ${en}` });
const guide: ChannelGuide = {
  intro: both("Make a **paper** app first."),
  steps: [
    {
      title: both("Build it"),
      text: both("The site opens."),
      link: {
        label: both("Visit the maker"),
        url: "https://maker.example.test/new",
      },
      do: [both("Pick a **shop**.")],
      note: both("Two notices are expected."),
      paste: {
        label: both("Nothing filled in?"),
        text: both("Copy them by hand."),
        settings: '{\n  "name": "Harbor"\n}',
      },
      key: null,
    },
    {
      title: both("Bot key"),
      text: null,
      link: null,
      do: [both("Copy the bot key.")],
      note: null,
      paste: null,
      key: "bot_token",
    },
  ],
  keys: {
    bot_token: { begins: "xoxb-", again: both("Look under **Keys**.") },
  },
  refusals: { "link-disabled": both("The line is **shut** there.") },
  channel: { title: both("In a channel"), text: both("Ask it in.") },
};
const without = {
  configured: false,
  running: false,
  switched_on: false,
  connected_count: 0,
  credential_values: {},
};
/** What Slack could be before the provider had an app to offer. */
const STATES: Record<string, Partial<ChannelProvider>> = {
  "never set up": { ...without, guide },
  "never set up, without a guide": without,
  "never set up, not tested": { ...without, guide, unverified: true },
  running: { guide, bot_name: "Skipper" },
  "switched off": { guide, running: false, switched_on: false },
  "not running": { guide, running: false },
  "its line refused": { guide, running: false, reason: "link-disabled" },
};
const PATHS = {
  admin: ["", "slack", "company", "company/slack/setup", "company/slack/ready"],
  user: ["", "slack", "company/slack/setup"],
};

let place: Installation;
beforeEach(() => {
  place = new Installation();
  place.telegram = null;
  rs.mocked(fetch).mockImplementation(async (...args) =>
    place.fetch(...(args as Parameters<typeof globalThis.fetch>)),
  );
});
afterEach(closeChannels);

/** Every element with the letters of its own and what else a person is told by it. */
function outline(root: Element) {
  return [root, ...root.querySelectorAll("*")].flatMap((part) => {
    const own = [...part.childNodes]
      .filter((node) => node.nodeType === Node.TEXT_NODE)
      .map((node) => node.textContent)
      .join("|");
    const marks = [
      "role",
      "aria-label",
      "aria-disabled",
      "aria-expanded",
      "disabled",
      "href",
      "name",
      "type",
    ].flatMap((name) =>
      part.hasAttribute(name) ? `${name}=${part.getAttribute(name)}` : [],
    );
    return own || marks.length
      ? [`${part.tagName.toLowerCase()} [${marks.join(", ")}] ${own}`]
      : [];
  });
}

for (const role of ["admin", "user"] as const)
  for (const zh of [false, true])
    for (const [state, entry] of Object.entries(STATES))
      it(`draws Slack as before for an answer without the provider's app: ${state}, ${role}, Chinese ${zh}`, async () => {
        const admin = role === "admin";
        auth.user.system_role = role;
        place.admin = admin;
        place.apps = [
          app(entry),
          app({ provider: "discord", display_name: "Discord" }),
        ];
        place.accounts = entry.configured === false ? [] : [account()];
        const drawn: Record<string, string[]> = {};
        for (const path of PATHS[role]) {
          openChannels(path, { zh, admin });
          await waitFor(() => {
            expect(place.reads("/api/channels/connections")).toBeGreaterThan(0);
            expect(queries().isFetching()).toBe(0);
          });
          drawn[path || "channels"] = outline(
            document.querySelector("section")!,
          );
          expect(drawn[path || "channels"]!.length).toBeGreaterThan(2);
          expect(place.calls.join()).not.toContain("/slack/app");
          closeChannels();
          place.calls = [];
        }
        expect(drawn).toMatchSnapshot();
      });
