import type { Metadata } from "next";
import "@fontsource-variable/noto-sans-kr";
import "./globals.css";

export const metadata: Metadata = {
  title: "AIMS · AOLDA 지식 탐색",
  description: "질문에서 답변과 인용 근거까지 이어지는 AOLDA 지식 탐색.",
  icons: { icon: "/icon.svg" },
};

export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="ko"><body>{children}</body></html>;
}
