import { describe, expect, test } from "@rstest/core";

import { createEnUS } from "@/core/i18n/locales/en-US";
import type { Translations } from "@/core/i18n/locales/types";
import { createZhCN } from "@/core/i18n/locales/zh-CN";
import { sentenceSubject } from "@/core/i18n/sentence-subject";
import {
  DEFAULT_IDENTITY,
  type ProductIdentity,
} from "@/core/product/identity";
import { providerForReader } from "@/core/product/provider-display";

const product = "Juniper Desk";
const provider = "Cedar Service";
const supportURL = "https://help.example.test/";
const logo = "data:image/png;base64,AAAA";
const identity: ProductIdentity = {
  schema_version: 1,
  mode: "configured",
  name: product,
  product: { name: product, logo, browser_icon: logo },
  provider: { name: provider, support_url: supportURL, logo },
};
const unshown = {
  administrator: false,
  providerName: null,
  providerLabel: null,
  supportURL: null,
  profile: null,
};

describe("the provider details allowed by the session role", () => {
  test.each(["user", undefined])(
    "withholds every display value for %s",
    (role) => {
      expect(
        providerForReader(role, identity, "your service provider"),
      ).toEqual(unshown);
      expect(
        providerForReader(role, DEFAULT_IDENTITY, "your service provider", {
          providerName: provider,
          supportURL,
        }),
      ).toEqual(unshown);
    },
  );

  test("an administrator gets the verified name, link and mark before older branding", () => {
    expect(
      providerForReader("admin", identity, "your service provider", {
        providerName: "Older Name",
        supportURL: "https://old.example.test/",
      }),
    ).toEqual({
      administrator: true,
      providerName: provider,
      providerLabel: provider,
      supportURL,
      profile: identity.provider,
    });
  });

  test("an administrator gets the localized fallback without a link if there is no name", () => {
    expect(
      providerForReader("admin", DEFAULT_IDENTITY, "your service provider", {
        providerName: null,
        supportURL,
      }),
    ).toEqual({
      administrator: true,
      providerName: null,
      providerLabel: "your service provider",
      supportURL: null,
      profile: null,
    });
  });
});

// These static resource strings are used only in administrator surfaces.
const administratorStaticEntries = new Set([
  "agentInstances.providerFallback",
  "agentInstances.connections.reasons.agent-credential",
  "connections.services.setup.doneByProvider",
  "connections.services.switchedOnByProvider",
  "settings.about.unnamedProviderVersionHint",
  "settings.providerEnablement",
  "settings.skills.installAdminRequired",
  "synths.company.providerOnly",
  "synths.company.accountOffNote",
]);

function staticEntries(value: object, root = ""): Array<[string, string]> {
  return Object.entries(value).flatMap(([key, entry]) => {
    const path = root ? `${root}.${key}` : key;
    if (typeof entry === "string") return [[path, entry]];
    if (entry && typeof entry === "object") return staticEntries(entry, path);
    return [];
  });
}

