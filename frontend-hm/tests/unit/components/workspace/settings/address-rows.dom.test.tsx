import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { toast } from "sonner";

rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "" }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "admin-1", system_role: "admin" } }),
}));
const features = rs.hoisted(() => ({
  connections: true,
  programs: true,
  // What the product calls a provider without a name, in the page's language.
  provider: "",
}));
rs.mock("@/core/features/hooks", () => ({
  useAgentInstances: () => ({ connections: features.connections }),
  useCustomerAdministration: () => ({ localMcpManagement: features.programs }),
  useBranding: () => ({
    administrator: true,
    providerName: null,
    providerLabel: features.provider,
    supportURL: null,
  }),
}));

import { ToolSettingsPage } from "@/components/workspace/settings/tool-settings-page";
import { fetch } from "@/core/api/fetcher";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";
import type { MCPServerConfig } from "@/core/mcp/types";

/** An entry as the server sends it, with every field it always has. */
function entry(overrides: Partial<MCPServerConfig> = {}): MCPServerConfig {
  return {
    enabled: true,
    type: "http",
    command: null,
    args: [],
    env: {},
    url: "https://mcp.parts.example/mcp",
    headers: { Authorization: "***" },
    oauth: null,
    agent_auth: false,
    user_auth: null,
    headers_from_context: null,
    description: "Orders and deliveries",
    routing: { mode: "off", priority: 0, keywords: [] },
    tools: {},
    tool_name_prefix: true,
    tool_call_timeout: null,
    session_init_timeout: 60,
    task_toolsets: [],
    ...overrides,
  };
}
const program = (overrides: Partial<MCPServerConfig> = {}) =>
  entry({
    type: "stdio",
    command: "uvx",
    args: ["local-tools"],
    url: null,
    headers: {},
    description: "Local tools",
    ...overrides,
  });

type Answer = () => Response | Promise<Response>;
const json = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), { status });
/** The answer to a read of the list that fails. */
const unread = () => json({ detail: "Internal words" }, 503);

let servers: Record<string, MCPServerConfig>;
let counts: Record<string, number>;
let calls: { act: string; body?: unknown }[];
/** Replaces the answer to `METHOD path`; a thrown error loses it. */
let answers: Record<string, Answer>;
let client: QueryClient;

/** What the server answers with 400 to a switch that it does not turn on. */
const REFUSED = [
  "MCP server 'parts' uses disallowed stdio command 'uvx'. Allowed commands: npx. Configure DEER_FLOW_MCP_STDIO_COMMAND_ALLOWLIST to extend this list.",
  "MCP connections on this deployment must use a public HTTP(S) address.",
  "Values that begin with `$` are not accepted for MCP connections on this deployment.",
];
const LIST = "GET /api/mcp/config";
const CHECK = "POST /api/mcp/config/servers/parts/check";
const SWITCH = "PATCH /api/mcp/config";
const writes = () => calls.filter(({ act }) => !act.startsWith("GET"));

function answer(key: string, body?: Record<string, unknown>) {
  const custom = answers[key];
  if (custom) return custom();
  const list = () => json({ mcp_servers: servers });
  if (key === LIST)
    return json({ mcp_servers: servers, given_agent_counts: counts });
  if (key === SWITCH) {
    const name = body!.server_name as string;
    servers = {
      ...servers,
      [name]: { ...servers[name]!, enabled: body!.enabled as boolean },
    };
    return list();
  }
  if (key === "PUT /api/mcp/config/server") {
    servers = {
      ...servers,
      [body!.server_name as string]: body!.server as MCPServerConfig,
    };
    return list();
  }
  if (key === "POST /api/mcp/config/servers") {
    servers = {
      ...servers,
      ...(body!.mcp_servers as Record<string, MCPServerConfig>),
    };
    return list();
  }
  if (key.endsWith("/check"))
    return json({ status: "connected", tool_count: 3 });
  const [, removed] =
    /^DELETE \/api\/mcp\/config\/servers\/(.+)$/.exec(key) ?? [];
  if (removed) {
    servers = Object.fromEntries(
      Object.entries(servers).filter(([name]) => name !== removed),
    );
    return list();
  }
  throw new Error(`Unexpected request: ${key}`);
}

beforeEach(() => {
  features.connections = true;
  features.programs = true;
  servers = { parts: entry() };
  counts = {};
  calls = [];
  answers = {};
  rs.spyOn(toast, "error");
  rs.mocked(fetch).mockImplementation(async (input, init) => {
    const act = `${init?.method ?? "GET"} ${input as string}`;
    const body =
      typeof init?.body === "string"
        ? (JSON.parse(init.body) as Record<string, unknown>)
        : undefined;
    calls.push({ act, body });
    return answer(act, body);
  });
});
afterEach(() => {
  cleanup();
  client.clear();
  rs.restoreAllMocks();
});

