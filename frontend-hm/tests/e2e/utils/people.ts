import { expect, type Page, type Route } from "@playwright/test";

import type { Account, Accounts } from "../../../src/core/people/accounts";
import {
  account,
  administrator,
  deleted,
  linked,
  turnedOff,
} from "../../fixtures/accounts";

import { settled } from "./low-rows";
import { mockLangGraphAPI } from "./mock-api";

/** Not the entries of the menu, which are a list on a wide screen, too. */
export const names = (page: Page) => page.getByRole("listitem").locator("bdi");

export const PEOPLE = "/workspace/chats/new?settings=people";

/**
 * WebKit draws a page that was just loaded or resized only a few times a
 * second, too seldom to measure it. This waits for ten frames in half a second.
 */
export const drawn = (page: Page) =>
  page.evaluate(async () => {
    for (let took = Infinity; took > 500; ) {
      const start = performance.now();
      for (let frame = 0; frame < 10; frame++)
        await new Promise(requestAnimationFrame);
      took = performance.now() - start;
    }
  });

/** Loads the list from its address, until its window stands still. */
export async function openPeople(page: Page) {
  await page.goto(PEOPLE);
  await expect(names(page).first()).toBeVisible({
    timeout: 15_000,
  });
  await settled(page.getByRole("dialog"));
  await drawn(page);
}

/** Nobody's name: it takes a line of its own and has no place to break. */
export const LONG_SURNAME = "Quillenbrackstunderhofenmarvelstadt";
export const LONG_NAME = `Maximiliane-Charlotte ${LONG_SURNAME}-Ng`;

/** Nothing answers to it, so a picture of it shows no link that works. */
export const KEY = "example-key-that-opens-nothing";

