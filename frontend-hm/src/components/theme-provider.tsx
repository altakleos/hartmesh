"use client";

import { usePathname } from "next/navigation";
import { ThemeProvider as NextThemesProvider } from "next-themes";

import { NamedThemeProvider } from "@/core/appearance/context";

export function ThemeProvider({
  children,
  ...props
}: React.ComponentProps<typeof NextThemesProvider>) {
  const pathname = usePathname();
  return (
    <NextThemesProvider
      {...props}
      attribute="data-theme-version"
      enableColorScheme={false}
      forcedTheme={pathname === "/" ? "dark" : undefined}
    >
      <NamedThemeProvider>{children}</NamedThemeProvider>
    </NextThemesProvider>
  );
}
