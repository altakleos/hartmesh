import {
  getToolCalls,
  hasUnclearResult,
  repeatedToolCallIds,
} from "../messages/tool-calls";

export type ArtifactViewMode = "code" | "preview";

type ArtifactPreviewMessage = {
  type?: string;
  id?: string;
  name?: string | null;
  tool_call_id?: string;
  content?: unknown;
  additional_kwargs?: Record<string, unknown>;
  tool_calls?: unknown;
};

export function isWriteFileArtifact(filepath: string) {
  return filepath.startsWith("write-file:");
}

function hasSuccessfulWriteResult(toolResult: string | undefined) {
  return toolResult?.trim() === "OK";
}

function hasFailedWriteResult(toolResult: string | undefined) {
  return (
    typeof toolResult === "string" && !hasSuccessfulWriteResult(toolResult)
  );
}

function getTextContent(content: unknown) {
  if (typeof content === "string") {
    return content.trim();
  }
  if (Array.isArray(content)) {
    return content
      .map((part) => {
        if (
          typeof part === "object" &&
          part !== null &&
          "text" in part &&
          typeof part.text === "string"
        ) {
          return part.text;
        }
        return "";
      })
      .join("")
      .trim();
  }
  return undefined;
}

function findToolResult(
  toolCallId: string,
  messages: ArtifactPreviewMessage[],
) {
  for (const message of messages) {
    if (message.type === "tool" && message.tool_call_id === toolCallId) {
      return getTextContent(message.content);
    }
  }
  return undefined;
}

function parseWriteFileArtifact(filepath: string) {
  if (!isWriteFileArtifact(filepath)) {
    return undefined;
  }
  try {
    const url = new URL(filepath);
    return {
      path: decodeURIComponent(url.pathname),
      messageId: url.searchParams.get("message_id") ?? undefined,
      toolCallId: url.searchParams.get("tool_call_id") ?? undefined,
    };
  } catch {
    return undefined;
  }
}

/**
 * Whether the reply holding this write no longer contains it: the reply was cut
 * off, so the write never ran. A message that is missing, or is still arriving,
 * says nothing about its calls.
 */
export function isDroppedWriteFileArtifact({
  filepath,
  messages,
  settled,
}: {
  filepath: string;
  messages: ArtifactPreviewMessage[];
  settled: boolean;
}) {
  const target = parseWriteFileArtifact(filepath);
  if (!target?.messageId || !target.toolCallId) {
    return false;
  }
  const index = messages.findIndex(
    (message) => message.type === "ai" && message.id === target.messageId,
  );
  const message = messages[index];
  if (
    !message ||
    getToolCalls(message).some((call) => call.id === target.toolCallId)
  ) {
    return false;
  }
  // A guard that removed the calls has finished with the message.
  const guarded =
    message.additional_kwargs?.model_length_termination ??
    message.additional_kwargs?.safety_termination;
  if (!settled && !guarded) {
    return false;
  }
  // Call ids can repeat, so only a later result belongs to this call.
  return !messages
    .slice(index + 1)
    .some(
      (later) =>
        later.type === "tool" && later.tool_call_id === target.toolCallId,
    );
}

export function buildWriteFileDraftContent({
  filepath,
  messages,
}: {
  filepath: string;
  messages: ArtifactPreviewMessage[];
}) {
  const target = parseWriteFileArtifact(filepath);
  if (!target) {
    return undefined;
  }

  let draft = "";
  let hasDraft = false;
  const repeated = repeatedToolCallIds(messages);

  for (const message of messages) {
    if (message.type !== "ai") {
      continue;
    }

    for (const toolCall of getToolCalls(message)) {
      const args = toolCall.args;
      if (
        toolCall.name !== "write_file" ||
        args.path !== target.path ||
        typeof args.content !== "string"
      ) {
        continue;
      }

      const toolCallId = toolCall.id;
      const toolResult =
        toolCallId && !hasUnclearResult(message, toolCall, repeated)
          ? findToolResult(toolCallId, messages)
          : undefined;
      const isSelected =
        toolCallId === target.toolCallId &&
        (!target.messageId || message.id === target.messageId);
      if (isSelected && hasFailedWriteResult(toolResult)) {
        return undefined;
      }

      const shouldInclude =
        hasSuccessfulWriteResult(toolResult) ||
        (isSelected && toolResult === undefined);

      if (!shouldInclude) {
        continue;
      }

      if (args.append === true && hasDraft) {
        draft += args.content;
      } else {
        draft = args.content;
      }
      hasDraft = true;

      if (isSelected) {
        return draft;
      }
    }
  }

  return hasDraft ? draft : undefined;
}

