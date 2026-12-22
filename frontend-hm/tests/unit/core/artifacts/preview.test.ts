import { expect, test } from "@rstest/core";

import { prepareHtmlPreviewBase } from "@/core/artifacts/html-base";
import {
  appendHtmlPreviewScrollRestoration,
  buildWriteFileDraftContent,
  createHtmlPreviewScrollKey,
  getArtifactViewState,
  isDroppedWriteFileArtifact,
} from "@/core/artifacts/preview";

const ARTIFACT_PATH = "/artifact-fixtures/report.html";
const UNSUPPORTED_ARTIFACT_PATH = "/artifact-fixtures/data.csv";

test("allows in-progress write artifacts to render a throttled preview", () => {
  expect(
    getArtifactViewState({
      filepath: `write-file:${ARTIFACT_PATH}?message_id=ai-1&tool_call_id=call-1`,
      isSupportPreview: true,
    }),
  ).toEqual({
    canPreview: true,
    initialViewMode: "preview",
  });
});

test("allows preview for a write artifact once the tool call has a result", () => {
  expect(
    getArtifactViewState({
      filepath: `write-file:${ARTIFACT_PATH}?message_id=ai-1&tool_call_id=call-1`,
      isSupportPreview: true,
      toolResult: "OK",
    }),
  ).toEqual({
    canPreview: true,
    initialViewMode: "preview",
  });
});

test("keeps failed write artifacts in code view", () => {
  expect(
    getArtifactViewState({
      filepath: `write-file:${ARTIFACT_PATH}?message_id=ai-1&tool_call_id=call-1`,
      isSupportPreview: true,
      toolResult: "Error: Failed to write file",
    }),
  ).toEqual({
    canPreview: false,
    initialViewMode: "code",
  });
});

test("keeps completed artifacts on their existing preview defaults", () => {
  expect(
    getArtifactViewState({
      filepath: ARTIFACT_PATH,
      isSupportPreview: true,
    }),
  ).toEqual({
    canPreview: true,
    initialViewMode: "preview",
  });
});

test("keeps unsupported artifacts in code view", () => {
  expect(
    getArtifactViewState({
      filepath: UNSUPPORTED_ARTIFACT_PATH,
      isSupportPreview: false,
    }),
  ).toEqual({
    canPreview: false,
    initialViewMode: "code",
  });
});

test("builds a draft write-file artifact from successful writes plus the selected in-progress append", () => {
  const filepath = `write-file:${ARTIFACT_PATH}?message_id=ai-2&tool_call_id=call-2`;

  expect(
    buildWriteFileDraftContent({
      filepath,
      messages: [
        {
          type: "ai",
          id: "ai-1",
          tool_calls: [
            {
              id: "call-1",
              name: "write_file",
              args: {
                path: ARTIFACT_PATH,
                content: "<!doctype html><html><body>",
              },
            },
          ],
        },
        {
          type: "tool",
          id: "tool-1",
          name: "write_file",
          tool_call_id: "call-1",
          content: "OK",
        },
        {
          type: "ai",
          id: "ai-2",
          tool_calls: [
            {
              id: "call-2",
              name: "write_file",
              args: {
                append: true,
                path: ARTIFACT_PATH,
                content: "<p>追加内容</p>",
              },
            },
          ],
        },
      ],
    }),
  ).toBe("<!doctype html><html><body><p>追加内容</p>");
});

test("does not include failed writes in a draft artifact", () => {
  const filepath = `write-file:${ARTIFACT_PATH}?message_id=ai-3&tool_call_id=call-3`;

  expect(
    buildWriteFileDraftContent({
      filepath,
      messages: [
        {
          type: "ai",
          id: "ai-1",
          tool_calls: [
            {
              id: "call-1",
              name: "write_file",
              args: {
                path: ARTIFACT_PATH,
                content: "<html>",
              },
            },
          ],
        },
        {
          type: "tool",
          id: "tool-1",
          name: "write_file",
          tool_call_id: "call-1",
          content: "OK",
        },
        {
          type: "ai",
          id: "ai-2",
          tool_calls: [
            {
              id: "call-2",
              name: "write_file",
              args: {
                append: true,
                path: ARTIFACT_PATH,
                content: "<p>失败内容</p>",
              },
            },
          ],
        },
        {
          type: "tool",
          id: "tool-2",
          name: "write_file",
          tool_call_id: "call-2",
          content: "Error: write failed",
        },
        {
          type: "ai",
          id: "ai-3",
          tool_calls: [
            {
              id: "call-3",
              name: "write_file",
              args: {
                append: true,
                path: ARTIFACT_PATH,
                content: "</html>",
              },
            },
          ],
        },
      ],
    }),
  ).toBe("<html></html>");
});

test("returns undefined when the selected append failed so the caller can fall back", () => {
  const filepath = `write-file:${ARTIFACT_PATH}?message_id=ai-2&tool_call_id=call-2`;

  expect(
    buildWriteFileDraftContent({
      filepath,
      messages: [
        {
          type: "ai",
          id: "ai-1",
          tool_calls: [
            {
              id: "call-1",
              name: "write_file",
              args: {
                path: ARTIFACT_PATH,
                content: "<html>",
              },
            },
          ],
        },
        {
          type: "tool",
          id: "tool-1",
          name: "write_file",
          tool_call_id: "call-1",
          content: "OK",
        },
        {
          type: "ai",
          id: "ai-2",
          tool_calls: [
            {
              id: "call-2",
              name: "write_file",
              args: {
                append: true,
                path: ARTIFACT_PATH,
                content: "<p>失败的追加内容</p>",
              },
            },
          ],
        },
        {
          type: "tool",
          id: "tool-2",
          name: "write_file",
          tool_call_id: "call-2",
          content: "Error: write failed",
        },
      ],
    }),
  ).toBeUndefined();
});

