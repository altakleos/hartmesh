import { afterEach, test, expect } from "@rstest/core";
import { render, cleanup, fireEvent } from "@testing-library/react";

import {
  PictureContext,
  ChannelProviderIcon,
} from "@/components/workspace/channels/channel-provider-icon";
afterEach(cleanup);
test("small app marks share a decorative picture and fall back independently", () => {
  const { container } = render(
    <PictureContext.Provider value={{ buzz: "/sample-chat.png" }}>
      <ChannelProviderIcon provider="buzz" />
      <ChannelProviderIcon provider="BUZZ" />
      <ChannelProviderIcon provider="other" />
    </PictureContext.Provider>,
  );
  const images = container.querySelectorAll("img");
  expect(images).toHaveLength(2);
  expect(images[0]?.alt).toBe("");
  expect(container.querySelectorAll('svg[aria-hidden="true"]')).toHaveLength(1);
  fireEvent.error(images[0]!);
  expect(container.querySelectorAll("img")).toHaveLength(1);
  expect(container.querySelectorAll('svg[aria-hidden="true"]')).toHaveLength(2);
});
