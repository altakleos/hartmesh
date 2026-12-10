import { describe, expect, test } from "@rstest/core";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { RememberSessionOption } from "@/components/auth/remember-session-option";
import { I18nContext } from "@/core/i18n/context";
import { zhCN } from "@/core/i18n/locales/zh-CN";

describe("RememberSessionOption", () => {
  test.each([true, false])("uses the active locale for setup=%s", (setup) => {
    const markup = renderToStaticMarkup(
      createElement(
        I18nContext.Provider,
        {
          value: {
            locale: "zh-CN",
            setLocale: () => undefined,
            t: zhCN,
          },
        },
        createElement(RememberSessionOption, {
          checked: true,
          setup,
          onCheckedChange: () => undefined,
        }),
      ),
    );

    expect(markup).toContain(setup ? "保持登录" : "在此设备上保持登录");
    expect(markup).toContain(
      setup
        ? "下次打开 HartMesh 时尽量保持当前会话，仅保存邮箱，不保存密码。"
        : "在多人共用的电脑上请勿勾选。",
    );
    expect(markup).not.toContain("Keep me signed in");
  });
});
