import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Referral Verify | Synthetic review workspace",
  description: "A synthetic-data research prototype for referral packet documentation review.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return <html lang="en"><body>{children}</body></html>;
}
