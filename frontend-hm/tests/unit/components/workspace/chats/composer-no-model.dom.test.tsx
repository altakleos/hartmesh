import { afterEach, describe, expect, test } from "@rstest/core";
import { screen } from "@testing-library/react";

import { ComposerStatus } from "@/components/workspace/chats/composer-status";
import { enUS } from "@/core/i18n/locales/en-US";
import { isNoModelRefusal } from "@/core/models/refusal";
import {
  classifyComposerSendFailure,
  getStreamErrorToastMessage,
} from "@/core/threads/hooks";

import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

afterEach(cleanSynth);

const body = {
  detail: { code: "no_model", message: "Words the page never shows" },
};

describe("no model refusal", () => {
  test("recognised by its body code", () => {
    expect(isNoModelRefusal({ status: 409, ...body })).toBe(true);
    expect(
      isNoModelRefusal(new Error(`HTTP 409: ${JSON.stringify(body)}`)),
    ).toBe(true);
  });

  test("never matches the refusal's text", () => {
    expect(
      isNoModelRefusal({
        status: 409,
        detail: { code: "other", message: "no_model" },
      }),
    ).toBe(false);
    expect(isNoModelRefusal(new Error("no_model"))).toBe(false);
    expect(isNoModelRefusal({ status: 503, ...body })).toBe(false);
  });

  test("classifies a send refused for no model", () => {
    expect(classifyComposerSendFailure({ status: 409, ...body })).toBe(
      "no-model",
    );
  });

  test("a toast for the refusal says the product's sentence", () => {
    expect(getStreamErrorToastMessage({ status: 409, ...body }, enUS)).toBe(
      "No AI model is set up here yet. Ask an administrator.",
    );
  });

  test("the composer's failure block leaves the refusal to the composer's place", () => {
    renderSynth(
      <ComposerStatus
        failure="no-model"
        violations={[]}
        newChatHref="/workspace/chats/new"
        dismissFiles={() => undefined}
        retry={() => undefined}
      />,
    );
    expect(screen.queryByTestId("composer-status")).toBeNull();
  });
});
