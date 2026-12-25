import { throwGatewayApiError } from "@/core/api/errors";
import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";

/**
 * One record. Null values follow the current default model and the normal
 * thinking time.
 */
export interface Choice {
  model_name: string | null;
  mode: "flash" | "thinking" | "ultra" | null;
}

/** `kept` is false while the server holds nothing: the person was never asked. */
export interface KeptChoice extends Choice {
  kept: boolean;
  /** The person has not written in this chat yet: what new chats start with holds. */
  begins?: boolean;
}

const MODES = ["flash", "thinking", "ultra"] as const;
/** A save that hangs counts as failed; saving the same again is harmless. */
const SAVE_TIMEOUT_MS = 15_000;
const JSON_BODY = { "Content-Type": "application/json" };

/** `chat` null: what new chats start with. */
function path(chat: string | null): string {
  const base = getBackendBaseURL();
  return chat === null
    ? `${base}/api/model-choices/new-chats`
    : `${base}/api/threads/${encodeURIComponent(chat)}/model-choice`;
}

async function read(response: Response): Promise<KeptChoice> {
  if (!response.ok)
    await throwGatewayApiError(
      response,
      `The choice of a model answered ${response.status}`,
    );
  const data = (await response.json()) as Partial<Record<string, unknown>>;
  return {
    model_name: typeof data.model_name === "string" ? data.model_name : null,
    mode: MODES.find((mode) => mode === data.mode) ?? null,
    kept: data.kept === true,
    begins: data.begins === true,
  };
}

export async function loadChoice(chat: string | null, signal?: AbortSignal) {
  return read(await fetch(path(chat), { signal }));
}

export async function saveChoice(chat: string | null, choice: Choice) {
  return read(
    await fetch(path(chat), {
      method: "PUT",
      headers: JSON_BODY,
      body: JSON.stringify({
        model_name: choice.model_name,
        mode: choice.mode,
      }),
      // The first message may be followed by closing the page.
      keepalive: true,
      signal: AbortSignal.timeout(SAVE_TIMEOUT_MS),
    }),
  );
}

/** Hand over what this browser kept by itself; it only fills what the server lacks. */
export async function handOverChoices(
  chats: Record<string, string>,
  general: Choice,
  newChats: Choice,
) {
  const response = await fetch(
    `${getBackendBaseURL()}/api/model-choices/from-browser`,
    {
      method: "POST",
      headers: JSON_BODY,
      body: JSON.stringify({ chats, general, new_chats: newChats }),
    },
  );
  if (!response.ok)
    await throwGatewayApiError(
      response,
      `Handing over the choices of a model answered ${response.status}`,
    );
}
