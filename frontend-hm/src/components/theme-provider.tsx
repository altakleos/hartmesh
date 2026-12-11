"use client";

import { usePathname } from "next/navigation";
import { ThemeProvider as NextThemesProvider } from "next-themes";

import { NamedThemeProvider } from "@/core/appearance/context";
import { initialAppearanceScript } from "@/core/appearance/document";
import { themeCatalogue } from "@/core/appearance/themes";

export function ThemeProvider({
  children,
  ...props
}: React.ComponentProps<typeof NextThemesProvider>) {
  const pathname = usePathname();
  if (themeCatalogue.themes.length > 1) {
    return (
      <>
        <script
          nonce={props.nonce}
          dangerouslySetInnerHTML={{
            __html: initialAppearanceScript(
              themeCatalogue,
              props.storageKey ?? "theme",
            ),
          }}
        />
        <NextThemesProvider
          {...props}
          attribute="data-theme-version"
          enableColorScheme={false}
          forcedTheme={pathname === "/" ? "dark" : undefined}
        >
          <NamedThemeProvider>{children}</NamedThemeProvider>
        </NextThemesProvider>
      </>
    );
  }
  return (
    <NextThemesProvider
      {...props}
      forcedTheme={pathname === "/" ? "dark" : undefined}
    >
      {children}
    </NextThemesProvider>
  );
}