export function getArtifactViewState({
  filepath,
  isSupportPreview,
  toolResult,
}: {
  filepath: string;
  isSupportPreview: boolean;
  toolResult?: string;
}): {
  canPreview: boolean;
  initialViewMode: ArtifactViewMode;
} {
  const isWriteArtifact = isWriteFileArtifact(filepath);
  const canPreview =
    isSupportPreview && (!isWriteArtifact || !hasFailedWriteResult(toolResult));
  return {
    canPreview,
    initialViewMode: canPreview ? "preview" : "code",
  };
}

export const HTML_PREVIEW_SCROLL_MESSAGE_SOURCE =
  "deerflow-artifact-preview-scroll";

export function createHtmlPreviewScrollKey(value: string) {
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return `artifact-scroll:${(hash >>> 0).toString(36)}`;
}

function escapeJavaScriptString(value: string) {
  return JSON.stringify(value)
    .replace(/</g, "\\u003C")
    .replace(/\u2028/g, "\\u2028")
    .replace(/\u2029/g, "\\u2029");
}

// A regular hash navigation also adds an entry to the enclosing chat's
// history. Replace the fragment while keeping native :target and Tab order.
const replaceSectionHistory = `
  window.addEventListener("click", (event) => {
    if (event.defaultPrevented || event.button !== 0 || event.altKey ||
        event.ctrlKey || event.metaKey || event.shiftKey) return;
    const link = event.target.closest?.("a,area");
    if (!link || link.hasAttribute("download")) return;
    const target = link.getAttribute("target") ?? document.querySelector("base[target]")?.getAttribute("target");
    if (target && target.toLowerCase() !== "_self") return;
    const href = link.getAttribute("href") ?? link.getAttribute("xlink:href");
    if (!href?.startsWith("about:srcdoc#")) return;
    window.location.replace(href);
    event.preventDefault();
  });`;

function htmlScrollRestorationScript(
  messageKey: string,
  localFragments: boolean,
) {
  return `<script data-deerflow-artifact-scroll-restoration>
(() => {
  ${localFragments ? replaceSectionHistory : ""}
  const source = ${escapeJavaScriptString(HTML_PREVIEW_SCROLL_MESSAGE_SOURCE)};
  const key = ${escapeJavaScriptString(messageKey)};
  const post = (type, payload = {}) => {
    window.parent${localFragments ? ".parent" : ""}.postMessage({ source, key, type, ...payload }, "*");
  };
  const save = () => {
    post("save", {
      x: Math.round(window.scrollX || 0),
      y: Math.round(window.scrollY || 0),
    });
  };
  const restore = (x, y) => {
    if (Number.isFinite(x) && Number.isFinite(y)) {
      window.scrollTo(x, y);
    }
  };
  window.addEventListener("message", (event) => {
    const data = event.data;
    if (
      !data ||
      data.source !== source ||
      data.key !== key ||
      data.type !== "restore"
    ) {
      return;
    }
    restore(data.x, data.y);
  });
  window.addEventListener("scroll", save, { passive: true });
  window.addEventListener("pagehide", save);
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => post("restore-request"), { once: true });
  } else {
    post("restore-request");
  }
  window.addEventListener("load", () => post("restore-request"), { once: true });
})();
</script>`;
}

export function appendHtmlPreviewScrollRestoration(
  content: string,
  scrollKey = "default",
  localFragments = false,
) {
  if (content.includes("data-deerflow-artifact-scroll-restoration")) {
    return content;
  }
  const script = htmlScrollRestorationScript(
    createHtmlPreviewScrollKey(scrollKey),
    localFragments,
  );
  // Native section links work without a script. Leave the optional scroll
  // helper after the report's own policy, even for a fragment without a head.
  if (localFragments) return content + script;
  if (/<head(?:\s[^>]*)?>/i.test(content)) {
    return content.replace(
      /<head(?:\s[^>]*)?>/i,
      (headTag) => `${headTag}${script}`,
    );
  }
  if (/<\/body\s*>/i.test(content)) {
    return content.replace(/<\/body\s*>/i, `${script}</body>`);
  }
  return `${content}${script}`;
}
