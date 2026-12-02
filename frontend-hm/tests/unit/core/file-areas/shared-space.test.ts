import { afterEach, expect, rs, test } from "@rstest/core";

rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));

import { fetch as fetcher } from "@/core/api/fetcher";
import { readWorkspaceFolder } from "@/core/file-areas/workspace-folder";

afterEach(() => {
  rs.mocked(fetcher).mockReset();
});

test.each([
  ["shared-space", "shared-space"],
  [null, undefined],
  ["", undefined],
  [undefined, undefined],
])("the Shared folder names its Space: %s", async (space_id, expected) => {
  rs.mocked(fetcher).mockResolvedValue(
    Response.json({ files: [], truncated: false, space_id }),
  );
  const answer = await readWorkspaceFolder(
    "shared",
    "",
    new AbortController().signal,
  );
  expect(answer.spaceId).toBe(expected);
});
