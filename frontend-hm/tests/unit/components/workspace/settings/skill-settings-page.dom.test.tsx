import { afterEach, describe, expect, it, rs } from "@rstest/core";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";

import { SkillSettingsPage } from "@/components/workspace/settings/skill-settings-page";
import { enUS } from "@/core/i18n/locales/en-US";
import { SkillRequestError } from "@/core/skills/api";

const state = rs.hoisted(() => ({
  owner: "owner-a",
  role: "user",
  delegated: true,
  staticMode: false,
  enabled: true,
  toggleError: null as Error | null,
  toggle: rs.fn(),
  upload: rs.fn(),
  success: rs.fn(),
  error: rs.fn(),
}));
rs.mock("sonner", () => ({
  toast: { success: state.success, error: state.error },
}));
rs.mock("next/navigation", () => ({ useRouter: () => ({ push: rs.fn() }) }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: state.owner ? { id: state.owner, system_role: state.role } : null,
  }),
}));
rs.mock("@/core/features/hooks", () => ({
  useCustomerAdministration: () => ({ localSkillManagement: state.delegated }),
  useBranding: () => ({}),
}));
rs.mock("@/core/i18n/hooks", () => ({ useI18n: () => ({ t: enUS }) }));
rs.mock("@/core/skills/hooks", () => ({
  useSkills: () => ({
    skills: [{ name: "bundled", category: "public", enabled: state.enabled }],
    isLoading: false,
    error: null,
  }),
  useEnableSkill: () => ({ mutate: state.toggle, error: state.toggleError }),
  useUploadSkillArchive: () => ({
    mutateAsync: state.upload,
    isPending: false,
  }),
}));
rs.mock("@/components/workspace/settings/skill-clone-dialog", () => ({
  SkillCloneDialog: () => null,
}));
rs.mock("@/env", () => ({
  env: {
    get NEXT_PUBLIC_STATIC_WEBSITE_ONLY() {
      return String(state.staticMode);
    },
  },
}));

afterEach(() => {
  cleanup();
  state.owner = "owner-a";
  state.role = "user";
  state.staticMode = false;
  state.delegated = true;
  state.enabled = true;
  state.toggleError = null;
  state.toggle.mockReset();
  state.upload.mockReset();
  state.success.mockReset();
  state.error.mockReset();
});

describe("bundled skills", () => {
  it("lets an admin switch a deployment-wide skill in either direction without private delegation", () => {
    state.role = "admin";
    state.delegated = false;
    const view = render(<SkillSettingsPage />);
    expect(view.getByText(/everyone in this deployment/i)).toBeTruthy();
    for (const enabled of [true, false]) {
      state.enabled = enabled;
      view.rerender(<SkillSettingsPage />);
      const toggle = view.getByRole("switch", {
        name: "bundled (Bundled public skill)",
      });
      expect(toggle.getAttribute("aria-checked")).toBe(String(enabled));
      fireEvent.click(toggle);
      expect(state.toggle).toHaveBeenLastCalledWith({
        skillName: "bundled",
        enabled: !enabled,
        scope: "public",
      });
    }
  });

  it.each([
    ["member", "user", false],
    ["", "admin", false],
    ["default", "admin", false],
    ["static-website-user", "admin", true],
    ["static-website-user", "admin", false],
  ] as const)("shows read-only status for %s", (id, role, staticMode) => {
    state.owner = id;
    state.role = role;
    state.staticMode = staticMode;
    const view = render(<SkillSettingsPage />);
    const toggle = view.getByRole("switch", {
      name: "bundled (Bundled public skill)",
    }) as HTMLButtonElement;
    expect(toggle.disabled).toBe(true);
    expect(toggle.getAttribute("aria-checked")).toBe("true");
    fireEvent.click(toggle);
    expect(state.toggle).not.toHaveBeenCalled();
  });

  it("keeps the server status visible when a switch fails", () => {
    state.role = "admin";
    state.toggleError = new Error("The skill could not be updated.");
    const view = render(<SkillSettingsPage />);
    expect(view.getByRole("alert").textContent).toBe(state.toggleError.message);
    expect(view.getByRole("switch").getAttribute("aria-checked")).toBe("true");
  });
});

describe("private archive upload lifetime", () => {
  for (const outcome of ["success", "scanner-error"] as const) {
    it(`retires the previous owner's ${outcome} after an account switch`, async () => {
      let resolve: ((value: unknown) => void) | undefined;
      let reject: ((error: unknown) => void) | undefined;
      state.upload.mockImplementation(
        () =>
          new Promise((done, fail) => {
            resolve = done;
            reject = fail;
          }),
      );
      const view = render(<SkillSettingsPage />);
      const input =
        view.container.querySelector<HTMLInputElement>('input[type="file"]');
      expect(input).not.toBeNull();
      fireEvent.change(input!, {
        target: { files: [new File(["archive"], "private.skill")] },
      });
      await waitFor(() => expect(state.upload).toHaveBeenCalled());
      state.owner = "owner-b";
      view.rerender(<SkillSettingsPage />);
      if (outcome === "success")
        resolve?.({ success: true, message: "Owner A private result" });
      else
        reject?.(
          new SkillRequestError(400, "Owner A scanner finding", {
            findings: [
              {
                rule_id: "fixture",
                severity: "HIGH",
                file: "private/SKILL.md",
                line: 1,
                message: "Owner A finding",
                remediation: null,
              },
            ],
          }),
        );
      await new Promise((done) => setTimeout(done, 0));
      expect(state.success).not.toHaveBeenCalled();
      expect(state.error).not.toHaveBeenCalled();
    });
  }
});