/** One installation whose administrator looks after its people. */
export async function people(
  page: Page,
  view: Accounts,
  { zh = false, listed = true }: { zh?: boolean; listed?: boolean } = {},
) {
  const state = {
    view,
    /** Whether the server offers this reader the list. */
    listed,
    done: new Set<string>(),
    acts: [] as { id: string; act: string; act_id: string }[],
    /** How the list is read. */
    onRead: async (_route: Route): Promise<boolean> => false,
    /** What becomes of an act that was already carried out. */
    onAct: async (_route: Route): Promise<boolean> => false,
  };
  mockLangGraphAPI(page, { threads: [] });
  await page.addInitScript(
    (value) => {
      document.cookie = `locale=${value}; path=/`;
    },
    zh ? "zh-CN" : "en-US",
  );
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        agents_api: { enabled: true },
        agent_instances: {
          enabled: true,
          execution: "ready",
          reason: null,
          synths: { allowed: 8, in_use: 0, per_user: 3, mine: 0 },
          administrator: true,
        },
        branding: {
          provider: {
            display_name: "Acme IT",
            support_url: "https://support.example.com/help",
          },
        },
        storage_spaces: {
          enabled: true,
          state: "ready",
          reason: null,
          own: "ready",
          user_spaces: true,
        },
        accounts: {
          seats: {
            allowed: state.view.seats?.allowed ?? 0,
            in_use: state.view.people.length,
          },
        },
        ...(state.listed && { people: true }),
      },
    }),
  );
  await page.route(/\/api\/v1\/people(?:\/|\?|$)/, async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (request.method() === "GET") {
      if (await state.onRead(route)) return;
      const actId = url.searchParams.get("act_id");
      await route.fulfill({
        json: {
          ...state.view,
          act: actId && {
            act_id: actId,
            act: null,
            done: state.done.has(actId),
            at: null,
          },
        },
      });
      return;
    }
    const [id, act] = url.pathname.split("/").slice(-2) as [string, string];
    const { act_id, name = null } = request.postDataJSON() as {
      act_id: string;
      name?: string | null;
    };
    state.acts.push({ id, act, act_id });
    state.done.add(act_id);
    let person: Account | null = null;
    const before = state.view;
    if (act === "new-link") {
      state.view = {
        ...before,
        people: before.people.map((one) =>
          one.id === id
            ? linked(
                {},
                {
                  id,
                  name: one.name,
                  email: one.email,
                  not_signed_in_yet: one.not_signed_in_yet,
                  administrator: one.administrator,
                  own_password: one.own_password,
                },
              )
            : one,
        ),
      };
      if (await state.onAct(route)) return;
      await route.fulfill({
        json: {
          key: KEY,
          last_day: "2027-01-05",
          instead_of_another: before.people.some(
            (one) => one.id === id && one.link?.state === "open",
          ),
        },
      });
      return;
    }
    if (act === "make-administrator" || act === "no-longer-administrator") {
      const make = act === "make-administrator";
      const row = before.people.find((one) => one.id === id)!;
      person = {
        ...row,
        administrator: make
          ? administrator("here", { at: new Date().toISOString() })
          : null,
        may: [
          ...row.may.filter((one) => !one.endsWith("_administrator")),
          make ? "no_longer_administrator" : "make_administrator",
        ],
      };
      state.view = {
        ...before,
        people: before.people.map((one) => (one === row ? person! : one)),
      };
    } else if (act === "name") {
      person = { ...before.people.find((one) => one.id === id)!, name };
      state.view = {
        ...before,
        people: before.people.map((one) => (one.id === id ? person! : one)),
      };
    } else if (act === "delete") {
      const row = before.people.find((one) => one.id === id)!;
      state.view = {
        ...before,
        people: before.people.filter((one) => one !== row),
        deleted: before.begin.company
          ? [
              ...before.deleted,
              deleted({ ...row, may: ["let_in"], why_not: {} }),
            ]
          : [],
      };
    } else if (act === "let-in") {
      const { name, email } = before.deleted.find((one) => one.id === id)!;
      person = account({
        id: `${id}-new`,
        name,
        email,
        sign_in: "company",
        group: "waiting",
        not_signed_in_yet: true,
        may: ["turn_off", "delete"],
        delete_loses: "nothing",
      });
      state.view = {
        ...before,
        people: [...before.people, person],
        deleted: before.deleted.filter((one) => one.id !== id),
      };
    } else
      state.view = {
        ...state.view,
        people: state.view.people.map((row) => {
          if (row.id !== id) return row;
          const change = {
            by: { kind: "you", name: null },
            at: new Date().toISOString(),
          } as const;
          person =
            act === "turn-off"
              ? turnedOff({
                  ...row,
                  state: "off",
                  group: "off",
                  may: ["turn_on", "delete"],
                  last_change: { act: "turned_off", ...change },
                })
              : {
                  ...row,
                  state: "on",
                  group: "on",
                  work: null,
                  may: ["turn_off"],
                  last_change: { act: "turned_on", ...change },
                };
          return person;
        }),
      };
    if (state.view.seats)
      state.view.seats = {
        ...state.view.seats,
        in_use: state.view.people.length,
      };
    if (await state.onAct(route)) return;
    await route.fulfill({
      json: { act: { act_id, act, done: true, at: null }, person },
    });
  });
  await page.route(/\/api\/v1\/auth\/users$/, async (route) => {
    const { email, name } = route.request().postDataJSON() as {
      email: string;
      name: string | null;
    };
    state.acts.push({ id: email, act: "add", act_id: "" });
    if (await state.onAct(route)) return;
    const person = linked(
      { kind: "first" },
      {
        id: "newcomer",
        name,
        email,
        not_signed_in_yet: true,
        may: ["turn_off", "delete", "new_link", "change_name"],
        delete_loses: "nothing",
      },
    );
    state.view = { ...state.view, people: [...state.view.people, person] };
    await route.fulfill({
      status: 201,
      json: {
        id: person.id,
        address: email,
        key: KEY,
        last_day: "2027-01-05",
      },
    });
  });
  return state;
}