async function open(zh = false) {
  features.provider = (zh ? zhCN : enUS).agentInstances.providerFallback;
  client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <I18nContext.Provider
        value={{
          locale: zh ? "zh-CN" : "en-US",
          setLocale: () => undefined,
          t: zh ? zhCN : enUS,
        }}
      >
        <ToolSettingsPage />
      </I18nContext.Provider>
    </QueryClientProvider>,
  );
  await waitFor(() =>
    expect(screen.queryByText(zh ? /加载中/ : "Loading...")).toBeNull(),
  );
}
const row = (name = "parts") => {
  const found = screen
    // An open window hides what is behind it from a screen reader.
    .queryAllByRole("listitem", { hidden: true })
    .find((item) => item.querySelector("bdi")?.textContent === name);
  if (!found) throw new Error(`No row for ${name}`);
  return found;
};
const inRow = (name = "parts") => within(row(name));
const flip = (name = "parts") => inRow(name).getByRole("switch");
const isOn = (name = "parts") => flip(name).getAttribute("aria-checked");
const link = (label: string, name = "parts") =>
  inRow(name).getByRole("button", { name: `${label}: ${name}` });
const press = (label: string, name = "parts") =>
  fireEvent.click(link(label, name));
const dialog = () => within(screen.getAllByRole("dialog").at(-1)!);
const after = (first: Element, second: Element) =>
  Boolean(
    first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING,
  );
function held() {
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { gate, release };
}

