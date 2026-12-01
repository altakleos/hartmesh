import { afterEach, expect, test } from "@rstest/core";
import { screen } from "@testing-library/react";

import {
  sourceAt,
  sourceURL,
  WorkSources,
} from "@/components/workspace/instances/work-sources";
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
      source("before-upgrade/outputs/old.md", true),
      `${base}/before-upgrade/files/content?path=outputs%2Fold.md`,
    ],
    [
      source("handbook.md", false, "d".repeat(32)),
      `/api/spaces/${"d".repeat(32)}/content?path=handbook.md`,
    ],
    [source("conversations/thread/a.md"), null],
  ] as const)
    expect(sourceURL(synth, given)).toBe(url);
});
test("a chosen place becomes the first folder of the path", () => {
  expect(sourceAt("home:library", "guide.md")).toEqual({
    kind: "space_file",
    space_id: "home",
    path: "library/guide.md",
  });
  expect(sourceAt("shared", "guide.md")).toMatchObject({
    space_id: "shared",
    path: "guide.md",
  });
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