test("injects scroll restoration at the start of the HTML head", () => {
  const html =
    '<!doctype html><html><head><meta http-equiv="Content-Security-Policy" content="script-src \'none\'"></head><body><main>content</main></body></html>';

  expect(appendHtmlPreviewScrollRestoration(html, ARTIFACT_PATH)).toContain(
    "<script data-deerflow-artifact-scroll-restoration>",
  );
  expect(appendHtmlPreviewScrollRestoration(html, ARTIFACT_PATH)).toContain(
    "<head><script data-deerflow-artifact-scroll-restoration>",
  );
});

test("preserves existing head elements when injecting scroll restoration", () => {
  const html =
    '<!doctype html><html><head><meta http-equiv="Content-Security-Policy" content="script-src \'none\'"></head><body><main>content</main></body></html>';
  const result = appendHtmlPreviewScrollRestoration(
    prepareHtmlPreviewBase(
      html,
      "/demo/threads/thread-1/user-data/outputs/report.html?download=true",
      "http://localhost/workspace/chats/thread-1",
    ).content,
    ARTIFACT_PATH,
  );

  expect(result).toContain(
    '<base href="http://localhost/demo/threads/thread-1/user-data/outputs/">',
  );
  expect(
    result.indexOf("data-deerflow-artifact-scroll-restoration"),
  ).toBeLessThan(
    result.indexOf(
      '<base href="http://localhost/demo/threads/thread-1/user-data/outputs/">',
    ),
  );
});

test("does not mistake <header> for <head> when injecting the base href", () => {
  // Agent-generated fragments often have no <head> but open with <header>;
  // the base must then be prepended so assets before the tag resolve too.
  const html =
    '<img src="logo.png"><header class="top">Report</header><main>content</main>';

  const result = prepareHtmlPreviewBase(
    html,
    "/demo/threads/thread-1/user-data/outputs/report.html",
    "http://localhost/workspace/chats/thread-1",
  ).content;

  expect(result).toBe(
    '<base href="http://localhost/demo/threads/thread-1/user-data/outputs/">' +
      html,
  );
});

test("injects the base href inside an attributed <head> tag", () => {
  const html =
    '<!doctype html><html><head lang="en"><meta charset="utf-8"></head><body>x</body></html>';

  const result = prepareHtmlPreviewBase(
    html,
    "/demo/threads/thread-1/user-data/outputs/report.html",
    "http://localhost/workspace/chats/thread-1",
  ).content;

  expect(result).toContain(
    '<head lang="en"><base href="http://localhost/demo/threads/thread-1/user-data/outputs/">',
  );
});

test("does not duplicate HTML scroll restoration script", () => {
  const html = appendHtmlPreviewScrollRestoration(
    "<html><body>x</body></html>",
  );

  expect(
    appendHtmlPreviewScrollRestoration(html).match(
      /data-deerflow-artifact-scroll-restoration/g,
    ),
  ).toHaveLength(1);
});

test("scopes HTML scroll restoration without exposing the artifact path", () => {
  const artifactPath =
    '/artifact-fixtures/a</script><script>alert("x")</script>.html';
  const html = appendHtmlPreviewScrollRestoration(
    "<html><body>x</body></html>",
    artifactPath,
  );

  expect(html).toContain(createHtmlPreviewScrollKey(artifactPath));
  expect(html).toContain("window.parent.postMessage");
  expect(html).not.toContain("window.name");
  expect(html).not.toContain("/artifact-fixtures/a");
  expect(html).not.toContain("<script>alert");
});

const WRITE = {
  id: "ai-1",
  type: "ai",
  content: "Writing it now.",
  tool_calls: [
    { id: "call-1", name: "write_file", args: { path: ARTIFACT_PATH } },
  ],
};
const DROPPED = { ...WRITE, tool_calls: [] };

function dropped(messages: object[], settled = true) {
  return isDroppedWriteFileArtifact({
    filepath: `write-file:${ARTIFACT_PATH}?message_id=ai-1&tool_call_id=call-1`,
    messages,
    settled,
  });
}

test("recognises a write whose call was removed from its message", () => {
  expect(dropped([DROPPED])).toBe(true);
  expect(dropped([WRITE])).toBe(false);
  // A call id can be reused, so an earlier result is not this call's result.
  const result = { type: "tool", tool_call_id: "call-1", content: "OK" };
  expect(dropped([result, DROPPED])).toBe(true);
  expect(dropped([DROPPED, result])).toBe(false);
});

test("does not take a missing or still arriving message for a removed write", () => {
  expect(dropped([])).toBe(false);
  expect(dropped([{ ...DROPPED, id: "ai-2" }])).toBe(false);
  // A replayed reply has its words before its calls.
  expect(dropped([DROPPED], false)).toBe(false);
});

test.each(["model_length_termination", "safety_termination"])(
  "settles a guarded reply early (%s)",
  (marker) => {
    const guarded = {
      ...DROPPED,
      additional_kwargs: { [marker]: { detector: "any" } },
    };
    expect(dropped([guarded], false)).toBe(true);
  },
);

test("only a write preview that names its call can be a removed write", () => {
  for (const filepath of [
    ARTIFACT_PATH,
    `write-file:${ARTIFACT_PATH}?message_id=ai-1`,
    `write-file:${ARTIFACT_PATH}?tool_call_id=call-1`,
  ]) {
    expect(
      isDroppedWriteFileArtifact({
        filepath,
        messages: [DROPPED],
        settled: true,
      }),
    ).toBe(false);
  }
});