for (const zh of [false, true]) {
  const say = (en: string, cn: string) => (zh ? cn : en);
  const colon = say(": ", "：");

  describe(`entries added by address, Chinese ${zh}`, () => {
    it("stand in rows with the host, two links and a switch", async () => {
      await open(zh);
      const item = inRow();
      item.getByText("mcp.parts.example", { exact: true });
      expect(
        item.getAllByRole("button").map((button) => button.textContent),
      ).toEqual([say("Check", "检查"), say("Change setup", "更改设置")]);
      for (const label of [
        say("Check", "检查"),
        say("Change setup", "更改设置"),
      ])
        item.getByRole("button", { name: `${label}${colon}parts` });
      item.getByRole("switch", {
        name: say("Switch parts on for the company", "为公司开启 parts"),
      });
      expect(
        row().querySelector('[data-theme-part="tile"]')?.textContent,
      ).toMatch(/^p$/i);
      // What the entry is for is read in its setup.
      expect(item.queryByText("Orders and deliveries")).toBeNull();
    });

    it.each([
      [
        0,
        "Your change applies to every synth that has this connection, from its next action.",
        "此更改将在使用此连接的每个 Synth 的下一次操作时生效。",
      ],
      [
        1,
        "Your change applies to every synth that has this connection, from its next action. 1 shared synth has it now.",
        "此更改将在使用此连接的每个 Synth 的下一次操作时生效。目前有 1 个共享 Synth 在使用它。",
      ],
      [
        3,
        "Your change applies to every synth that has this connection, from its next action. 3 shared synths have it now.",
        "此更改将在使用此连接的每个 Synth 的下一次操作时生效。目前有 3 个共享 Synth 在使用它。",
      ],
    ])(
      "says after a change who it applies to, with %s shared synths",
      async (given, en, cn) => {
        servers = { parts: entry({ enabled: false }) };
        counts = { parts: given };
        await open(zh);
        fireEvent.click(flip());
        await inRow().findByText(say(en, cn), { exact: true });
      },
    );

    it.each([
      [
        0,
        "Remove “parts”? No chat and no synth can use it any more. If you add a connection with the same name later, each synth's owner must switch it on again.",
        "要移除「parts」吗？任何聊天和 Synth 都将无法再使用它。日后即使添加同名连接，各 Synth 的所有者也需要重新开启。",
      ],
      [
        1,
        "Remove “parts”? No chat and no synth can use it any more. 1 shared synth has it now. If you add a connection with the same name later, each synth's owner must switch it on again.",
        "要移除「parts」吗？任何聊天和 Synth 都将无法再使用它。目前有 1 个共享 Synth 在使用它。日后即使添加同名连接，各 Synth 的所有者也需要重新开启。",
      ],
      [
        3,
        "Remove “parts”? No chat and no synth can use it any more. 3 shared synths have it now. If you add a connection with the same name later, each synth's owner must switch it on again.",
        "要移除「parts」吗？任何聊天和 Synth 都将无法再使用它。目前有 3 个共享 Synth 在使用它。日后即使添加同名连接，各 Synth 的所有者也需要重新开启。",
      ],
    ])(
      "asks before removing where %s shared synths have it",
      async (given, en, cn) => {
        counts = { parts: given };
        await open(zh);
        fireEvent.click(
          inRow().getByRole("button", {
            name: `${say("Change setup", "更改设置")}${colon}parts`,
          }),
        );
        fireEvent.click(
          dialog().getByRole("button", {
            name: say("Remove this connection", "移除此连接"),
          }),
        );
        dialog().getByText(say(en, cn), { exact: true });
      },
    );

    it.each([
      [
        undefined,
        "No chat and no synth can use parts. It is kept: switching it on again brings it back.",
        "任何聊天和 Synth 都将无法使用 parts。它会保留，重新开启后即可恢复。",
      ],
      [
        1,
        "No chat and no synth can use parts. 1 shared synth has it now. It is kept: switching it on again brings it back.",
        "任何聊天和 Synth 都将无法使用 parts。目前有 1 个共享 Synth 在使用它。它会保留，重新开启后即可恢复。",
      ],
      [
        2,
        "No chat and no synth can use parts. 2 shared synths have it now. It is kept: switching it on again brings it back.",
        "任何聊天和 Synth 都将无法使用 parts。目前有 2 个共享 Synth 在使用它。它会保留，重新开启后即可恢复。",
      ],
    ])(
      "asks before switching off where %s synths have it",
      async (given, en, cn) => {
        if (given) counts = { parts: given };
        await open(zh);
        fireEvent.click(flip());
        const question = within(
          screen.getByRole("dialog", {
            name: say("Switch parts off?", "关闭 parts？"),
          }),
        );
        question.getByText(say(en, cn), { exact: true });
        expect(writes()).toEqual([]);
        fireEvent.click(
          question.getByRole("button", { name: say("Switch off", "关闭") }),
        );
        await waitFor(() => expect(isOn()).toBe("false"));
        expect(writes()).toEqual([
          { act: SWITCH, body: { server_name: "parts", enabled: false } },
        ]);
      },
    );

    it("says in the row that the switch did not move", async () => {
      answers[SWITCH] = () => json({ detail: "Internal words" }, 500);
      await open(zh);
      fireEvent.click(flip());
      fireEvent.click(
        dialog().getByRole("button", { name: say("Switch off", "关闭") }),
      );
      expect((await inRow().findByRole("alert")).textContent).toBe(
        say(
          "parts could not be switched off. Try again.",
          "无法关闭 parts。请重试。",
        ),
      );
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(isOn()).toBe("true");
      await waitFor(() => expect(document.activeElement).toBe(flip()));
      expect(toast.error).not.toHaveBeenCalled();
      delete answers[SWITCH];
      servers = { parts: entry({ enabled: false }) };
      await act(() => client.invalidateQueries());
      await waitFor(() => expect(inRow().queryByRole("alert")).toBeNull());
      answers[SWITCH] = () => {
        throw new TypeError("Failed to fetch");
      };
      fireEvent.click(flip());
      expect((await inRow().findByRole("alert")).textContent).toBe(
        say(
          "parts could not be switched on. Try again.",
          "无法开启 parts。请重试。",
        ),
      );
    });

    it.each(REFUSED)("gives the server's reason: %s", async (detail) => {
      servers = { parts: entry({ enabled: false }) };
      answers[SWITCH] = () => json({ detail }, 400);
      await open(zh);
      fireEvent.click(flip());
      const said = (await inRow().findByRole("alert")).textContent;
      expect(said).toContain(
        say("parts could not be switched on.", "无法开启 parts。"),
      );
      expect(said.endsWith(detail)).toBe(true);
      // Pressing again would change nothing.
      expect(said).not.toContain(say("Try again", "请重试"));
      expect(toast.error).not.toHaveBeenCalled();
      expect(isOn()).toBe("false");
      expect(document.activeElement).toBe(flip());
    });

    it("says under the list that an entry is gone", async () => {
      servers = { parts: entry(), stock: entry() };
      const detail = "MCP server 'parts' not found";
      answers[SWITCH] = () => {
        servers = { stock: entry() };
        return json({ detail }, 404);
      };
      await open(zh);
      fireEvent.click(flip());
      fireEvent.click(
        dialog().getByRole("button", { name: say("Switch off", "关闭") }),
      );
      await waitFor(() =>
        expect(screen.queryAllByRole("listitem")).toHaveLength(1),
      );
      const said = screen.getByRole("alert");
      expect(said.closest("li")).toBeNull();
      expect(after(row("stock"), said)).toBe(true);
      expect(said.textContent).toContain(
        say("parts could not be switched off.", "无法关闭 parts。"),
      );
      expect(said.textContent).toContain(detail);
      expect(screen.queryByRole("dialog")).toBeNull();
      await waitFor(() =>
        expect(document.activeElement).toBe(
          screen.getByRole("button", {
            name: say("Add connection", "添加连接"),
          }),
        ),
      );
    });

    it("opens the form under the name of the entry, with its removal at the end", async () => {
      counts = { parts: 2 };
      await open(zh);
      fireEvent.click(
        inRow().getByRole("button", {
          name: `${say("Change setup", "更改设置")}${colon}parts`,
        }),
      );
      const form = within(
        screen.getByRole("dialog", {
          name: say("Set up parts", "设置 parts"),
        }),
      );
      // Everything that stood on the card can still be read.
      expect(form.getByDisplayValue("Orders and deliveries")).toBeDefined();
      expect(
        form.getByDisplayValue("https://mcp.parts.example/mcp"),
      ).toBeDefined();
      form.getByText(
        say("Switched on for 2 shared synths.", "已为 2 个共享 Synth 开启。"),
        {
          exact: false,
        },
      );
      const remove = form.getByRole("button", {
        name: say("Remove this connection", "移除此连接"),
      });
      expect(
        after(
          form.getByRole("button", {
            name: say("Paste a JSON definition instead", "改为粘贴 JSON 定义"),
          }),
          remove,
        ),
      ).toBe(true);
    });

    it("sends a name that is taken to the link that is there now", async () => {
      await open(zh);
      fireEvent.click(
        screen.getByRole("button", { name: say("Add connection", "添加连接") }),
      );
      fireEvent.click(
        dialog().getByRole("button", {
          name: say("Paste a JSON definition instead", "改为粘贴 JSON 定义"),
        }),
      );
      const link = say("Change setup", "更改设置");
      const gone = say("Edit", "编辑");
      expect(screen.getByRole("dialog").textContent).toContain(link);
      expect(screen.getByRole("dialog").textContent).not.toContain(gone);
      fireEvent.change(dialog().getByRole("textbox"), {
        target: { value: '{"parts": {"command": "uvx"}}' },
      });
      fireEvent.click(
        dialog().getByRole("button", { name: say("Save", "保存") }),
      );
      const refusal = dialog().getByRole("alert").textContent;
      expect(refusal).toContain(link);
      expect(refusal).not.toContain(gone);
      expect(writes()).toEqual([]);
    });

    it("has a button under the list, also when the list is empty", async () => {
      servers = {};
      await open(zh);
      const empty = screen.getByText(
        say("Nothing has been added by address.", "尚未按地址添加任何连接。"),
      );
      const add = screen.getByRole("button", {
        name: say("Add connection", "添加连接"),
      });
      expect(after(empty, add)).toBe(true);
      expect(screen.queryAllByRole("listitem")).toHaveLength(0);
    });
  });
}

