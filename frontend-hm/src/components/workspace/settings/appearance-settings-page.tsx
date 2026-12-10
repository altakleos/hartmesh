"use client";

import { useTheme } from "next-themes";
import { useId } from "react";

import { useI18n } from "@/core/i18n/hooks";
import { isLocale } from "@/core/i18n/locale";

export function AppearanceSettingsPage() {
  const { t, locale, changeLocale } = useI18n();
  const { theme, setTheme } = useTheme();
  const copy = t.settings.appearance;
  const choice = useId();
  const language = useId();

  return (
    <section className="space-y-5">
      <fieldset className="min-w-0">
        <legend className="mb-1.5 text-sm font-semibold">
          {copy.themeTitle}
        </legend>
        <div className="rounded-xl border px-2 py-1">
          {(["system", "light", "dark"] as const).map((mode) => (
            <label
              key={mode}
              className="hover:bg-muted flex items-center gap-1 rounded-md text-sm font-medium"
            >
              <input
                type="radio"
                name={choice}
                value={mode}
                checked={(theme ?? "light") === mode}
                onChange={() => setTheme(mode)}
              />
              {copy[mode]}
            </label>
          ))}
        </div>
      </fieldset>
      <div className="space-y-1.5">
        <label htmlFor={language} className="block text-sm font-semibold">
          {copy.languageTitle}
        </label>
        <select
          id={language}
          className="control-target border-control bg-surface w-full rounded-lg border px-3 text-sm"
          value={locale}
          onChange={(event) => {
            const value = event.target.value;
            if (isLocale(value)) changeLocale(value);
          }}
        >
          <option value="en-US">English</option>
          <option value="zh-CN">中文</option>
        </select>
      </div>
      <p className="text-muted-foreground text-sm">{copy.browserHint}</p>
    </section>
  );
}
