"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { errorMessage } from "@/lib/api";
import { IconLock } from "./Icons";
import { useSession } from "./SessionContext";

export function LoginScreen() {
  const { login, session } = useSession();
  const router = useRouter();
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (!password || busy) return;
    setBusy(true);
    setError(null);
    try {
      await login(password);
      router.replace("/");
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-screen">
      <form className="login-card" onSubmit={onSubmit}>
        <div className="login-logo">
          <span className="brand-mark" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="currentColor">
              <path d="M8 5.5v13l11-6.5z" />
            </svg>
          </span>
          <div className="brand-text">
            <span className="brand-name">{session?.app_name || "TownTube"}</span>
            <span className="brand-sub">Publication YouTube</span>
          </div>
        </div>
        <div>
          <h1>Connexion</h1>
          <p>Entrez le mot de passe administrateur défini dans le fichier .env du serveur.</p>
        </div>
        <div className="field">
          <label className="label" htmlFor="admin-password">
            Mot de passe
          </label>
          <input
            id="admin-password"
            className="input"
            type="password"
            autoFocus
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="••••••••"
          />
        </div>
        {error ? (
          <div className="alert alert-error" role="alert">
            <IconLock />
            <div className="alert-body">{error}</div>
          </div>
        ) : null}
        <button type="submit" className="btn btn-primary btn-lg btn-block" disabled={busy || !password}>
          {busy ? <span className="spinner" /> : null}
          {busy ? "Connexion…" : "Se connecter"}
        </button>
      </form>
    </div>
  );
}
