"use client";

import type { ReactNode } from "react";

import { AppShell } from "./AppShell";
import { SessionProvider } from "./SessionContext";
import { SettingsProvider } from "./SettingsContext";
import { ToastProvider } from "./Toast";

export function Providers({ children }: { children: ReactNode }) {
  return (
    <ToastProvider>
      <SessionProvider>
        <SettingsProvider>
          <AppShell>{children}</AppShell>
        </SettingsProvider>
      </SessionProvider>
    </ToastProvider>
  );
}
