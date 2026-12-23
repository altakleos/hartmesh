"use client";

import { useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { useAppearance } from "@/core/appearance/context";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { isLocale } from "@/core/i18n/locale";
import { useTokenCountsOffered } from "@/core/models/token-counts";
import { useLocalSettings } from "@/core/settings";

import { ThemeChooser, ThemePreview } from "./theme-chooser";

export function AppearanceSettingsPage() {
  const { t, locale, changeLocale } = useI18n();
  const { user } = useAuth();
  const {
    enabled,
    current,
    catalogue,
    choice,
    version,
    setChoice,
    choose,
    missing,
    desired,
    darkOnly,
  } = useAppearance();
  const [chooserOpen, setChooserOpen] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  const lang = locale === "zh-CN" ? "zh" : "en";
  const category = catalogue?.categories.find(
    ({ id }) => id === current?.category,
  );
  const copy = t.settings.appearance;
  const modeGroup = useId();
  const language = useId();
  const tokenCounts = useId();
  const tokenCountsHint = useId();
  const tokenCountsOffered = useTokenCountsOffered();
  const [{ tokenUsage }, setLocalSettings] = useLocalSettings();

  return (
    <section className="space-y-5">
      {enabled && catalogue && (
        <section className="space-y-2">
          <h3 className="text-sm font-semibold">{copy.namedTheme}</h3>
          <div
            data-theme-part="card"
            className="space-y-2 rounded-xl border p-2"
          >
            <ThemePreview
              theme={current ?? undefined}
              version={version}
              large
            />
            <div className="flex flex-wrap items-center justify-between gap-2 px-1">
              <div className="min-w-0">
                <bdi className="block font-semibold [overflow-wrap:anywhere]">
                  {current?.name[lang] ?? copy.standard}
                </bdi>
                <p className="text-muted-foreground text-sm [overflow-wrap:anywhere]">
                  {current?.id === catalogue.default && category
                    ? copy.defaultCategory(category.name[lang])
                    : category?.name[lang]}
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
          {missing && <p role="status">{copy.notOffered}</p>}
          {chooserOpen && choose && (
            <ThemeChooser
              key={JSON.stringify(catalogue)}
              catalogue={catalogue}
              missing={missing}
              desired={desired}
              current={current ?? null}
              version={version}
              choose={(record, id, wasMissing) =>
                choose(record, user?.id, id, wasMissing)
              }
              onClose={() => setChooserOpen(false)}
              opener={opener}
            />
          )}
        </section>
      )}
      {darkOnly && current ? (
        enabled ? (
          <p>{copy.darkExplanation(current.name[lang])}</p>
        ) : (
          <p>{copy.darkOnly}</p>
        )
      ) : (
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
        </fieldset>
      )}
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
      {/* Last, so that its arrival with the answer moves nothing. */}
      {tokenCountsOffered && (
        <div className="space-y-2 border-t pt-4">
          <div className="flex items-center gap-3">
            <label
              htmlFor={tokenCounts}
              className="min-w-0 flex-1 text-sm font-semibold [overflow-wrap:anywhere]"
            >
              {copy.tokenCounts}
            </label>
            <Switch
              id={tokenCounts}
              aria-describedby={tokenCountsHint}
              checked={tokenUsage.inlineMode !== "off"}
              onCheckedChange={(shown) =>
                setLocalSettings("tokenUsage", {
                  inlineMode: shown ? "per_turn" : "off",
                })
              }
            />
          </div>
          <p id={tokenCountsHint} className="text-muted-foreground text-sm">
            {t.settings.notification.browserHint}
          </p>
        </div>
      )}
    </section>
  );
}
