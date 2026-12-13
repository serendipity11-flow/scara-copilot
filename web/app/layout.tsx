import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "SCARA Run Copilot",
  description: "Ask questions about 500 drawing runs of a SCARA robot",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
