import { expect, test } from "@rstest/core";
import { renderHook, waitFor } from "@testing-library/react";

import { useSynthParts } from "@/components/workspace/chats/synth-parts";

test("has a synth's parts only for a synth's conversation", async () => {
  const hook = renderHook(({ synth }) => useSynthParts(synth), {
    initialProps: { synth: false },
  });
  expect(hook.result.current).toBeNull();

  hook.rerender({ synth: true });
  expect(hook.result.current).toBeNull();
  await waitFor(() => expect(hook.result.current?.AgentWelcome).toBeTruthy(), {
    timeout: 10_000,
  });

  // Already there when the next conversation opens.
  hook.rerender({ synth: false });
  expect(hook.result.current).toBeNull();
  hook.rerender({ synth: true });
  expect(hook.result.current?.AgentWelcome).toBeTruthy();
});
