import "@/styles/globals.css";

import { type Metadata } from "next";

import { NativeSelectionFocus } from "@/components/native-selection-focus";
import { ThemeProvider } from "@/components/theme-provider";
import { initialAppearanceScript } from "@/core/appearance/document";
import { DEFAULT_LOCALE } from "@/core/i18n/locale";

// Route layouts supply the validated identity. A static default here would
// briefly invent branding while a configured reader is unavailable.
export const metadata: Metadata = {};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html
      lang={DEFAULT_LOCALE}
      suppressContentEditableWarning
      suppressHydrationWarning
    >
      <head>
        <link rel="stylesheet" href="/appearance.css" />
        <script
          dangerouslySetInnerHTML={{ __html: initialAppearanceScript() }}
        />
      </head>
      <body>
        <NativeSelectionFocus />
        <ThemeProvider
          attribute="class"
          defaultTheme="light"
          enableSystem
          disableTransitionOnChange
        >
          {children}
        </ThemeProvider>
      </body>
    </html>
  );
}
