import { afterEach, expect, test } from "@rstest/core";
import { screen } from "@testing-library/react";

import {
  sourceURL,
  WorkSources,
} from "@/components/workspace/instances/work-sources";
import { sharedSpaceOf } from "@/core/agent-instances/work-source";
import { enUS } from "@/core/i18n/locales/en-US";

import { synthView, SYNTH_ID } from "../../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const synth = synthView();
const source = (
  path: string,
  before_upgrade = false,
  space_id = synth.home_id!,
) => ({ kind: "space_file" as const, space_id, path, before_upgrade });
const owner = { name: "Nova", isOwner: true, owner: "You" };
const show = (reader = owner as Parameters<typeof WorkSources>[0]["reader"]) =>
  renderSynth(
    <WorkSources
      instance={synth}
      reader={reader}
      sources={[
        source("library/guide.md"),
        source("outputs/old.md", true),
        { kind: "unavailable" },
      ]}
    />,
  );
afterEach(cleanSynth);

test("a source opens through the route of its place", () => {
  const base = `/api/agent-instances/${SYNTH_ID}`;
  for (const [given, url] of [
    [
      source("library/a/guide.md"),
      `/api/file-browser/v1/agents/${SYNTH_ID}/content?path=a%2Fguide.md`,
    ],
    [
      source("assignments/work/a/b.md"),
      `${base}/work/work/files/content?path=a%2Fb.md`,
    ],
    [
      source("outputs/old.md", true),
      `${base}/before-upgrade/files/content?path=outputs%2Fold.md`,
    ],
    [
      source("shared/handbook.md", false, "d".repeat(32)),
      `/api/spaces/${"d".repeat(32)}/content?path=shared%2Fhandbook.md`,
    ],
    [source("conversations/thread/a.md"), null],
  ] as const)
    expect(sourceURL(synth, given)).toBe(url);
});
test("only the mark of a source, never its path, says that it is from before the upgrade", () => {
  expect(sourceURL(synth, source("library/old.md", true))).toBe(
    `/api/agent-instances/${SYNTH_ID}/before-upgrade/files/content?path=library%2Fold.md`,
  );
  expect(sourceURL(synth, source("before-upgrade/new.md"))).toBeNull();
});
test("the Space of Shared is known only where a person sees one company Space", () => {
  const space = (id: string, kind: "company" | "personal" = "company") => ({
    id,
    custody: { kind, principal: null },
    status: "active" as const,
  });
  const mine = space("mine", "personal");
  expect(sharedSpaceOf([mine, space("shared")], "home")).toBe("shared");
  expect(sharedSpaceOf([space("home"), space("shared")], "home")).toBe(
    "shared",
  );
  expect(sharedSpaceOf([space("shared"), space("other")], "home")).toBeNull();
  expect(sharedSpaceOf([mine], "home")).toBeNull();
});
test("the owner opens a source from before the upgrade, and an unavailable one is shown as such", () => {
  show();
  expect(screen.getAllByRole("link").map((link) => link.textContent)).toEqual([
    "library/guide.md",
    "outputs/old.md",
  ]);
  expect(screen.getByText(enUS.agentWork.unavailableSource)).toBeDefined();
});
test("everyone else sees its name and who has to save it to the library", () => {
  for (const [name, text] of [
    ["Kim", enUS.synths.work.sourceBeforeUpgrade("Kim")],
    [null, enUS.synths.work.sourceBeforeUpgradeOwnerless("Nova")],
  ] as const) {
    const view = show({ name: "Nova", isOwner: false, owner: name });
    expect(screen.getAllByRole("link").map((link) => link.textContent)).toEqual(
      ["library/guide.md"],
    );
    expect(screen.getByText(/outputs\/old\.md/)).toBeDefined();
    expect(screen.getByText(text)).toBeDefined();
    view.unmount();
  }
});
