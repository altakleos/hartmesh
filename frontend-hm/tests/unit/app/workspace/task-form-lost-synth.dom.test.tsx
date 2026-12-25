import { afterEach, beforeEach, expect, rs, test } from "@rstest/core";
import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";

const nav = rs.hoisted(() => ({ fetch: rs.fn() }));
rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: rs.fn(), replace: rs.fn() }),
  useSearchParams: () => new URLSearchParams(location.search),
  usePathname: () => location.pathname,
}));
rs.mock("@/core/api/fetcher", () => ({ fetch: nav.fetch }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "toni",
      permissions: ["agents:read", "agents:write", "runs:create"],
    },
  }),
}));
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: () => "Casey Hall",
  usePersonNames: () => new Map(),
  PersonName: () => null,
}));
rs.mock("@/components/workspace/workspace-container", () => ({
  WorkspaceContainer: ({ children }: { children: ReactNode }) => children,
  WorkspaceBody: ({ children }: { children: ReactNode }) => children,
  WorkspaceHeader: () => null,
}));

import AttentionPage from "@/app/workspace/attention/page";
import InstancesPage from "@/app/workspace/instances/page";
import type { SynthView } from "@/core/agent-instances/synths";

import { workRecord } from "../../../fixtures/agent-work";
import { synthDetail } from "../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";
import { NOVA, serve, server } from "../../helpers/task-server";

const WORK = "8".repeat(32);
const nova = synthDetail({ id: NOVA, name: "Nova", owner_id: "toni" });
const theirs: SynthView = { ...nova, access: "shared", owner_id: "casey" };
const SYNTH = `/workspace/instances?instance=${NOVA}&tab=work`;
const ATTENTION = `/workspace/attention?synth=${NOVA}&work=${WORK}`;

beforeEach(() => {
  serve(nav.fetch);
  server.synths = [nova];
  server.work = { ...workRecord(), id: WORK, instance_id: NOVA, attempt: null };
});
afterEach(cleanSynth);

const words = () => screen.getByLabelText<HTMLTextAreaElement>(/^What should/);
async function typeAt(address: string) {
  window.history.replaceState(null, "", address);
  const page = address.startsWith("/workspace/attention") ? (
    <AttentionPage />
  ) : (
    <InstancesPage />
  );
  await act(async () => void renderSynth(page));
  await screen.findByTestId("task-form");
  fireEvent.change(words(), { target: { value: "Count the boxes." } });
}
/** As when the person comes back to the window. */
async function look() {
  const before = nav.fetch.mock.calls.length;
  await act(
    async () => void window.dispatchEvent(new Event("visibilitychange")),
  );
  await waitFor(() =>
    expect(nav.fetch.mock.calls.length).toBeGreaterThan(before),
  );
  // The last of the answers, and what is drawn after it.
  await act(async () => new Promise((done) => setTimeout(done, 20)));
}

const pages = [
  ["its own page", SYNTH + `&work=${WORK}&assignment=edit`],
  ["Attention", ATTENTION + "&assignment=edit"],
] as const;

test.each(pages)(
  "a change stays open when the synth goes away: %s",
  async (_name, address) => {
    await typeAt(address);
    server.synths = [];
    server.work = null;
    await look();
    expect(words().value).toBe("Count the boxes.");
    expect(screen.getByText(/^This task can't be saved any more/)).toBeTruthy();
    expect(
      screen.getByText("Nova is not available to you any more."),
    ).toBeTruthy();
  },
);

test.each(pages)(
  "a change stays open when the synth gets another owner: %s",
  async (_name, address) => {
    await typeAt(address);
    server.synths = [theirs];
    await look();
    expect(words().value).toBe("Count the boxes.");
  },
);

test("a new task stays open when the synth goes away", async () => {
  await typeAt(SYNTH + "&assignment=new");
  server.synths = [];
  await look();
  expect(words().value).toBe("Count the boxes.");
});

test("without a form the page says that the synth is not there", async () => {
  window.history.replaceState(null, "", SYNTH);
  await act(async () => void renderSynth(<InstancesPage />));
  await screen.findByRole("heading", { name: "Nova" });
  server.synths = [];
  await look();
  expect(screen.queryByRole("heading", { name: "Nova" })).toBeNull();
});
