import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./globals.css";

export const metadata: Metadata = {
  title: "Governed RAG",
  description: "A Governance-Aware Retrieval-Augmented Generation Framework for Secure and Trustworthy Enterprise Knowledge Management.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return <html lang="en"><body>{children}</body></html>;
}