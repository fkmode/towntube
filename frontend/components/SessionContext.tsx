"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { api, UNAUTHORIZED_EVENT } from "@/lib/api";
import type { SessionInfo } from "@/lib/types";

interface SessionContextValue {
  session: SessionInfo | null;
  loading: boolean;
  refreshSession: () => Promise<SessionInfo | null>;
  login: (password: string) => Promise<void>;
  logout: () => Promise<void>;
  markUnauthenticated: () => void;
}

const SessionContext = createContext<SessionContextValue | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<SessionInfo | null>(null);
  const [loading, setLoading] = useState(true);

  const refreshSession = useCallback(async () => {
    try {
      const info = await api.get<SessionInfo>("/api/auth/session");
      setSession(info);
      return info;
    } catch {
      setSession(null);
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refreshSession();
  }, [refreshSession]);

  useEffect(() => {
    const onUnauthorized = () => {
      setSession((prev) => (prev ? { ...prev, authenticated: false } : prev));
    };
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, []);

  const login = useCallback(
    async (password: string) => {
      await api.post("/api/auth/login", { password });
      await refreshSession();
    },
    [refreshSession]
  );

  const logout = useCallback(async () => {
    try {
      await api.post("/api/auth/logout");
    } finally {
      await refreshSession();
    }
  }, [refreshSession]);

  const markUnauthenticated = useCallback(() => {
    setSession((prev) => (prev ? { ...prev, authenticated: false } : prev));
  }, []);

  const value = useMemo(
    () => ({ session, loading, refreshSession, login, logout, markUnauthenticated }),
    [session, loading, refreshSession, login, logout, markUnauthenticated]
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionContextValue {
  const ctx = useContext(SessionContext);
  if (!ctx) throw new Error("useSession must be used inside SessionProvider");
  return ctx;
}
