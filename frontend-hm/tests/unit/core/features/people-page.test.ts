import { expect, it } from "@rstest/core";

import {
  selectPeoplePage,
  selectReturnedWork,
  type FeaturesResponse,
} from "@/core/features/api";

it.each([
  [undefined, false],
  [null, false],
  [false, false],
  ["true", false],
  [{ enabled: true }, false],
  [true, true],
])("opens the page of people only for true: %j", (people, open) => {
  expect(
    selectPeoplePage({
      agents_api: { enabled: true },
      people,
    } as FeaturesResponse),
  ).toBe(open);
  expect(
    selectReturnedWork({
      agents_api: { enabled: true },
      returned_work: people,
    } as FeaturesResponse),
  ).toBe(open);
});
