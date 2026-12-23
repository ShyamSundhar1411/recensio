import type { Metadata } from "next";
import type { ReactNode } from "react";
import { Suspense } from "react";
import { Shell } from "@/components/shell";
import { Providers } from "@/lib/state";
import "./globals.css";

export const metadata: Metadata = { title: "Recensio Studio", robots: { index: false } };

const themeScript = `try{var t=localStorage.getItem("studio.theme");if(t==="dark"||(!t&&matchMedia("(prefers-color-scheme: dark)").matches))document.documentElement.classList.add("dark")}catch(e){}`;

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body>
        <Providers>
          <Suspense>
            <Shell>{children}</Shell>
          </Suspense>
        </Providers>
      </body>
    </html>
  );
}
