import { describe, expect, it } from "@rstest/core";

import {
  readSynthAddress,
  synthsAddress,
  synthURL,
} from "@/core/agent-instances/addresses";

const read = (query: string) => readSynthAddress(new URLSearchParams(query));

describe("old addresses lead to the new ones", () => {
  it("sends the two former lists to Synths and keeps the notice of a deletion", () => {
    expect(synthsAddress({})).toBe("/workspace/synths");
    expect(synthsAddress({ deleted: "Nova & co", clearing: "1", x: "2" })).toBe(
      "/workspace/synths?deleted=Nova+%26+co&clearing=1",
    );
  });

  it("reads the former Access and Memory tabs as sections of Settings", () => {
    expect(read("tab=access")).toMatchObject({
      tab: "settings",
      section: "people",
    });
    expect(read("tab=memory")).toMatchObject({
      tab: "settings",
      section: "memory",
    });
  });

  it("reads the former marker of a synth just created", () => {
    expect(read("added=1").added).toBe(true);
    expect(read("employeeAdded=1").added).toBe(true);
    expect(read("").added).toBe(false);
  });
});

describe("a synth's page address", () => {
  it("opens on Conversations, and on Assignments for one assignment", () => {
    expect(read("").tab).toBe("conversations");
    expect(read("tab=nothing").tab).toBe("conversations");
    expect(read(`work=${"b".repeat(32)}`).tab).toBe("work");
  });

  it("reads the place and folder of the files, the library by default", () => {
    expect(read("tab=files")).toMatchObject({ tab: "files", place: "library" });
    expect(read("tab=files&place=before-upgrade&folder=a/b")).toMatchObject({
      place: "before-upgrade",
      folder: "a/b",
    });
    expect(read("tab=files&place=elsewhere").place).toBe("library");
  });

  it("keeps a section only on the Settings tab and only a known one", () => {
    expect(read("tab=settings&section=telegram").section).toBe("telegram");
    expect(read("tab=settings&section=supervisor").section).toBeNull();
    expect(read("tab=files&section=people").section).toBeNull();
  });

  it("is written in one way", () => {
    expect(synthURL("id")).toBe("/workspace/instances?instance=id");
    expect(synthURL("id", { tab: "settings", section: "people" })).toBe(
      "/workspace/instances?instance=id&tab=settings&section=people",
    );
  });
});
