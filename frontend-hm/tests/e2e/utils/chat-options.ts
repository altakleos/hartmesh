import type { Page, Route } from "@playwright/test";

import { handleRunStream, mockLangGraphAPI, MOCK_THREAD_ID } from "./mock-api";

export type Choice = { model_name: string | null; mode: string | null };

export const model = (name: string, display_name: string, more = {}) => ({
  id: name,
  name,
  model: name,
  display_name,
  supports_thinking: true,
  ...more,
});
export const usual = model("usual", "Usual model", {
  default: true,
  good_for: "most_work",
});

/** A server that keeps choices, with one conversation. */
export async function serve(
  page: Page,
  {
    models = [usual],
    chat = { model_name: null, mode: null } as Choice,
    saves = (): boolean => true,
    /** `silent`: the server never answers. */
    reads = (): boolean | "silent" => true,
    companies = ["Birch Example", "Cedar Example"],
    voiceInput = undefined as Record<string, unknown> | undefined,
    /** What follows the question in the conversation. */
    answered = [] as Record<string, unknown>[],
    /** Answers a message that was sent. */
    run = (route: Route): Promise<void> => handleRunStream(route),
  } = {},
) {
  const nothing: Choice = { model_name: null, mode: null };
  const server = {
    chats: { [MOCK_THREAD_ID]: chat } as Record<string, Choice>,
    newChats: nothing,
    sent: [] as Record<string, unknown>[],
  };
  mockLangGraphAPI(page, {
    models,
    features: {
      chatModelChoice: true,
      firstPage: true,
      whereTextGoes: true,
      voiceInput,
    },
    threads: [
      {
        thread_id: MOCK_THREAD_ID,
        title: "Shelves",
        messages: [
          { type: "human", id: "start", content: "Count them." },
          ...answered,
        ],
      },
    ],
    runStreamHandler: (route) => {
      const { context } = route.request().postDataJSON() as {
        context: Record<string, unknown>;
      };
      server.sent.push(context);
      // As the server does: the person's own word is kept, anything else only where nothing is.
      const told = (context.model_choice ?? {}) as Partial<Choice> & {
        chosen?: boolean;
      };
      if (told.chosen || !server.chats[MOCK_THREAD_ID])
        server.chats[MOCK_THREAD_ID] = {
          model_name: told.model_name ?? null,
          mode: told.mode ?? null,
        };
      return run(route);
    },
  });
  const answer = async (
    route: Route,
    read: () => Choice | undefined,
    write: (choice: Choice) => void,
  ) => {
    if (route.request().method() === "PUT") {
      if (!saves()) return route.fulfill({ status: 503, json: {} });
      write(route.request().postDataJSON() as Choice);
    } else {
      const answers = reads();
      if (answers === "silent") return;
      if (!answers) return route.fulfill({ status: 502, json: {} });
    }
    const kept = read();
    return route.fulfill({ json: { ...nothing, ...kept, kept: !!kept } });
  };
  await page.route("**/api/model-choices/from-browser", (route) =>
    route.fulfill({ status: 204 }),
  );
  await page.route("**/api/model-choices/new-chats", (route) =>
    answer(
      route,
      () => server.newChats,
      (choice) => (server.newChats = choice),
    ),
  );
  await page.route("**/api/threads/*/model-choice", (route) => {
    const id = new URL(route.request().url()).pathname.split("/").at(-2)!;
    return answer(
      route,
      () => server.chats[id],
      (choice) => (server.chats[id] = choice),
    );
  });
  await page.route("**/api/where-text-goes*", (route) =>
    route.fulfill({
      json: {
        companies: companies.map((name) => ({
          kind: "company",
          name,
          gets_text: true,
        })),
      },
    }),
  );
  return server;
}
