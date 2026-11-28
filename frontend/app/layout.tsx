import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "AgenTrace",
  description: "Dependency-aware, artifact-aware time-travel debugger for AI agents",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="antialiased">{children}</body>
    </html>
  );
}
