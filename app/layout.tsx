import type { Metadata } from "next";
import localFont from "next/font/local";
import type { ReactNode } from "react";
import { academicTitle } from "./provenance-mark";
import "./globals.css";
import "./workbench.css";

const serif = localFont({src: "./fonts/source-serif.woff2", weight: "400 700", variable: "--font-serif", display: "swap"});
const sans = localFont({src: "./fonts/plex-sans.woff2", weight: "400 600", variable: "--font-sans", display: "swap"});
const mono = localFont({src: "./fonts/plex-mono.woff2", weight: "400", variable: "--font-mono", display: "swap", preload: false});

export const metadata: Metadata = {
  title: "Governed RAG",
  description: academicTitle,
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return <html lang="en" className={serif.variable + " " + sans.variable + " " + mono.variable}>
    <body>{children}</body>
  </html>;
}
