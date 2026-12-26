import { describe, expect, it } from "@rstest/core";

import {
  creationRefusal,
  pausedNotice,
  refusedFile,
  synthRefusal,
} from "@/core/agent-instances/refusals";
import { enUS, zhCN } from "@/core/i18n/locales";

const owner = { name: "Nova", isOwner: true, owner: "Ana" };
const colleague = { name: "Nova", isOwner: false, owner: "Ana" };
const ownerless = { name: "Nova", isOwner: false, owner: null };

describe("refusal sentences name only what their reader can do", () => {
  it("says what a task still waits for when it is to run now", () => {
    expect(
      [enUS, zhCN].map((t) => synthRefusal(t, "piece-waits", owner)),
    ).toEqual([
      "This task still waits for an answer or for “Resume”. Go on with that first.",
      "此任务仍在等待回答或“恢复执行”。请先处理。",
    ]);
  });

  it("has three forms for full files", () => {
    expect(synthRefusal(enUS, "files-full", owner)).toContain(
      "delete files on Nova's Files tab",
    );
    expect(synthRefusal(enUS, "files-full", colleague)).toContain(
      "ask Ana to remove files from the library",
    );
    expect(synthRefusal(enUS, "files-full", ownerless)).not.toMatch(/ask/i);
  });

  it("tells the owner to resume, others whom to ask, and a synth without an owner that an administrator assigns one", () => {
    expect(synthRefusal(enUS, "synth-paused", owner)).toBe(
      "Nova is paused. Resume it on the Settings tab.",
    );
    expect(synthRefusal(enUS, "synth-paused", colleague)).toContain(
      "until Ana resumes it",
    );
    expect(synthRefusal(enUS, "synth-paused", ownerless)).toContain(
      "until an administrator assigns an owner",
    );
    expect(pausedNotice(enUS, colleague)).toContain("until Ana resumes it");
    expect(synthRefusal(enUS, "agent-not-active", ownerless)).toContain(
      "its tasks cannot start or change",
    );
  });

  it("tells the owner to share first and anyone else to ask the owner", () => {
    const details = { person: "Ben" };
    expect(synthRefusal(enUS, "no-access", owner, details)).toBe(
      "Ben cannot be added: Nova is not shared with them. Share Nova with them first.",
    );
    expect(synthRefusal(enUS, "no-access", colleague, details)).toContain(
      "Ask Ana to share Nova with them first.",
    );
    expect(synthRefusal(enUS, "no-access", ownerless, details)).toContain(
      "nobody can share Nova",
    );
  });

  it("says how the newer piece of a task stands, and no more than is known", () => {
    const told = (because?: unknown, t = enUS) =>
      synthRefusal(t, "newer-piece", owner, { extra: { because } });
    const stands = [
      "result",
      "done",
      "working",
      "question",
      "resume",
      "stopped",
      "unfinished",
      "made",
    ];
    for (const t of [enUS, zhCN])
      expect(new Set(stands.map((because) => told(because, t))).size).toBe(8);
    expect(told("working")).toBe(
      "The task has run again since and is being worked on. Wait for the new result.",
    );
    expect(told("resume", zhCN)).toBe(
      "任务之后又执行了，正在等待“恢复执行”。请从较新的一次继续。",
    );
    for (const because of stands) expect(told(because)).not.toMatch(/piece/);
    for (const unknown of [undefined, "later", "toString", 3])
      expect(told(unknown)).toBe(told("made"));
  });

  it("never asks an owner who is not there", () => {
    for (const reason of [
      "not-owner",
      "ownerless",
      "synth-paused",
      "agent-not-active",
      "files-full",
      "no-access",
    ])
      for (const t of [enUS, zhCN])
        expect(synthRefusal(t, reason, ownerless)).not.toMatch(
          /null|undefined/,
        );
  });

  it("leaves unknown codes to the caller", () => {
    expect(synthRefusal(enUS, "future-code", owner)).toBeNull();
    expect(synthRefusal(enUS, undefined, owner)).toBeNull();
  });
});