describe("the line of an entry", () => {
  it.each([
    ["uvx", "uvx"],
    ["/opt/tools/bin/stock-server", "stock-server"],
  ])("names the program %s that it starts", async (command, said) => {
    servers = { local: program({ command }) };
    await open();
    inRow("local").getByText(said, { exact: true });
    // There is no address to check.
    expect(
      inRow("local")
        .getAllByRole("button")
        .map((button) => button.textContent),
    ).toEqual(["Change setup"]);
  });

  it.each([
    ["$PARTS_ADDRESS", "$PARTS_ADDRESS"],
    ["$PARTS_ADDRESS/mcp?key=sample-secret", "$PARTS_ADDRESS"],
    ["https://sample:secret@mcp parts/mcp?key=sample-secret", "mcp parts"],
    ["parts.example:8443/mcp?key=sample-secret", "parts.example:8443"],
  ])(
    "shows an address that cannot be read here without its path: %s",
    async (url, said) => {
      servers = { parts: entry({ url }) };
      await open();
      inRow().getByText(said, { exact: true });
      expect(row().textContent).not.toContain("secret");
    },
  );

  it("starts with what is known of a program without a command", async () => {
    features.programs = false;
    counts = { local: 2 };
    servers = { local: program({ command: null }) };
    await open();
    inRow("local").getByText("Local tools · Switched on for 2 shared synths", {
      exact: true,
    });
  });

  it("keeps the description of a program that nobody here can change", async () => {
    features.programs = false;
    servers = { local: program(), parts: entry() };
    await open();
    inRow("local").getByText("uvx · Local tools", { exact: true });
    expect(link("Change setup", "local").getAttribute("aria-disabled")).toBe(
      "true",
    );
    press("Change setup", "local");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect((flip("local") as HTMLButtonElement).disabled).toBe(true);
    expect(link("Change setup").getAttribute("aria-disabled")).toBeNull();
  });

  it("comes before the button that adds another", async () => {
    servers = { parts: entry(), local: program() };
    await open();
    expect(
      screen
        .getAllByRole("listitem")
        .map((item) => item.querySelector("bdi")!.textContent),
    ).toEqual(["parts", "local"]);
    expect(
      after(
        row("local"),
        screen.getByRole("button", { name: "Add connection" }),
      ),
    ).toBe(true);
  });
});

