import type { Metadata } from "next";
import { Inter, Fraunces, Spline_Sans_Mono } from "next/font/google";
import "./globals.css";
import { ApiProvider } from "@/lib/api/query";
import { AppShell } from "@/components/shell/app-shell";

const inter = Inter({ subsets: ["latin"], variable: "--font-inter", display: "swap" });
const fraunces = Fraunces({ subsets: ["latin"], variable: "--font-fraunces", display: "swap", axes: ["opsz"] });
const splineMono = Spline_Sans_Mono({ subsets: ["latin"], variable: "--font-spline", display: "swap" });

export const metadata: Metadata = {
  title: "AC · Document Intelligence",
  description: "Fund document intelligence — extraction with per-field provenance.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${inter.variable} ${fraunces.variable} ${splineMono.variable}`}>
      <body>
        <ApiProvider>
          <AppShell>{children}</AppShell>
        </ApiProvider>
      </body>
    </html>
  );
}
