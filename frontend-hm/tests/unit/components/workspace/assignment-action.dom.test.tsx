import { afterEach, expect, test, rs } from "@rstest/core";
import { act, fireEvent, screen } from "@testing-library/react";

import { AssignmentAction } from "@/components/workspace/instances/assignment-action";

import { workRecord } from "../../../fixtures/agent-work";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";

afterEach(cleanSynth);
for (const locale of ["en-US", "zh-CN"] as const) {
  for (const recorded of [true, false]) {
    test(`brief confirmation in ${locale} with recorded date ${recorded}`, async () => {
      const date = new Date(2026, 2, 3, 12);
      const submit = rs.fn();
      const record = {
        ...workRecord(),
        brief_changed_at: recorded ? date.toISOString() : null,
        updated_at: "2025-06-14T12:00:00Z",
      };
      await act(async () => {
        renderSynth(
          <AssignmentAction
            action="reconcile_mandate"
            name="River"
            record={record}
            disabled={false}
            submit={submit}
          />,
          locale,
        );
      });
      fireEvent.click(await screen.findByRole("button"));
      const start =
        locale === "en-US"
          ? recorded
            ? "River's instructions changed on Mar 3."
            : "River's instructions changed after this assignment was saved."
          : recorded
            ? "River 的职责说明于 3月3日 发生了变化。"
            : "此任务保存后，River 的职责说明发生了变化。";
      const rest =
        locale === "en-US"
          ? " Read the assignment again. If it still fits the new instructions, confirm it; if not, edit or withdraw it."
          : "请重新阅读此任务。如果它仍然适用于新的职责说明，请确认；否则，请编辑或撤回此任务。";
      expect(screen.getByText(start + rest)).toBeTruthy();
      const send = screen
        .getByRole("dialog")
        .querySelector("button[type=submit]")!;
      fireEvent.click(send);
      expect(screen.getByRole("alert")).toBeTruthy();
      expect(submit).not.toHaveBeenCalled();
      fireEvent.change(screen.getByRole("textbox"), {
        target: { value: "Still useful" },
      });
      fireEvent.click(send);
      expect(submit).toHaveBeenCalledWith(record, "Still useful");
    });
  }
}
