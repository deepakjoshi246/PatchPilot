import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "PatchPilot — Fix the bug. Prove the fix.",
  description:
    "An evidence-driven AI software repair workbench. Review a minimal patch, run isolated tests, and inspect the evidence behind every repair.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
