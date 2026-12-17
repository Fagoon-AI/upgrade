import type { Metadata, Viewport } from "next";
import "./globals.css";
import { TokenProvider } from "@/contexts/TokenContext";
import { ThemeProvider } from "@/components/theme-provider";

import { JetBrains_Mono, Sora } from "next/font/google";
import Head from "next/head";
import { ToastContainer } from "@/utils/toast";
import { SelectedModelProvider } from "@/contexts/SelectedModelContext";
import { TooltipProvider } from "@radix-ui/react-tooltip";
import QueryProvider from "@/components/providers/QueryProvider";
import AppShell from "@/components/shell/AppShell";

// Both families are downloaded when the app is built and served from the app
// itself, so nothing is fetched at run time and the desktop app works offline.
// Sora: a clean geometric sans for prose. JetBrains Mono: for data and labels.
const sans = Sora({
  subsets: ["latin"],
  variable: "--font-sans",
  display: "swap",
});

const mono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-mono",
  display: "swap",
});

export const metadata: Metadata = {
  title: "Upgrade",
  description: "Upgrade to next level",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: [
    { media: "(prefers-color-scheme: dark)", color: "#06080e" },
    { media: "(prefers-color-scheme: light)", color: "#f5f7fb" },
  ],
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" suppressHydrationWarning className={`${sans.variable} ${mono.variable}`}>
      <Head>
        <meta
          httpEquiv="Content-Security-Policy"
          content="upgrade-insecure-requests"
        />

      </Head>
      <body className="antialiased">
        <ThemeProvider attribute="class" defaultTheme="dark" enableSystem>
          <QueryProvider>
            <TokenProvider>
              <SelectedModelProvider>
                <TooltipProvider>
                  <AppShell>{children}</AppShell>
                  <ToastContainer position="top-right" />
                </TooltipProvider>
              </SelectedModelProvider>
            </TokenProvider>
          </QueryProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}