describe("why a synth cannot be created", () => {
  const full = { allowed: 10, in_use: 10, mine: 0, administrator: false };

  it("tells an owner of a synth to delete one, and anyone else that an owner must", () => {
    expect(
      creationRefusal(enUS, "synth-limit", { ...full, mine: 1 }, "Acme"),
    ).toEqual([
      "The company has as many synths as are allowed (10). Delete one of yours that is no longer needed, or ask the owner of another synth to delete it.",
    ]);
    expect(creationRefusal(enUS, "synth-limit", full, "Acme")).toEqual([
      "The company has as many synths as are allowed (10). One must be deleted by its owner before a new one can be created.",
    ]);
  });

  it("adds what an administrator can do", () => {
    const text = creationRefusal(
      enUS,
      "synth-limit",
      { ...full, administrator: true },
      "Acme",
    );
    expect(text).toHaveLength(2);
    expect(text![1]).toContain("Synth owners page");
    expect(text![1]).toContain("ask Acme to allow more");
  });

  it("says the company is over its number to every reader alike", () => {
    for (const mine of [0, 1])
      expect(
        creationRefusal(
          enUS,
          "synth-limit",
          { allowed: 10, in_use: 12, mine, administrator: true },
          "Acme",
        ),
      ).toEqual([
        "The company has 12 synths and 10 are allowed. No synth can be created until there are fewer than 10.",
      ]);
  });

  it("names the personal limit and the provider where only they can help", () => {
    expect(
      creationRefusal(
        enUS,
        "synth-owner-limit",
        { mine: 5, per_user: 5 },
        "Acme",
      ),
    ).toEqual([
      "You own 5 synths, and each person can own at most 5. To create one, first delete synths, or hand over shared ones, until you own fewer than 5.",
    ]);
    expect(creationRefusal(enUS, "synth-none-free", {}, "Acme")![0]).toContain(
      "ask Acme",
    );
    expect(creationRefusal(enUS, "synth-none-free", {}, null)![0]).toContain(
      "ask an administrator",
    );
  });
});

describe("counts", () => {
  it("writes one person, one synth and one file in the singular", () => {
    expect(enUS.synths.card.sharedWith(1)).toBe("Shared with 1 person");
    expect(enUS.synths.card.sharedWith(2)).toBe("Shared with 2 people");
    expect(enUS.synths.share.titleMany(1)).toBe("Share 1 synth");
    expect(enUS.synths.company.assignTitle(1)).toBe(
      "Assign an owner to 1 synth",
    );
    expect(enUS.synths.company.changeTitle(1)).toBe(
      "Change the owner of 1 synth",
    );
    expect(enUS.synths.conversations.people("Ana", 1)).toBe(
      "You, Ana and 1 other",
    );
    expect(enUS.synths.conversations.people("Ana", 2)).toBe(
      "You, Ana and 2 others",
    );
  });
});

describe("a source that is not shared", () => {
  const file = (space_id: string, path: string) =>
    ({ kind: "space_file", space_id, path }) as const;
  const hidden = { kind: "unavailable" } as const;
  const kept = file("home", "library/terms.txt");

  it("is named only where one file alone can be it", () => {
    const given = file("shared", "shared/prices.csv");
    expect(refusedFile([kept, given], "home")).toBe("prices.csv");
    for (const sources of [
      [given, file("home", "outputs/report.md")],
      [given, hidden],
      [hidden],
      [kept],
      undefined,
    ])
      expect(refusedFile(sources, "home")).toBe("");
  });

  it("says what is true of a file in Company shared as well", () => {
    expect(
      synthRefusal(enUS, "source-not-shared", owner, { file: "prices.csv" }),
    ).toBe(
      "Everyone Nova is shared with must be able to open a file given to a task. Save prices.csv to Nova's library first, then choose it from there.",
    );
    expect(synthRefusal(enUS, "source-not-shared", owner)).toContain(
      "Save the file to Nova's library first",
    );
    expect(synthRefusal(zhCN, "source-not-shared", owner)).toContain(
      "请先将该文件保存到 Nova 的资料库",
    );
  });
});
