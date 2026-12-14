import { describe, expect, it } from "@rstest/core";

import type { StorageFeature } from "@/core/features/api";
import {
  fileAreaNotice,
  readStorageRefusal,
  storageRefusalSentence,
} from "@/core/file-areas/storage-state";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

describe("storage refusal presentation", () => {
  it("reads HTTP and stream envelopes and SDK HTTP errors", () => {
    const detail = {
      code: "storage-unavailable",
      reason: "space-not-assigned",
      detail_code: "no-seat",
      message: "raw server text",
    };
    const expected = {
      status: 503,
      code: "storage-unavailable",
      reason: "space-not-assigned",
      detailCode: "no-seat",
      message: "raw server text",
    };
    expect(readStorageRefusal({ status: 503, detail })).toEqual(expected);
    expect(readStorageRefusal({ status: 503, ...detail })).toEqual(expected);
    expect(
      readStorageRefusal({
        status: 503,
        message: `HTTP 503: ${JSON.stringify({ detail })}`,
      }),
    ).toEqual(expected);
    expect(readStorageRefusal({ error: { status: 503, detail } })).toEqual(
      expected,
    );
  });

  it.each([
    [507, "files-full"],
    [409, "storage-busy"],
    [503, "storage-unavailable"],
  ] as const)("reads code or reason for HTTP %i %s", (status, code) => {
    expect(readStorageRefusal({ status, code })?.code).toBe(code);
    const reason = { detail: "server explanation", reason: code };
    expect(readStorageRefusal({ status, ...reason })?.code).toBe(code);
    expect(readStorageRefusal({ status, detail: { reason: code } })?.code).toBe(
      code,
    );
    expect(
      readStorageRefusal(new Error(`HTTP ${status}: ${JSON.stringify(reason)}`))
        ?.code,
    ).toBe(code);
    expect(
      readStorageRefusal({ status, code: "unknown", reason: code }),
    ).toBeNull();
    expect(readStorageRefusal({ status: 500, reason: code })).toBeNull();
  });

  it("rejects mismatched status/code and unrelated messages", () => {
    for (const error of [
      null,
      "files-full",
      new Error("HTTP 507: broken JSON"),
      { status: 400, code: "files-full" },
      { status: 507, code: "future-code" },
    ])
      expect(readStorageRefusal(error)).toBeNull();
  });

  it("reads a failed slot as a fault, never as seats or as the person's own files", () => {
    const refusal = fileAreaNotice(
      { state: "incomplete", own: "fault" } as StorageFeature,
      null,
      "files",
    );
    expect(refusal?.detailCode).toBe("fault");
    const sentence = storageRefusalSentence(refusal, enUS, {
      area: "files",
      support: "Acme",
      administrator: true,
    });
    expect(sentence).toBe(enUS.chat.filesFault("Acme"));
    expect(sentence).not.toMatch(/seat|safety check/i);
    expect(
      storageRefusalSentence(refusal, zhCN, {
        area: "files",
        support: "管理员",
      }),
    ).toBe(zhCN.chat.filesFault("管理员"));
  });

  it("maps personal, shared and upload capacity refusals to active-locale text", () => {
    const refusal = readStorageRefusal({
      status: 507,
      code: "files-full",
      message: "raw",
    })!;
    expect(
      storageRefusalSentence(refusal, enUS, {
        area: "files",
        support: "an administrator",
      }),
    ).toBe(enUS.files.saveFull("an administrator"));
    expect(
      storageRefusalSentence(refusal, enUS, {
        area: "shared",
        support: "Acme",
      }),
    ).toBe(enUS.shared.full("Acme"));
    expect(
      storageRefusalSentence(refusal, zhCN, {
        area: "upload",
        filename: "statement.pdf",
        support: "管理员",
      }),
    ).toBe(zhCN.uploads.filesFull("statement.pdf", "管理员"));
  });

  it("distinguishes preparing, no seat and unchecked personal and shared files", () => {
    const missing = readStorageRefusal({
      status: 503,
      code: "storage-unavailable",
      reason: "space-not-assigned",
    })!;
    expect(
      storageRefusalSentence(missing, enUS, {
        area: "files",
        support: "an administrator",
      }),
    ).toBe(enUS.chat.filesPreparing("an administrator"));
    expect(
      storageRefusalSentence({ ...missing, detailCode: "no-seat" }, enUS, {
        area: "files",
        support: "Acme",
        administrator: true,
      }),
    ).toBe(enUS.chat.filesNoSeat(true, "Acme"));
    expect(
      storageRefusalSentence({ ...missing, reason: "space-unverified" }, enUS, {
        area: "shared",
        support: "Acme",
      }),
    ).toBe(enUS.shared.unchecked);
  });

  it.each([
    ["disk-too-small", enUS.agentInstances.unavailable.diskTooSmall(null)],
    [
      "storage-pool-missing",
      enUS.agentInstances.unavailable.storageMissing(null),
    ],
    [
      "inventory-unreadable",
      enUS.agentInstances.unavailable.storageUnreadable(null),
    ],
    [
      "host-unqualified",
      enUS.agentInstances.unavailable.serverNotReadyFiles(null),
    ],
    [
      "admission-failed",
      enUS.agentInstances.unavailable.serverCheckFailedFiles(null),
    ],
  ])("gives a user the reason and no provider for %s", (reason, expected) => {
    const refusal = readStorageRefusal({
      status: 503,
      code: "storage-unavailable",
      reason,
      message: "raw internal geometry",
    })!;
    expect(
      storageRefusalSentence(refusal, enUS, {
        area: "files",
        support: "an administrator",
      }),
    ).toBe(expected);
    expect(
      storageRefusalSentence(refusal, enUS, {
        area: "files",
        support: "Acme",
        administrator: true,
      }),
    ).not.toContain("raw internal geometry");
  });

  it("keeps unknown-reason server messages and chooses busy copy per area", () => {
    const unknown = readStorageRefusal({
      status: 503,
      code: "storage-unavailable",
      reason: "future-reason",
      message: "specific server explanation",
    })!;
    expect(
      storageRefusalSentence(unknown, enUS, { area: "files", support: "Acme" }),
    ).toBe("specific server explanation");
    const busy = readStorageRefusal({ status: 409, code: "storage-busy" })!;
    expect(
      storageRefusalSentence(busy, enUS, { area: "files", support: "Acme" }),
    ).toBe(enUS.files.busy);
    expect(
      storageRefusalSentence(busy, enUS, { area: "shared", support: "Acme" }),
    ).toBe(enUS.shared.busy);
  });
});
