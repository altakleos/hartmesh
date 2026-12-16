"use client";

import { useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { useAppearance } from "@/core/appearance/context";
import { COLOURS } from "@/core/appearance/themes";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { isLocale } from "@/core/i18n/locale";

import { ThemeChooser, ThemePreview } from "./theme-chooser";

export function AppearanceSettingsPage() {
  const { t, locale, changeLocale } = useI18n();
  const { user } = useAuth();
  const { enabled, current, catalogue, choice, version, setChoice, choose } =
    useAppearance();
  const [chooserOpen, setChooserOpen] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  const category = catalogue.categories.find(
    ({ id }) => id === current.category,
  )!;
  const sameVersions =
    current.versions.light.ground === current.versions.dark.ground &&
    COLOURS.every(
      (colour) =>
        current.versions.light.colours[colour] ===
        current.versions.dark.colours[colour],
    );
  const copy = t.settings.appearance;
  const modeGroup = useId();
  const language = useId();

  return (
    <section className="space-y-5">
      {enabled && (
        <section className="space-y-2">
          <h3 className="text-sm font-semibold">{copy.namedTheme}</h3>
          <div
            data-theme-part="card"
            className="space-y-2 rounded-xl border p-2"
          >
            <ThemePreview theme={current} version={version} large />
            <div className="flex flex-wrap items-center justify-between gap-2 px-1">
              <div className="min-w-0">
                <bdi className="block font-semibold [overflow-wrap:anywhere]">
                  {current.name[locale]}
                </bdi>
                <p className="text-muted-foreground text-sm [overflow-wrap:anywhere]">
                  {current.default
                    ? copy.defaultCategory(category.name[locale])
                    : category.name[locale]}
                </p>
              </div>
              <Button
                ref={opener}
                variant="outline"
                onClick={() => setChooserOpen(true)}
              >
                {copy.chooseTheme}
              </Button>
            </div>
          </div>
          {chooserOpen && choose && (
            <ThemeChooser
              catalogue={catalogue}
              current={current}
              version={version}
              choose={(id) => choose(id, user?.id)}
              onClose={() => setChooserOpen(false)}
              opener={opener}
            />
          )}
        </section>
      )}
      <fieldset className="min-w-0">
        <legend className="mb-1.5 text-sm font-semibold">
          {copy.themeTitle}
        </legend>
        <div
          data-theme-choices=""
          data-theme-part="card"
          className="rounded-xl border px-2 py-1"
        >
          {(["system", "light", "dark"] as const).map((mode) => (
            <label
              key={mode}
              className="hover:bg-muted flex items-center gap-1 rounded-md text-sm font-medium"
            >
              <input
                type="radio"
                name={modeGroup}
                value={mode}
                checked={choice === mode}
                onChange={() => setChoice(mode)}
              />
              {copy[mode]}
            </label>
          ))}
        </div>
        {enabled && sameVersions && (
          <p className="text-muted-foreground mt-2 text-sm">
            {copy.sameVersions}
          </p>
        )}
      </fieldset>
      <div className="space-y-1.5">
        <label htmlFor={language} className="block text-sm font-semibold">
          {copy.languageTitle}
        </label>
        <select
          data-theme-part="field"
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
      <p className="text-muted-foreground text-sm">
        {enabled ? copy.syncHint : copy.browserHint}
      </p>
    </section>
  );
}
