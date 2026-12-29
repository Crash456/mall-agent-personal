import type { Metadata } from "next";

import "./globals.css";

export const metadata: Metadata = {
  title: "AgentOS · 电商智能助理",
  description: "三阶段电商 Agent 产品演示",
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  // Translation extensions can add attributes to <html> before React hydrates.
  return (
    <html lang="zh-CN" suppressHydrationWarning>
      <body>{children}</body>
    </html>
  );
}
