import { afterEach, describe, expect, rs, test } from "@rstest/core";
import { fireEvent, screen } from "@testing-library/react";
import { useState } from "react";

import { SidecarModelSelector } from "@/components/workspace/sidecar/sidecar-model-selector";
import type { Model } from "@/core/models/types";

import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

afterEach(cleanSynth);

const usual: Model = {
  id: "usual",
  name: "usual",
  model: "vendor/usual-identifier",
  display_name: "Usual model",
  default: true,
};
const quiet: Model = {
  id: "quiet",
  name: "quiet",
  model: "vendor/quiet-identifier",
  display_name: "Quiet model",
  answering: false,
};

function Harness({
  onPick,
  models = [usual, quiet],
}: {
  onPick: (name: string) => void;
  models?: Model[];
}) {
  const [open, setOpen] = useState(false);
  return (
    <SidecarModelSelector
      models={models}
      selectedModel={usual}
      open={open}
      onOpenChange={setOpen}
      onModelSelect={onPick}
    />
  );
}

describe("side panel model list", () => {
  test("shows no identifier", () => {
    renderSynth(<Harness onPick={() => undefined} />);
    fireEvent.click(screen.getByRole("button", { name: "Usual model" }));
    expect(screen.queryByText(/identifier/)).toBeNull();
  });

  test("uses the same marks", () => {
    renderSynth(<Harness onPick={() => undefined} />);
    fireEvent.click(screen.getByRole("button", { name: "Usual model" }));
    expect(screen.getByText("Usual model · Default")).toBeDefined();
    expect(screen.getByText("Quiet model · Not answering now")).toBeDefined();
  });

  test("fetches the list again when it opens", () => {
    const { client } = renderSynth(<Harness onPick={() => undefined} />);
    const invalidate = rs.spyOn(client, "invalidateQueries");
    fireEvent.click(screen.getByRole("button", { name: "Usual model" }));
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["models"] });
  });

  test("a single model carries no marks", () => {
    renderSynth(
      <Harness
        onPick={() => undefined}
        models={[{ ...usual, answering: false }]}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Usual model" }));
    expect(screen.getByRole("option").textContent).toBe("Usual model");
    expect(screen.queryByText(/Default|Not answering now/)).toBeNull();
  });

  test("hands a pick to its caller", () => {
    const pick = rs.fn();
    renderSynth(<Harness onPick={pick} />);
    fireEvent.click(screen.getByRole("button", { name: "Usual model" }));
    fireEvent.click(screen.getByText("Quiet model · Not answering now"));
    expect(pick).toHaveBeenCalledWith("quiet");
  });
});
