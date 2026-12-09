import { describe, expect, it } from "@rstest/core";

import { indexReportDrafts } from "@/core/artifact-views/report-drafts";

const report = (filepath: string, series: string, number: number) => ({
  filepath,
  view: { revision: { series, number } },
});

describe("report drafts", () => {
  it("ranks numbers within one series, with the later copy breaking a tie", () => {
    const first = report("/draft-1.view.json", "summary", 1);
    const second = report("/draft-2.view.json", "summary", 2);
    const same = report("/draft-2-again.view.json", "summary", 2);
    const lateOlder = report("/draft-1-again.view.json", "summary", 1);
    const standalone = report("/other.view.json", "other", 3);
    const withheld = {
      ...report("/withheld.view.json", "summary", 7),
      view: {
        revision: { series: "summary", number: 7 },
        outcome: "withheld" as const,
      },
    };
    const unknown = { filepath: "/unnumbered.view.json", view: {} };
    const drafts = indexReportDrafts([
      first,
      second,
      standalone,
      same,
      lateOlder,
      withheld,
      unknown,
    ]);
    for (const { filepath } of [first, second, same, lateOlder])
      expect(drafts.get(filepath)).toMatchObject({
        current: same,
        earlier: [first, second, lateOlder],
      });
    expect(drafts.get(first.filepath)?.laterCopy).toBe(lateOlder);
    expect(drafts.get(second.filepath)?.laterCopy).toBe(same);
    expect(drafts.get(lateOlder.filepath)?.laterCopy).toBeUndefined();
    expect(drafts.get(same.filepath)?.laterCopy).toBeUndefined();
    expect(drafts.get(standalone.filepath)?.current).toEqual(standalone);
    expect(drafts.has(withheld.filepath)).toBe(false);
    expect(drafts.has(unknown.filepath)).toBe(false);
  });
});