describe("checking an entry", () => {
  it.each([
    [1, "Connected. 1 tool."],
    [3, "Connected. 3 tools."],
  ])("says while and after it that %i answered", async (tools, said) => {
    const { gate, release } = held();
    answers[CHECK] = async () => {
      await gate;
      return json({ status: "connected", tool_count: tools });
    };
    await open();
    press("Check");
    expect(inRow().getByRole("status").textContent).toBe(
      "Checking the connection…",
    );
    expect(inRow().queryByText("mcp.parts.example")).toBeNull();
    press("Check");
    expect(writes()).toHaveLength(1);
    release();
    await waitFor(() =>
      expect(inRow().getByRole("status").textContent).toBe(said),
    );
    expect(row().querySelector(".text-warn")).toBeNull();
  });

  it.each(Object.entries(enUS.settings.tools.connection.reasons))(
    "warns under the row when the answer is %s",
    async (reason, sentence) => {
      answers[CHECK] = () => json({ status: "failed", reason });
      await open();
      press("Check");
      const status = await inRow().findByText(sentence);
      expect(status.closest(".text-warn")).not.toBeNull();
      expect(status.closest('[role="status"]')).not.toBeNull();
      inRow().getByText("mcp.parts.example", { exact: true });
    },
  );

  it("warns when the check itself could not be made", async () => {
    answers[CHECK] = () => json({ detail: "Internal words" }, 503);
    await open();
    press("Check");
    const said = await inRow().findByText("Could not complete the check.");
    expect(said.closest(".text-warn")).not.toBeNull();
  });

  it("leaves its answer in the row while other things are done", async () => {
    servers = { parts: entry(), stock: entry({ description: "" }) };
    answers[CHECK] = () => json({ status: "failed", reason: "timeout" });
    const fault = "The service did not answer in time.";
    await open();
    press("Check");
    await inRow().findByText(fault);
    // Other entries, and a form that is closed again, leave it alone.
    press("Check", "stock");
    await inRow("stock").findByText("Connected. 3 tools.");
    inRow().getByText(fault);
    press("Change setup");
    fireEvent.click(dialog().getByRole("button", { name: "Cancel" }));
    inRow().getByText(fault);
    fireEvent.click(flip());
    fireEvent.click(dialog().getByRole("button", { name: "Cancel" }));
    inRow().getByText(fault);
    fireEvent.click(flip());
    fireEvent.click(dialog().getByRole("button", { name: "Switch off" }));
    await waitFor(() => expect(isOn()).toBe("false"));
    expect(inRow().queryByText(fault)).toBeNull();
    fireEvent.click(flip());
    await waitFor(() => expect(isOn()).toBe("true"));
    expect(inRow().queryByText(fault)).toBeNull();
    inRow("stock").getByText("Connected. 3 tools.");
  });

  it("is not offered for an entry that is switched off", async () => {
    servers = { parts: entry({ enabled: false }) };
    await open();
    expect(
      inRow()
        .getAllByRole("button")
        .map((button) => button.textContent),
    ).toEqual(["Change setup"]);
    inRow().getByText("mcp.parts.example", { exact: true });
  });

  it("follows a saved form, and says that it was saved", async () => {
    answers[CHECK] = () => json({ status: "failed", reason: "refused" });
    counts = { parts: 1 };
    await open();
    press("Change setup");
    fireEvent.change(dialog().getByLabelText("Description (optional)"), {
      target: { value: "Orders" },
    });
    fireEvent.click(dialog().getByRole("button", { name: "Save and check" }));
    const warning = await inRow().findByText(
      /^Saved\. The connection was refused\./,
    );
    expect(warning.closest(".text-warn")).not.toBeNull();
    inRow().getByText("1 shared synth has it now.", { exact: false });
    expect(writes().map(({ act }) => act)).toEqual([
      "PUT /api/mcp/config/server",
      CHECK,
    ]);
    await waitFor(() =>
      expect(document.activeElement).toBe(link("Change setup")),
    );
  });

  it("is not made for an entry that is saved while it is off", async () => {
    servers = { parts: entry({ enabled: false }) };
    answers[CHECK] = () => json({ status: "failed", reason: "refused" });
    await open();
    press("Change setup");
    fireEvent.change(dialog().getByLabelText("Description (optional)"), {
      target: { value: "Orders" },
    });
    fireEvent.click(dialog().getByRole("button", { name: "Save and check" }));
    expect((await inRow().findByText(/^Saved\./)).closest(".text-warn")).toBe(
      null,
    );
    inRow().getByText("mcp.parts.example", { exact: true });
    expect(row().querySelector(".text-warn")).toBeNull();
    expect(writes().map(({ act }) => act)).toEqual([
      "PUT /api/mcp/config/server",
    ]);
  });

  it("answers each row, whichever is answered first", async () => {
    servers = { parts: entry(), stock: entry() };
    const first = held();
    const second = held();
    answers[CHECK] = async () => {
      await first.gate;
      return json({ status: "connected", tool_count: 1 });
    };
    answers["POST /api/mcp/config/servers/stock/check"] = async () => {
      await second.gate;
      return json({ status: "failed", reason: "timeout" });
    };
    await open();
    press("Check");
    press("Check", "stock");
    const pending = "Checking the connection…";
    inRow().getByText(pending);
    inRow("stock").getByText(pending);
    second.release();
    await inRow("stock").findByText("The service did not answer in time.");
    inRow().getByText(pending);
    first.release();
    await inRow().findByText("Connected. 1 tool.");
    inRow("stock").getByText("The service did not answer in time.");
  });

  it.each([
    ["an answer", () => json({ status: "connected", tool_count: 3 })],
    ["a conflict", () => json({ detail: "Connection changed" }, 409)],
  ])(
    "says nothing of %s that comes after the switch went off",
    async (_, late) => {
      const { gate, release } = held();
      answers[CHECK] = async () => {
        await gate;
        return late();
      };
      const off = held();
      answers[SWITCH] = async () => {
        await off.gate;
        servers = { parts: entry({ enabled: false }) };
        return json({ mcp_servers: servers });
      };
      await open();
      press("Check");
      fireEvent.click(flip());
      fireEvent.click(dialog().getByRole("button", { name: "Switch off" }));
      await dialog().findByRole("button", { name: "Switching off…" });
      const only = () => {
        expect(row().textContent).toContain("mcp.parts.example");
        expect(row().textContent).not.toMatch(/Connected|Could not|Checking/);
      };
      await act(async () => release());
      only();
      off.release();
      await waitFor(() => expect(isOn()).toBe("false"));
      only();
    },
  );

  it("says nothing of an earlier entry with the same name", async () => {
    const { gate, release } = held();
    answers[CHECK] = async () => {
      await gate;
      return json({ status: "connected", tool_count: 3 });
    };
    servers = { parts: entry(), stock: entry() };
    await open();
    press("Check");
    servers = { stock: entry() };
    await act(() => client.invalidateQueries());
    await waitFor(() =>
      expect(screen.queryAllByRole("listitem")).toHaveLength(1),
    );
    servers = { parts: entry(), stock: entry() };
    await act(() => client.invalidateQueries());
    await waitFor(() =>
      expect(screen.queryAllByRole("listitem")).toHaveLength(2),
    );
    await act(async () => release());
    inRow().getByText("mcp.parts.example", { exact: true });
    expect(row().textContent).not.toMatch(/Connected|Checking/);
  });

  it("goes on in one row while another entry is changed", async () => {
    servers = { parts: entry(), stock: entry() };
    const { gate, release } = held();
    answers[CHECK] = async () => {
      await gate;
      return json({ status: "connected", tool_count: 3 });
    };
    await open();
    press("Check");
    press("Change setup", "stock");
    fireEvent.change(dialog().getByLabelText("Description (optional)"), {
      target: { value: "Shelves" },
    });
    fireEvent.click(dialog().getByRole("button", { name: "Save and check" }));
    await inRow("stock").findByText("Saved. Connected. 3 tools.");
    inRow().getByText("Checking the connection…");
    release();
    await inRow().findByText("Connected. 3 tools.");
    inRow("stock").getByText("Saved. Connected. 3 tools.");
  });
});

