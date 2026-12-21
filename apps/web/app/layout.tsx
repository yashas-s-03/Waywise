import type { ReactNode } from "react";

import { getTileAttribution } from "@/lib/map/tile-config";

import "./globals.css";

export const metadata = {
  title: "Waywise",
  description: "Share a route plan and let a guest accept or decline changes.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  const attribution = getTileAttribution();
  return (
    <html lang="en">
      <body className="flex min-h-screen flex-col">
        <div className="flex-1">{children}</div>
        <footer
          data-testid="map-attribution"
          className="border-t border-slate-200 bg-white px-4 py-4 text-center text-sm text-slate-600"
        >
          {attribution}
        </footer>
      </body>
    </html>
  );
}
