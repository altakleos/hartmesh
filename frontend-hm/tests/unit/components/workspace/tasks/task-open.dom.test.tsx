import { afterEach, beforeEach, expect, rs, test } from "@rstest/core";
import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { useState } from "react";

const nav = rs.hoisted(() => ({
  fetch: rs.fn(),
  permissions: [] as string[],
}));
rs.mock("@/core/api/fetcher", () => ({ fetch: nav.fetch }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "toni", permissions: nav.permissions } }),
}));

import { TaskSwitch } from "@/components/workspace/tasks/task-open";

import { cleanSynth, renderSynth } from "../../../helpers/render-synth";
import { json, nova, NOVA, serve, server } from "../../../helpers/task-server";

beforeEach(() => {
  serve(nav.fetch);
  nav.permissions = ["agents:read", "agents:write"];
});
afterEach(cleanSynth);

const TIMED = { task: "count" };
const show = (
  open: boolean,
  locale: "en-US" | "zh-CN" = "en-US",
  target: React.ComponentProps<typeof TaskSwitch>["target"] = TIMED,
) =>
  act(
    async () =>
      void renderSynth(
        <TaskSwitch
          target={target}
          synth={nova}
          task={{ open_to_everyone: open, mine: "giver" }}
          stale={false}
        />,
        locale,
      ),
  );
test("whoever may only read has no switch", async () => {
  nav.permissions = ["agents:read"];
  await show(false);
  expect(screen.queryByRole("switch")).toBeNull();
});
const control = () => screen.getByRole("switch");
const isOn = () => control().getAttribute("aria-checked");
const confirm = (name = "Open to everyone") =>
  fireEvent.click(screen.getByRole("button", { name }));
const person = (id: string, name: string, active = true) => ({
  id,
  name,
  email: `${id}@example.com`,
  active,
});
const casey = person("casey", "Casey Hall");
const bo = person("bo", "Bo Lind");
const ana = person("ana", "Ana Ruiz");

test("opening a task asks first and says who that is now", async () => {
  server.people = [casey, bo, person("eli", "Eli Stone", false)];
  await show(false);
  expect(screen.getByText("Only you can open this task.")).toBeTruthy();
  fireEvent.click(control());
  expect(
    screen.getByRole("dialog", { name: "Open to everyone?" }),
  ).toBeTruthy();
  expect(
    await screen.findByText(
      "Everyone who can use Nova, now or later, can then open this whole task, with its results and files, and is asked its questions. Today that is Casey Hall and Bo Lind.",
    ),
  ).toBeTruthy();
  expect(server.sent).toEqual([]);
  confirm();
  await waitFor(() =>
    expect(server.sent).toEqual([
      { path: "/api/synth-tasks/count/open-to-everyone", body: { open: true } },
    ]),
  );
});

test.each([
  ["nobody", [], "Today nobody else can use it."],
  [
    "four",
    [casey, bo, ana, person("eli", "Eli Stone")],
    "Today that is 4 people.",
  ],
])("%s else who can use it", async (_name, people, sentence) => {
  server.people = people;
  await show(false);
  fireEvent.click(control());
  expect(await screen.findByText(new RegExp(` ${sentence}$`))).toBeTruthy();
});

test("without the list of people the question can still be answered", async () => {
  await show(false);
  nav.fetch.mockResolvedValueOnce(json({ detail: "x" }, 500));
  fireEvent.click(control());
  expect(await screen.findByText(/is asked its questions\.$/)).toBeTruthy();
  confirm();
  await waitFor(() => expect(server.sent).toHaveLength(1));
});

test("leaving the question changes nothing", async () => {
  await show(false);
  fireEvent.click(control());
  confirm("Cancel");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(server.sent).toEqual([]);
  expect(isOn()).toBe("false");
});

test("closing it goes without a question, for work without a time, too", async () => {
  await show(true, "en-US", { instance: NOVA, work: "w1" });
  expect(
    screen.getByText(
      "Everyone who can use Nova, now or later, can open this task and answer its questions.",
    ),
  ).toBeTruthy();
  fireEvent.click(control());
  expect(screen.queryByRole("dialog")).toBeNull();
  await waitFor(() =>
    expect(server.sent).toEqual([
      {
        path: `/api/agent-instances/${NOVA}/work/w1/open-to-everyone`,
        body: { open: false },
      },
    ]),
  );
});

test("whoever got an account since is counted when it is asked again", async () => {
  server.people = [casey, { ...bo, active: false }];
  await show(false);
  fireEvent.click(control());
  await screen.findByText(/Today that is Casey Hall\.$/);
  confirm("Cancel");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  server.people = [casey, bo];
  fireEvent.click(control());
  expect(
    await screen.findByText(/Today that is Casey Hall and Bo Lind\.$/),
  ).toBeTruthy();
});

test("a change that failed is told, and the switch stands as the task does", async () => {
  server.answers = [json({ detail: "x" }, 500)];
  await show(true);
  fireEvent.click(control());
  // It is open as long as the server did not say otherwise.
  expect(isOn()).toBe("true");
  expect((await screen.findByRole("alert")).textContent).toBe(
    "That did not work. Refresh the page, then try again.",
  );
  expect(isOn()).toBe("true");
});

test("a change that failed is no longer told once the task stands so anyway", async () => {
  server.answers = [json({ detail: "x" }, 500)];
  let set = (_open: boolean) => undefined as void;
  function Screen() {
    const [open, setOpen] = useState(true);
    set = setOpen;
    return (
      <TaskSwitch
        target={TIMED}
        synth={nova}
        task={{ open_to_everyone: open, mine: "giver" }}
        stale={false}
      />
    );
  }
  await act(async () => void renderSynth(<Screen />));
  fireEvent.click(control());
  await screen.findByRole("alert");
  // Closed in another window.
  act(() => set(false));
  expect(screen.queryByRole("alert")).toBeNull();
  act(() => set(true));
  expect(screen.queryByRole("alert")).toBeNull();
});

test("the question speaks Chinese", async () => {
  server.people = [casey];
  await show(false, "zh-CN");
  expect(screen.getByText("只有你能打开此任务。")).toBeTruthy();
  fireEvent.click(control());
  expect(screen.getByRole("dialog", { name: "对所有人开放？" })).toBeTruthy();
  expect(await screen.findByText(/目前是 Casey Hall。$/)).toBeTruthy();
});
