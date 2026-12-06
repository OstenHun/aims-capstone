import type { Metadata } from "next";

import "./globals.css";

export const metadata: Metadata = {
  title: "AIMS Graph View Agent PoC",
  description: "Agent SSE 명령과 지식 그래프 상호작용을 검증하는 Phase 1 PoC",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="ko">
      <body>{children}</body>
    </html>
  );
}