describe("the switch of an entry", () => {
  it.each([
    ["fails too", () => json({ detail: "Internal words" }, 503)],
    ["does not end", () => new Promise<Response>(() => undefined)],
  ])(
    "keeps the list when reading it again %s after a refusal",
    async (_, again) => {
      servers = { parts: entry(), stock: entry() };
      answers[SWITCH] = () => json({ detail: "Internal words" }, 500);
      await open();
      const before = calls.length;
      answers[LIST] = again;
      fireEvent.click(flip());
      fireEvent.click(dialog().getByRole("button", { name: "Switch off" }));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      await waitFor(() =>
        expect(calls.slice(before).map(({ act }) => act)).toEqual([
          SWITCH,
          LIST,
        ]),
      );
      await act(async () => undefined);
      expect(screen.getAllByRole("listitem")).toHaveLength(2);
      expect(inRow().getByRole("alert").textContent).toBe(
        "parts could not be switched off. Try again.",
      );
      expect(document.body.textContent).not.toContain("Internal words");
      await waitFor(() => expect(document.activeElement).toBe(flip()));
    },
  );

  it("stays on when the question is left, and keeps the focus", async () => {
    await open();
    for (const leave of [
      () => fireEvent.click(dialog().getByRole("button", { name: "Cancel" })),
      () =>
        fireEvent.keyDown(document.activeElement!, {
          key: "Escape",
          code: "Escape",
        }),
    ]) {
      fireEvent.click(flip());
      const cancel = dialog().getByRole("button", { name: "Cancel" });
      await waitFor(() => expect(document.activeElement).toBe(cancel));
      leave();
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      await waitFor(() => expect(document.activeElement).toBe(flip()));
      expect(isOn()).toBe("true");
    }
    expect(writes()).toEqual([]);
  });

  it("cannot be left while the answer is awaited", async () => {
    const { gate, release } = held();
    answers[SWITCH] = async () => {
      await gate;
      servers = { parts: entry({ enabled: false }) };
      return json({ mcp_servers: servers });
    };
    await open();
    fireEvent.click(flip());
    fireEvent.click(dialog().getByRole("button", { name: "Switch off" }));
    const busy = await dialog().findByRole("button", {
      name: "Switching off…",
    });
    fireEvent.click(busy);
    fireEvent.keyDown(busy, { key: "Escape", code: "Escape" });
    expect(screen.getByRole("dialog")).toBeDefined();
    release();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(isOn()).toBe("false");
    expect(writes()).toHaveLength(1);
    await waitFor(() => expect(document.activeElement).toBe(flip()));
  });

  it("switches on without a question, and says for how many synths", async () => {
    servers = { parts: entry({ enabled: false }) };
    counts = { parts: 2 };
    await open();
    fireEvent.click(flip());
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => expect(isOn()).toBe("true"));
    expect(writes()).toEqual([
      { act: SWITCH, body: { server_name: "parts", enabled: true } },
    ]);
    await inRow().findByText("2 shared synths have it now.", { exact: false });
  });

  it("believes the list when the answer was lost on the way", async () => {
    answers[SWITCH] = () => {
      servers = { parts: entry({ enabled: false }) };
      throw new TypeError("Failed to fetch");
    };
    await open();
    fireEvent.click(flip());
    fireEvent.click(dialog().getByRole("button", { name: "Switch off" }));
    await waitFor(() => expect(isOn()).toBe("false"));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("counts no synths where they cannot have connections", async () => {
    features.connections = false;
    counts = { parts: 2 };
    await open();
    fireEvent.click(flip());
    expect(screen.getByRole("dialog").textContent).not.toMatch(/shared synth/i);
    fireEvent.click(dialog().getByRole("button", { name: "Cancel" }));
    press("Change setup");
    expect(screen.getByRole("dialog").textContent).not.toMatch(/synth/i);
  });
});

describe("a change that was made, when the list cannot be read again", () => {
  it.each([
    ["fails", unread],
    ["does not end", () => new Promise<Response>(() => undefined)],
  ])("shows the switch where it now stands: %s", async (_, again) => {
    counts = { parts: 2 };
    await open();
    answers[LIST] = again;
    fireEvent.click(flip());
    fireEvent.click(dialog().getByRole("button", { name: "Switch off" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(isOn()).toBe("false");
    // The numbers of synths were read before, and still hold.
    inRow().getByText(/2 shared synths have it now/);
    expect(screen.queryByRole("alert")).toBeNull();
    fireEvent.click(flip());
    await waitFor(() => expect(isOn()).toBe("true"));
  });

  it("says that it was saved, and what the check found", async () => {
    answers[CHECK] = () => json({ status: "failed", reason: "refused" });
    await open();
    answers[LIST] = unread;
    press("Change setup");
    fireEvent.change(dialog().getByLabelText("Address"), {
      target: { value: "https://stock.example/mcp" },
    });
    fireEvent.click(dialog().getByRole("button", { name: "Save and check" }));
    await inRow().findByText(/^Saved\. The connection was refused\./);
    inRow().getByText("stock.example", { exact: true });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("takes a removed entry off the list", async () => {
    servers = { parts: entry(), stock: entry() };
    await open();
    answers[LIST] = unread;
    press("Change setup");
    fireEvent.click(
      dialog().getByRole("button", { name: "Remove this connection" }),
    );
    fireEvent.click(dialog().getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
    inRow("stock");
  });
});

describe("a refusal in a row", () => {
  describe.each([false, true])(
    "when the change was saved all the same, Chinese %s",
    (zh) => {
      const say = (en: string, cn: string) => (zh ? cn : en);
      const product = (zh ? zhCN : enUS).pages.appName;
      const said = say(
        `Your change was saved, but it may not be in effect yet. Ask your service provider to restart ${product} before you rely on it.`,
        `更改已保存，但可能尚未生效。请联系 服务提供方 重启 ${product}。在此之前，请不要依赖此项更改。`,
      );
      const openSetup = () =>
        fireEvent.click(
          inRow().getByRole("button", {
            name: say("Change setup: parts", "更改设置：parts"),
          }),
        );
      const press = (en: string, cn: string) =>
        fireEvent.click(dialog().getByRole("button", { name: say(en, cn) }));
      const addButton = () =>
        screen.getByRole("button", { name: say("Add connection", "添加连接") });
      /** Makes the change and then says that not all of it took effect. */
      const savedBut = (key: string, change: () => void) => {
        answers[key] = () => {
          change();
          return new Response(
            JSON.stringify({ detail: "DeerFlow words from the server" }),
            { status: 500, headers: { "X-MCP-Config-Saved": "true" } },
          );
        };
      };
      const closed = () =>
        waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      const save = () => {
        openSetup();
        fireEvent.change(dialog().getByLabelText(say("Address", "地址")), {
          target: { value: "https://stock.example/mcp" },
        });
        press("Save and check", "保存并检查");
      };
      const removeParts = () => {
        openSetup();
        press("Remove this connection", "移除此连接");
        press("Delete", "删除");
      };

      it("says so in the row after a switch", async () => {
        savedBut(SWITCH, () => {
          servers = { parts: entry({ enabled: false }) };
        });
        await open(zh);
        fireEvent.click(flip());
        press("Switch off", "关闭");
        await waitFor(() => expect(isOn()).toBe("false"));
        expect(inRow().getByRole("alert").textContent).toBe(said);
      });

      it.each([
        ["read again", false, "stock.example"],
        ["not read again", true, "mcp.parts.example"],
      ])(
        "keeps it in the row after saving, with the list %s",
        async (_, lost, host) => {
          savedBut("PUT /api/mcp/config/server", () => {
            servers = { parts: entry({ url: "https://stock.example/mcp" }) };
            if (lost) answers[LIST] = unread;
          });
          await open(zh);
          save();
          await closed();
          await inRow().findByText(host, { exact: true });
          expect(inRow().getByRole("alert").textContent).toBe(said);
          expect(toast.error).not.toHaveBeenCalled();
        },
      );

      it("closes the JSON editor, and keeps it in the new row", async () => {
        savedBut("POST /api/mcp/config/servers", () => {
          servers = { ...servers, stock: entry() };
        });
        await open(zh);
        fireEvent.click(addButton());
        press("Paste a JSON definition instead", "改为粘贴 JSON 定义");
        fireEvent.change(dialog().getByRole("textbox"), {
          target: {
            value: '{"stock": {"url": "https://stock.example/mcp"}}',
          },
        });
        press("Save", "保存");
        await closed();
        await waitFor(() =>
          expect(inRow("stock").getByRole("alert").textContent).toBe(said),
        );
        expect(toast.error).not.toHaveBeenCalled();
      });

      it("keeps it under the list after removing, with the focus on Add", async () => {
        servers = { parts: entry(), stock: entry() };
        savedBut("DELETE /api/mcp/config/servers/parts", () => {
          servers = { stock: entry() };
        });
        await open(zh);
        removeParts();
        await closed();
        await waitFor(() =>
          expect(screen.getAllByRole("listitem")).toHaveLength(1),
        );
        const alert = screen.getByRole("alert");
        expect(alert.textContent).toBe(said);
        expect(alert.closest("li")).toBeNull();
        await waitFor(() => expect(document.activeElement).toBe(addButton()));
        expect(toast.error).not.toHaveBeenCalled();
      });

      it("keeps it in the row where a removal cannot be read back", async () => {
        savedBut("DELETE /api/mcp/config/servers/parts", () => {
          answers[LIST] = unread;
        });
        await open(zh);
        removeParts();
        await closed();
        expect(inRow().getByRole("alert").textContent).toBe(said);
        expect(toast.error).not.toHaveBeenCalled();
      });
    },
  );

  it("leaves the form and what was typed where nothing was saved", async () => {
    answers["PUT /api/mcp/config/server"] = () =>
      json({ detail: "Internal words" }, 500);
    await open();
    press("Change setup");
    fireEvent.change(dialog().getByLabelText("Address"), {
      target: { value: "https://stock.example/mcp" },
    });
    fireEvent.click(dialog().getByRole("button", { name: "Save and check" }));
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith("Internal words"),
    );
    expect(dialog().getByLabelText<HTMLInputElement>("Address").value).toBe(
      "https://stock.example/mcp",
    );
  });

  it("does not come back once the list has shown the change", async () => {
    answers[SWITCH] = () => json({}, 500);
    await open();
    fireEvent.click(flip());
    fireEvent.click(dialog().getByRole("button", { name: "Switch off" }));
    await inRow().findByRole("alert");
    for (const enabled of [false, true]) {
      servers = { parts: entry({ enabled }) };
      await act(() => client.invalidateQueries());
      await waitFor(() => expect(isOn()).toBe(String(enabled)));
      expect(screen.queryByRole("alert")).toBeNull();
    }
  });

  it("is cleared by a new check", async () => {
    answers[SWITCH] = () => json({}, 500);
    await open();
    fireEvent.click(flip());
    fireEvent.click(dialog().getByRole("button", { name: "Switch off" }));
    await inRow().findByRole("alert");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    press("Check");
    await inRow().findByText("Connected. 3 tools.");
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("removing an entry", () => {
  it("closes its question when the entry changed meanwhile", async () => {
    await open();
    press("Change setup");
    fireEvent.click(
      dialog().getByRole("button", { name: "Remove this connection" }),
    );
    servers = { parts: entry({ description: "Shelves" }) };
    await act(() => client.invalidateQueries());
    await waitFor(() => expect(screen.getAllByRole("dialog")).toHaveLength(1));
    const form = dialog();
    form.getByText(enUS.settings.tools.connection.changed);
    expect(
      form.queryByRole("button", { name: "Remove this connection" }),
    ).toBeNull();
    await waitFor(() =>
      expect(screen.getByRole("dialog").contains(document.activeElement)).toBe(
        true,
      ),
    );
    fireEvent.click(form.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(writes()).toEqual([]);
  });

  it("goes through its setup and the question, and can be left with the form as it was", async () => {
    servers = { parts: entry(), stock: entry() };
    await open();
    press("Change setup");
    fireEvent.change(dialog().getByLabelText("Address"), {
      target: { value: "https://mcp.parts.example/v2" },
    });
    fireEvent.click(
      dialog().getByRole("button", { name: "Remove this connection" }),
    );
    dialog().getByText(
      "Remove “parts”? No chat and no synth can use it any more. If you add a connection with the same name later, each synth's owner must switch it on again.",
    );
    fireEvent.click(dialog().getByRole("button", { name: "Cancel" }));
    expect(
      dialog().getByDisplayValue("https://mcp.parts.example/v2"),
    ).toBeDefined();
    await waitFor(() =>
      expect(document.activeElement).toBe(
        dialog().getByRole("button", { name: "Remove this connection" }),
      ),
    );
    expect(writes()).toEqual([]);
    fireEvent.click(
      dialog().getByRole("button", { name: "Remove this connection" }),
    );
    fireEvent.click(dialog().getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() =>
      expect(screen.queryAllByRole("listitem")).toHaveLength(1),
    );
    expect(writes().map(({ act }) => act)).toEqual([
      "DELETE /api/mcp/config/servers/parts",
    ]);
    // The row is gone, so the focus goes to what stands after the list.
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole("button", { name: "Add connection" }),
      ),
    );
  });

  it("is also at the end of a definition that the form cannot hold", async () => {
    servers = {
      parts: entry({ headers: { "X-API-Key": "***" } }),
      local: program(),
    };
    await open();
    for (const name of ["parts", "local"]) {
      press("Change setup", name);
      const editor = within(
        screen.getByRole("dialog", { name: "Edit MCP server" }),
      );
      expect(
        after(
          editor.getByRole("textbox"),
          editor.getByRole("button", { name: "Remove this connection" }),
        ),
      ).toBe(true);
      fireEvent.click(editor.getByRole("button", { name: "Cancel" }));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    }
  });

  it("is not offered for an entry that is only being added", async () => {
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Add connection" }));
    const form = within(screen.getByRole("dialog", { name: "Add connection" }));
    expect(
      form.queryByRole("button", { name: "Remove this connection" }),
    ).toBeNull();
    fireEvent.click(
      form.getByRole("button", { name: "Paste a JSON definition instead" }),
    );
    expect(
      dialog().queryByRole("button", { name: "Remove this connection" }),
    ).toBeNull();
  });
});
