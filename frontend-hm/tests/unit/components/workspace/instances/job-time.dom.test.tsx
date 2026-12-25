import {
  afterAll,
  afterEach,
  beforeEach,
  expect,
  rs,
  test,
} from "@rstest/core";
import { screen, waitFor } from "@testing-library/react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "owner-1" } }),
}));
const gate = rs.hoisted(() => ({ open: true }));
rs.mock("@/core/features/hooks", () => ({ useSynthTasks: () => gate.open }));

import { TimeRow } from "@/components/workspace/instances/job-time";
import { useHasRepeating } from "@/core/synth-tasks/hooks";

import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const SYNTH = "0123456789abcdef0123456789abcdef";
const task = { id: "t1", schedule_type: "cron", withdrawn: null };
const sent = rs.spyOn(globalThis, "fetch");
let answer: () => Response;
const tasks = (...list: object[]) => {
  answer = () => new Response(JSON.stringify({ tasks: list }), { status: 200 });
};

beforeEach(() => {
  gate.open = true;
  tasks();
  sent.mockReset().mockImplementation(async () => answer());
});
afterEach(cleanSynth);
afterAll(() => sent.mockRestore());

function Row({ services = [] as string[] }) {
  const repeating = useHasRepeating(SYNTH, true);
  return (
    <>
      <output>{String(repeating)}</output>
      <TimeRow
        words="every evening"
        synth={SYNTH}
        repeating={repeating}
        services={services}
      />
    </>
  );
}
const known = (what: string) =>
  waitFor(() => expect(screen.getByRole("status").textContent).toBe(what), {
    timeout: 5000,
  });
const row = () => screen.getByRole("listitem").textContent;

test("without such a task, the way to give it one is there", async () => {
  renderSynth(<Row services={["Sample Mail", "Sample Shop"]} />);
  expect(screen.queryByRole("link")).toBeNull();
  await known("false");
  expect(row()).toContain("Until you give it a task that repeats");
  expect(row()).toContain(
    "Such a task doesn't use your own Sample Mail or Sample Shop.",
  );
  const link = screen.getByRole("link", { name: "Set a time: every evening" });
  const { searchParams } = new URL((link as HTMLAnchorElement).href);
  expect(Object.fromEntries(searchParams)).toEqual({
    instance: SYNTH,
    tab: "work",
    assignment: "new",
    when: "repeats",
  });
});

test("only a task that comes again and still stands counts", async () => {
  tasks(
    { ...task, schedule_type: "once" },
    { ...task, withdrawn: { by: null, at: null } },
  );
  renderSynth(<Row />);
  await known("false");
  cleanSynth();
  tasks({ ...task, schedule_type: "once" }, task);
  renderSynth(<Row />);
  await known("true");
  expect(row()).toContain("It has a task that repeats.");
  expect(screen.queryByRole("link")).toBeNull();
});

test("where the tasks can't be read, one can still be given", async () => {
  answer = () => new Response("{}", { status: 500 });
  renderSynth(<Row />);
  await known("false");
  expect(screen.getByRole("link")).toBeTruthy();
});

test("while no synth can be given a time, nobody asks for tasks", async () => {
  gate.open = false;
  renderSynth(<Row services={["Sample Mail"]} />);
  await known("null");
  expect(row()).toContain("It can't start by itself yet");
  expect(row()).not.toContain("Sample Mail");
  expect(screen.queryByRole("link")).toBeNull();
  expect(sent).not.toHaveBeenCalled();
});