function assertMemberCopy(t: Translations) {
  const { providerLabel } = providerForReader(
    "user",
    identity,
    t.agentInstances.providerFallback,
  );
  const name = "Maple";
  const host = "files.example.test";
  const date = "December 4";
  const notice = t.agentInstances.unavailable;
  const forbidden =
    /Cedar Service|https:\/\/help\.example\.test\/|your (?:service )?provider|你的(?:服务)?提供方|服务提供方必须|Reference for support|供支持参考/i;
  const roleAware: Record<string, string> = {
    "agentInstances.unavailable.askAdmin": notice.askAdmin,
    "agentInstances.unavailable.agentsPaused":
      notice.agentsPaused(providerLabel),
    "agentInstances.unavailable.serverMoved": notice.serverMoved(
      name,
      providerLabel,
    ),
    "agentInstances.unavailable.diskTooSmall":
      notice.diskTooSmall(providerLabel),
    "agentInstances.unavailable.storageMissing":
      notice.storageMissing(providerLabel),
    "agentInstances.unavailable.storageUnreadable":
      notice.storageUnreadable(providerLabel),
    "agentInstances.unavailable.serverNotReadyFiles":
      notice.serverNotReadyFiles(providerLabel),
    "agentInstances.unavailable.serverCheckFailedFiles":
      notice.serverCheckFailedFiles(providerLabel),
    "agentInstances.settings.deleteUnverified":
      t.agentInstances.settings.deleteUnverified(name, providerLabel),
    "agentInstances.connections.credentialReserved":
      t.agentInstances.connections.credentialReserved,
    "runProgress.residentStartFailed": t.runProgress.residentStartFailed(
      name,
      t.agentInstances.administratorSupport,
    ),
    "agentWork.contained.operator": t.agentWork.contained.operator(
      name,
      providerLabel,
    ),
    "synths.refusals.synth-none-free":
      t.synths.refusals["synth-none-free"](providerLabel),
    "synths.card.assignedWithoutActor":
      t.synths.card.assignedWithoutActor(date),
    "synths.header.ownerSetWithoutActor": t.synths.header.ownerSetWithoutActor(
      name,
      date,
    ),
    "synths.header.handedOverWithoutActor":
      t.synths.header.handedOverWithoutActor(name, "Alex", date),
    "sandboxNetwork.blocked": t.sandboxNetwork.blocked(
      name,
      host,
      5,
      providerLabel,
    ),
    "sandboxNetwork.denied": t.sandboxNetwork.denied(name, host, providerLabel),
    "sandboxNetwork.deniedAsk": t.sandboxNetwork.deniedAsk(
      name,
      host,
      "Alex",
      providerLabel,
    ),
    "sandboxNetwork.deniedAskOwnerless": t.sandboxNetwork.deniedAskOwnerless(
      name,
      host,
      providerLabel,
    ),
    "telegramBots.unavailable.hostChanged":
      t.telegramBots.unavailable.hostChanged({ provider: providerLabel }),
    "telegramBots.state.unreadableHost": t.telegramBots.state.unreadableHost({
      provider: providerLabel,
    }),
    "settings.customizationUnavailable": t.settings.customizationUnavailable,
    "settings.skills.installUnavailable": t.settings.skills.installUnavailable,
    "settings.skills.overrideDescription":
      t.settings.skills.overrideDescription,
  };

  for (const [path, copy] of [
    ...Object.entries(roleAware),
    ...staticEntries(t).filter(
      ([path]) => !administratorStaticEntries.has(path),
    ),
  ]) {
    expect(copy, path).not.toMatch(forbidden);
  }
}

for (const [locale, t] of [
  ["en-US", createEnUS(product)],
  ["zh-CN", createZhCN(product)],
] as const) {
  test(`${locale} keeps provider details out of copy given to a member`, () => {
    assertMemberCopy(t);
  });
  test(`${locale} detects a provider name added to member copy`, () => {
    const changed = {
      ...t,
      agentInstances: {
        ...t.agentInstances,
        unavailable: {
          ...t.agentInstances.unavailable,
          agentsPaused: () => provider,
        },
      },
    };
    expect(() => assertMemberCopy(changed)).toThrow();
  });
}


test.each([
  [null, "Your service provider"],
  ["Example Provider", "Example Provider"],
  ["example Provider", "example Provider"],
  ["your service provider", "your service provider"],
] as const)(
  "starts provider sentences without editing the name %s",
  (name, expected) => {
    const t = createEnUS(product);
    const details = providerForReader(
      "admin",
      DEFAULT_IDENTITY,
      t.agentInstances.providerFallback,
      { providerName: name, supportURL: null },
    );
    const subject = sentenceSubject(
      details.providerName,
      details.providerLabel!,
    );
    expect(t.synths.list.unavailableHelp(subject)).toBe(
      expected + " can say why, and when they will be.",
    );
    expect(t.synths.card.assignedByProvider(subject, "May 6")).toBe(
      expected + " made you the owner, May 6",
    );
    expect(
      t.agentInstances.unavailable.agentsPaused(details.providerLabel),
    ).toBe("Synths are paused by " + (name ?? "your service provider") + ".");
  },
);
