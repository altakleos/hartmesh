import { afterEach, expect, test, rs } from "@rstest/core";
import { cleanup, render, renderHook, screen } from "@testing-library/react";

const state = rs.hoisted(() => ({ people: new Map(), locale: "en" }));
rs.mock("@/core/people/hooks", () => ({ usePeople: () => state.people }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "reader" } }),
}));
rs.mock("@/core/i18n/hooks", () => ({
  useI18n: () => ({ t: state.locale === "zh" ? zhCN : enUS }),
}));
import { PersonName, usePersonNames } from "@/components/workspace/person-name";
import {
  enUS,
  synthSettingsEnUS,
  workspaceFilesEnUS,
} from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

afterEach(() => {
  cleanup();
  state.people.clear();
  state.locale = "en";
});

test("distinguishes the reader's label from their name inside a sentence", () => {
  render(
    <>
      <PersonName id="reader" />
      <PersonName id="reader" inline />
    </>,
  );
  expect(screen.getByText("You")).toBeDefined();
  expect(screen.getByText("you")).toBeDefined();
});
test.each([
  [null, "lee@example.com"],
  ["Lee", "Lee"],
])("shows a directory name with email as fallback", (name, expected) => {
  state.people.set("lee", {
    status: "ready",
    person: { id: "lee", email: "lee@example.com", name, active: true },
  });
  render(<PersonName id="lee" />);
  expect(screen.getByText(expected)).toBeDefined();
});
test("distinguishes inactive and missing people from a failed lookup", () => {
  state.people.set("inactive", {
    status: "ready",
    person: {
      id: "inactive",
      email: "former@example.com",
      name: "Lee",
      active: false,
    },
  });
  state.people.set("missing", { status: "ready", person: null });
  state.people.set("failed", { status: "error", person: null });
  render(
    <>
      <PersonName id="inactive" />
      <PersonName id="missing" />
      <PersonName id="failed" />
    </>,
  );
  expect(screen.getByText("Lee (no longer active)")).toBeDefined();
  expect(screen.getByText("a former colleague")).toBeDefined();
  expect(screen.getByText("a colleague")).toBeDefined();
});
test("names somebody inactive without the mark where the sentence says it", () => {
  state.people.set("bo", {
    status: "ready",
    person: { name: "Bo Lind", active: false },
  });
  state.people.set("gone", { status: "ready", person: null });
  const { result } = renderHook(() => usePersonNames(["bo", "gone"], true));
  expect(result.current.get("bo", "bare")).toBe("Bo Lind");
  expect(result.current.get("bo")).toBe("Bo Lind (no longer active)");
  expect(result.current.get("gone", "bare")).toBe("A former colleague");
});
test("follows the active locale", () => {
  state.locale = "zh";
  render(<PersonName id="reader" />);
  expect(screen.getByText("你")).toBeDefined();
});

test("sentence subjects distinguish unavailable people from literal names", () => {
  state.people.set("gone", { status: "ready", person: null });
  state.people.set("missing", { status: "error" });
  state.people.set("named", {
    status: "ready",
    person: { name: "a colleague", active: true },
  });
  const { result } = renderHook(() =>
    usePersonNames(["reader", "gone", "missing", "named"], true),
  );
  const names = result.current;
  expect(names.get("reader", "sentence")).toBe("You");
  expect(names.get("gone", "sentence")).toBe("A former colleague");
  expect(names.get("missing", "sentence")).toBe("A colleague");
  expect(names.get("named", "sentence")).toBe("a colleague");
  expect(names.get("missing")).toBe("a colleague");
  expect(names.get("gone")).toBe("a former colleague");
});

test.each([
  ["gone", "A former colleague"],
  ["missing", "A colleague"],
])("uses a subject for each sentence about %s", (id, subject) => {
  state.people.set("gone", { status: "ready", person: null });
  state.people.set("missing", { status: "error" });
  const { result } = renderHook(() => usePersonNames([id], true));
  const who = result.current.get(id, "sentence")!;
  const { card, header, people, conversation, refusals, memoryNotice } =
    enUS.synths;
  expect(memoryNotice("Desk", who)).toContain(". " + subject + " can see");
  expect(enUS.agentWork.reconcileNeeded("Desk", who)).toContain(
    ". " + subject + " has to confirm",
  );
  for (const line of [
    card.handedBy(who, "today"),
    card.assignedBy(who, "today"),
    header.handedOver(who, "Desk", "Lee", "today"),
    header.ownerSet(who, "Lee", "today"),
    header.ownerSetSelf(who, "today"),
    header.ownerSetWithoutActor(who, "today"),
    people.addWarning(who),
    people.addFailed(who),
    people.cannotAdd(who),
    people.added(who),
    conversation.added(who, "Lee"),
    synthSettingsEnUS.removed(who, "Desk"),
    workspaceFilesEnUS.alreadySharedBy(who),
    refusals["person-unavailable"](who),
    refusals["no-access"].owner(who, "Desk"),
    refusals["no-access"].participant(who, "Desk", "Lee"),
    refusals["no-access"].participantOwnerless(who, "Desk"),
    refusals["is-owner"](who, "Desk"),
    refusals["same-owner"](who, "Desk"),
    refusals["already-participant"](who),
    refusals["synth-owner-limit"].person(who, 2),
  ])
    expect(line.startsWith(subject + " ")).toBe(true);
});
