"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { api } from "@/lib/api";
import type { SettingsResponse } from "@/lib/types";
import { useSession } from "./SessionContext";

interface SettingsContextValue {
  data: SettingsResponse | null;
  loading: boolean;
  reload: () => Promise<SettingsResponse | null>;
  timezone: string;
}

const SettingsContext = createContext<SettingsContextValue | null>(null);

export function SettingsProvider({ children }: { children: ReactNode }) {
  const { session } = useSession();
  const [data, setData] = useState<SettingsResponse | null>(null);
  const [loading, setLoading] = useState(true);

  const reload = useCallback(async () => {
    try {
      const res = await api.get<SettingsResponse>("/api/settings");
      setData(res);
      return res;
    } catch {
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (session?.authenticated) {
      reload();
    } else if (session && !session.authenticated) {
      setData(null);
      setLoading(false);
    }
  }, [session, reload]);

  // Keep channel/quota/worker status reasonably fresh.
  useEffect(() => {
    if (!session?.authenticated) return;
    const id = window.setInterval(() => {
      if (document.visibilityState === "visible") reload();
    }, 20000);
    return () => window.clearInterval(id);
  }, [session, reload]);

  const value = useMemo(
    () => ({
      data,
      loading,
      reload,
      timezone: data?.settings.timezone || "America/Port-au-Prince",
    }),
    [data, loading, reload]
  );

  return <SettingsContext.Provider value={value}>{children}</SettingsContext.Provider>;
}

export function useSettings(): SettingsContextValue {
  const ctx = useContext(SettingsContext);
  if (!ctx) throw new Error("useSettings must be used inside SettingsProvider");
  return ctx;
}
