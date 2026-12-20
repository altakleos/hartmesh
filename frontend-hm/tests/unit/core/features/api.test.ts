import { beforeEach, describe, expect, it, rs } from "@rstest/core";

rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "" }));

import { fetch } from "@/core/api/fetcher";
import {
  selectBranding,
  fetchSubagentBatchesCapability,
  fetchWorkspacePresentation,
} from "@/core/features/api";

const mockedFetch = rs.mocked(fetch);

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

beforeEach(() => {
  mockedFetch.mockReset();
});

describe("subagent batch feature capability", () => {
  it("keeps repository and worker availability independent", async () => {
    mockedFetch.mockResolvedValueOnce(
      jsonResponse({
        agents_api: { enabled: true },
        subagent_batches: {
          enabled: false,
          repository_available: true,
          worker_running: false,
          max_running: 3,
        },
      }),
    );

    await expect(fetchSubagentBatchesCapability()).resolves.toEqual({
      repositoryAvailable: true,
      workerRunning: false,
      maxRunning: 3,
    });
  });

  it("falls back to the legacy enabled flag during rolling upgrades", async () => {
    mockedFetch.mockResolvedValueOnce(
      jsonResponse({
        agents_api: { enabled: true },
        subagent_batches: { enabled: true, max_running: 4 },
      }),
    );

    await expect(fetchSubagentBatchesCapability()).resolves.toEqual({
      repositoryAvailable: true,
      workerRunning: true,
      maxRunning: 4,
    });
  });
});

describe("workspace presentation", () => {
  it("reads the profile and the starters the deployment configured", async () => {
    mockedFetch.mockResolvedValueOnce(
      jsonResponse({
        agents_api: { enabled: true },
        ui: {
          profile: "business",
          starters: [
            { id: "review", title: "Monthly review", prompt: "Build it." },
          ],
        },
      }),
    );

    await expect(fetchWorkspacePresentation()).resolves.toEqual({
      profile: "business",
      starters: [
        { id: "review", title: "Monthly review", prompt: "Build it." },
      ],
    });
  });

  it("offers every screen when the Gateway predates the setting", async () => {
    // A rolling upgrade must not take screens away from the people who had
    // them, so an absent block reads as the profile that shows everything.
    mockedFetch.mockResolvedValueOnce(
      jsonResponse({ agents_api: { enabled: true } }),
    );

    await expect(fetchWorkspacePresentation()).resolves.toEqual({
      profile: "developer",
      starters: [],
    });
  });

  it("drops a starter it could not put on a tile", async () => {
    mockedFetch.mockResolvedValueOnce(
      jsonResponse({
        agents_api: { enabled: true },
        ui: {
          profile: "kiosk",
          starters: [
            { id: "ok", title: "Fine", prompt: "Do it." },
            { id: "blank", title: "   ", prompt: "Do it." },
            { id: "missing" },
            "not a starter",
          ],
        },
      }),
    );

    await expect(fetchWorkspacePresentation()).resolves.toEqual({
      // An unknown profile is not a third mode; it is the safe one.
      profile: "developer",
      starters: [{ id: "ok", title: "Fine", prompt: "Do it." }],
    });
  });
});

describe("provider support", () => {
  it("selects provider support from a response with customer branding", () => {
    const branding = {
      company_name: "Example Services Co.",
      colors: { primary: "#0a6b3d", secondary: "#9ccdb4" },
      has_logo: true,
      provider: {
        display_name: " Hosting ",
        support_url: "https://help.example.test/help",
      },
    };
    expect(selectBranding({ agents_api: { enabled: true }, branding })).toEqual(
      {
        providerName: "Hosting",
        supportURL: "https://help.example.test/help",
      },
    );
  });

  it("defaults to no provider details on older Gateways", () => {
    expect(selectBranding({ agents_api: { enabled: true } })).toEqual({
      providerName: null,
      supportURL: null,
    });
  });

  it("keeps a valid link when the provider name is invalid", () => {
    expect(
      selectBranding({
        agents_api: { enabled: true },
        branding: {
          provider: {
            display_name: 42,
            support_url: "https://support.example.test/",
          },
        },
      }),
    ).toEqual({
      providerName: null,
      supportURL: "https://support.example.test/",
    });
  });
  it.each([
    "javascript:alert(1)",
    "http://help.example.test",
    "//help.example.test",
    "https://user:secret@example.test",
    "https://exam\nple.test",
    "https://example.test\\path",
    "not a url",
    42,
  ])("drops an invalid support destination: %s", (support_url) => {
    expect(
      selectBranding({
        agents_api: { enabled: true },
        branding: { provider: { support_url } },
      }).supportURL,
    ).toBeNull();
  });
});

it("support details count Unicode code points at the configured limits", () => {
  const destination = "https://example.test/".padEnd(2047, "a") + "🚀";
  const name = "🚀".repeat(80);
  const read = (display_name: string, support_url: string) =>
    selectBranding({
      agents_api: { enabled: true },
      branding: { provider: { display_name, support_url } },
    });
  expect(read(name, destination)).toEqual({
    providerName: name,
    supportURL: new URL(destination).href,
  });
  expect(read(name + "a", destination + "a")).toEqual({
    providerName: null,
    supportURL: null,
  });
});

it("accepts joiners in installed support names without accepting direction controls", () => {
  const provider = (name: string) =>
    selectBranding(
      {
        agents_api: { enabled: true },
        branding: { provider: { display_name: name } },
      },
      true,
    ).providerName;
  expect(provider("Team\u200dDesk")).toBe("Team\u200dDesk");
  expect(provider("a".repeat(80))).toBe("a".repeat(80));
  expect(provider("a".repeat(81))).toBeNull();
  expect(provider("Team\u202eDesk")).toBeNull();
});
