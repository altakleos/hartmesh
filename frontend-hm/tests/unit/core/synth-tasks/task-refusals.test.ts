import { describe, expect, it } from "@rstest/core";

import { InstanceApiError } from "@/core/agent-instances/api";
import { GatewayApiError } from "@/core/api/errors";
import { enUS } from "@/core/i18n/locales/en-US";
import { taskFormTranslations } from "@/core/i18n/locales/task-form";
import { isRefused, whyRefused } from "@/core/synth-tasks/refusals";

const reader = { name: "Nova", isOwner: true, owner: "you" };
const why = (
  status: number,
  body: unknown,
  { gone = false, as = reader as typeof reader | null } = {},
) =>
  whyRefused(
    InstanceApiError.fromResponse(status, body),
    enUS,
    taskFormTranslations("en-US"),
    as,
    gone,
  );

describe("an answer that was lost", () => {
  it("is no refusal, for the task may have been made", () => {
    expect(isRefused(new TypeError("offline"))).toBe(false);
    expect(isRefused(new DOMException("late", "TimeoutError"))).toBe(false);
    for (const status of [500, 502, 503, 504, 408, 429])
      expect(isRefused(new InstanceApiError(status, ""))).toBe(false);
    for (const status of [400, 403, 404, 409, 422, 501])
      expect(isRefused(new InstanceApiError(status, ""))).toBe(true);
  });

  it("is none either where the server says that it did nothing", () => {
    const off = { detail: { code: "scheduler_unavailable", message: "x" } };
    expect(isRefused(InstanceApiError.fromResponse(503, off))).toBe(true);
  });
});

describe("a refusal", () => {
  it("about the synth stands at the question who does it", () => {
    expect(why(409, { detail: "x", reason: "agent-not-active" })).toEqual({
      at: "who",
      text: enUS.synths.page.pausedNotice("Nova"),
    });
    expect(
      why(
        403,
        { detail: "x", reason: "not-owner" },
        { as: { ...reader, isOwner: false, owner: "Casey" } },
      ),
    ).toEqual({
      at: "who",
      text: "Only Nova's owner can do this. Ask Casey.",
    });
    expect(
      why(404, { detail: "x", reason: "unavailable" }, { gone: true }),
    ).toEqual({ at: "who", text: "Nova is not available to you any more." });
  });

  it("names the file that is not shared, where the page knows it", () => {
    const answered = whyRefused(
      InstanceApiError.fromResponse(409, {
        detail: "x",
        reason: "source-not-shared",
      }),
      enUS,
      taskFormTranslations("en-US"),
      reader,
      false,
      "prices.csv",
    );
    expect(answered.text).toContain("Save prices.csv to Nova's library");
  });

  it("names a file that is gone at the files", () => {
    expect(
      why(409, { detail: "x", reason: "source-missing", file: "a.csv" }),
    ).toEqual({
      at: "files",
      text: "a.csv is not there any more. Remove it, or add another file.",
    });
  });

  it("of a schedule keeps its released sentence at the time", () => {
    const refused = why(422, {
      detail: { code: "once_too_soon", message: "Raw", params: { a: 1 } },
    });
    expect(refused.at).toBe("when");
    expect(refused.schedule).toBeInstanceOf(GatewayApiError);
    expect(refused.schedule).toMatchObject({
      code: "once_too_soon",
      detail: "Raw",
      params: { a: 1 },
      status: 422,
    });
  });

  it("of the conversation it answers in stands there", () => {
    expect(
      why(404, { detail: { code: "thread_not_found", message: "x" } }).at,
    ).toBe("conversation");
    expect(why(501, { detail: "x" }, { as: null }).at).toBe("conversation");
  });

  it("of one task too many is the same for both", () => {
    const own = why(409, {
      detail: {
        code: "task_quota_exceeded",
        message: "x",
        params: { limit: 20 },
      },
    });
    const synth = why(409, { detail: "x", reason: "limit-reached", limit: 20 });
    for (const refused of [own, synth]) {
      expect(refused.at).toBe("save");
      expect(refused.schedule).toMatchObject({
        code: "task_quota_exceeded",
        params: { limit: 20 },
      });
    }
  });

  it("nobody foresaw stands above the buttons", () => {
    expect(why(404, { detail: "x", reason: "unavailable" })).toEqual({
      at: "save",
      text: enUS.agentInstances.operationError,
    });
    expect(why(422, { detail: [{ msg: "x" }] }, { as: null })).toMatchObject({
      at: "save",
      schedule: { code: "", status: 422 },
    });
  });
});
