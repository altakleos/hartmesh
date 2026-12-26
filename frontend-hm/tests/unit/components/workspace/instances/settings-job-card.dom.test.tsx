import {
  afterAll,
  afterEach,
  beforeEach,
  expect,
  rs,
  test,
} from "@rstest/core";
import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "owner-1",
      system_role: "user",
      permissions: ["agents:read", "agents:write"],
    },
  }),
}));
const features = rs.hoisted(() => ({
  useAgentInstances: () => ({ connections: true, start: true }),
  useBranding: () => ({
    providerName: "Example Hosting",
    providerLabel: "Example Hosting",
    supportURL: null,
  }),
}));
rs.mock("@/core/features", () => features);
rs.mock("@/core/features/hooks", () => features);
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: () => "Kim",
}));

import { useCardUploads } from "@/components/workspace/instances/job-files";
import { PersonalConnections } from "@/components/workspace/instances/personal-connections";
import { SettingsJobCard } from "@/components/workspace/instances/settings-job-card";
import type { SynthDetail, SynthNeed } from "@/core/agent-instances/synths";

import { synthDetail } from "../../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const FORM: SynthNeed = {
  file: { en: "The order form", zh: "订单表" },
  for: "library",
};
const LIST: SynthNeed = {
  file: { en: "A seed list", zh: "种子清单" },
  for: "message",
};
const MAIL: SynthNeed = { service: "sample-mail" };
const EVENING: SynthNeed = { time: "every evening" };

let state: string;
let kept: string[];
const refresh = rs.fn();
const answer = (body: unknown) =>
  new Response(JSON.stringify(body), { status: 200 });
const sent = rs.spyOn(globalThis, "fetch");
afterAll(() => sent.mockRestore());
beforeEach(() => {
  state = "in-use";
  kept = ["form.pdf"];
  refresh.mockReset();
  sent.mockReset().mockImplementation(async (path, init) => {
    if (init?.method) {
      state = init.method === "PUT" ? "in-use" : "not-in-use";
      return new Response(null, { status: 204 });
    }
    if ((path as string).includes("my-connections"))
      return answer({
        connections: [
          {
            service_id: "sample-mail",
            name: "Sample Mail",
            picture: null,
            glyph: "mail",
            account_label: "kim@example.test",
            state: "connected",
            granted: state === "in-use",
            limited: false,
          },
        ],
      });
    if ((path as string).includes("needed-services"))
      return answer({
        services: [
          {
            service_id: "sample-mail",
            name: "Sample Mail",
            vendor: "Sample Works",
            picture: null,
            glyph: "mail",
            state,
            reason: null,
            account_label: "kim@example.test",
            choice: null,
            choices: null,
            limited: false,
            limit_note: null,
            provider_app: false,
          },
        ],
      });
    return answer({
      files: kept.map((name) => ({ name, path: name, size: 1 })),
      folders: [],
      truncated: false,
    });
  });
});
afterEach(cleanSynth);

const job = (
  needs: SynthNeed[],
  changes: Partial<NonNullable<SynthDetail["job"]>> = {},
) => ({
  needs,
  first: null,
  conversation: null,
  given: {},
  hidden: false,
  ...changes,
});
/** The card with the uploads its page holds for it. */
function Held({ synth }: { synth: SynthDetail }) {
  const uploads = useCardUploads(synth, refresh);
  return <SettingsJobCard synth={synth} uploads={uploads} refresh={refresh} />;
}
async function show(changes: Partial<SynthDetail>) {
  await act(async () => {
    renderSynth(<Held synth={synthDetail(changes)} />);
  });
}

test("it has what the synth keeps and its services, not what goes with a message or a time", async () => {
  await show({ job: job([LIST, FORM, MAIL, EVENING]) });
  const card = await screen.findByRole("region", {
    name: "Give it what this job needs",
  });
  await within(card).findByText("Sample Mail");
  expect(within(card).getAllByRole("listitem")).toHaveLength(2);
  expect(
    within(card).getByRole<HTMLButtonElement>("button", {
      name: "Add a file: The order form",
    }).disabled,
  ).toBe(false);
  expect(within(card).queryByText(/seed list|by itself/)).toBeNull();
  expect(within(card).queryByRole("button", { name: "Hide this" })).toBeNull();
});

test("it stays when nothing is missing, also after it was put away in the conversation", async () => {
  await show({
    job: job([LIST, FORM, MAIL, EVENING], {
      given: { 1: "form.pdf" },
      hidden: true,
    }),
  });
  const card = await screen.findByRole("region", {
    name: "It has what this job needs",
  });
  within(card).getByText("It has form.pdf, in every conversation.");
});

test("a file that is gone from the library is asked for again", async () => {
  kept = [];
  await show({ job: job([FORM], { given: { 0: "form.pdf" } }) });
  await screen.findByRole("region", { name: "Give it what this job needs" });
  screen.getByText("It keeps the file for every conversation.");
});

test("nothing is there without something to give here", async () => {
  await show({ job: job([LIST, EVENING]) });
  expect(screen.queryByRole("region")).toBeNull();
  cleanSynth();
  await show({ job: null });
  expect(screen.queryByRole("region")).toBeNull();
  cleanSynth();
  await show({ job: job([FORM]), owner_id: "casey", access: "shared" });
  expect(screen.queryByRole("region")).toBeNull();
});

test("what is switched on the card shows in the list below it, and the other way round", async () => {
  await act(async () => {
    const synth = synthDetail({ job: job([MAIL]) });
    renderSynth(
      <>
        <Held synth={synth} />
        <div data-testid="below">
          <PersonalConnections instance={synth} />
        </div>
      </>,
    );
  });
  const card = within(await screen.findByRole("region"));
  const below = within(screen.getByTestId("below"));
  const both = (checked: boolean) =>
    waitFor(() => {
      for (const part of [card, below])
        expect(part.getByRole("switch").getAttribute("aria-checked")).toBe(
          String(checked),
        );
    });
  await both(true);
  fireEvent.click(card.getByRole("switch"));
  await both(false);
  // Something is missing now, and the card says so.
  screen.getByRole("region", { name: "Give it what this job needs" });
  fireEvent.click(below.getByRole("switch"));
  await both(true);
  screen.getByRole("region", { name: "It has what this job needs" });
});
