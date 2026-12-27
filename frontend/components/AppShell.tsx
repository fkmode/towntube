"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import {
  IconCalendar,
  IconDashboard,
  IconLibrary,
  IconList,
  IconLogout,
  IconMenu,
  IconPlus,
  IconSettings,
  IconYoutube,
} from "./Icons";
import { LoginScreen } from "./LoginScreen";
import { useSession } from "./SessionContext";
import { useSettings } from "./SettingsContext";

const NAV = [
  { href: "/", label: "Tableau de bord", short: "Accueil", icon: IconDashboard },
  { href: "/calendar", label: "Calendrier", short: "Calendrier", icon: IconCalendar },
  { href: "/library", label: "Bibliothèque", short: "Bibliothèque", icon: IconLibrary },
  { href: "/new", label: "Nouvelle publication", short: "Nouveau", icon: IconPlus, accent: true },
  { href: "/publications", label: "Publications", short: "Publications", icon: IconList },
  { href: "/settings", label: "Paramètres", short: "Réglages", icon: IconSettings },
];

function isActive(pathname: string, href: string): boolean {
  if (href === "/") return pathname === "/";
  return pathname === href || pathname.startsWith(href + "/");
}

function BrandMark() {
  return (
    <span className="brand-mark" aria-hidden="true">
      <svg viewBox="0 0 24 24" fill="currentColor">
        <path d="M8 5.5v13l11-6.5z" />
      </svg>
    </span>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname() || "/";
  const { session, loading, refreshSession, logout } = useSession();
  const { data } = useSettings();

  if (loading) {
    return (
      <div className="loading-screen">
        <span className="spinner lg" />
        <span>Chargement de TownTube…</span>
      </div>
    );
  }

  if (!session) {
    return (
      <div className="login-screen">
        <div className="login-card">
          <div className="login-logo">
            <BrandMark />
            <div className="brand-text">
              <span className="brand-name">TownTube</span>
              <span className="brand-sub">Publication YouTube</span>
            </div>
          </div>
          <h1>Serveur injoignable</h1>
          <p>Impossible de joindre le backend. Vérifiez que l&apos;API FastAPI est démarrée, puis réessayez.</p>
          <button type="button" className="btn btn-primary btn-block" onClick={() => refreshSession()}>
            Réessayer
          </button>
        </div>
      </div>
    );
  }

  if (session.auth_required && !session.authenticated) {
    return <LoginScreen />;
  }

  const simulation = session.simulation_mode;
  const channel = data?.channel ?? null;
  const workerAlive = data?.worker_alive ?? false;
  const current = NAV.find((n) => isActive(pathname, n.href));
  const pageTitle = current ? current.label : "TownTube";
  const exactMatch = NAV.filter((n) => isActive(pathname, n.href));

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="sidebar-brand">
          <BrandMark />
          <div className="brand-text">
            <span className="brand-name">{session.app_name || "TownTube"}</span>
            <span className="brand-sub">Studio YouTube</span>
          </div>
        </div>
        <nav className="sidebar-nav" aria-label="Navigation principale">
          <div className="nav-section-label">Espace de travail</div>
          {NAV.map((item) => {
            const Icon = item.icon;
            return (
              <Link key={item.href} href={item.href} className={`nav-link${isActive(pathname, item.href) ? " active" : ""}`}>
                <Icon />
                <span>{item.label}</span>
              </Link>
            );
          })}
        </nav>
        <div className="sidebar-foot">
          {channel ? (
            <Link href="/settings" className="side-channel" style={{ textDecoration: "none", color: "inherit" }}>
              {channel.thumbnail_url ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img className="side-channel-avatar" src={channel.thumbnail_url} alt="" referrerPolicy="no-referrer" />
              ) : (
                <span className="side-channel-avatar">{(channel.title || "?").slice(0, 1).toUpperCase()}</span>
              )}
              <span className="side-channel-info">
                <span className="side-channel-name" style={{ display: "block" }}>
                  {channel.title}
                </span>
                <span className="side-channel-status">
                  <span className={`dot ${channel.status === "connected" ? "ok" : "bad"}`} />
                  {channel.status === "connected" ? (channel.is_simulation ? "Simulation" : "Connectée") : "À reconnecter"}
                </span>
              </span>
            </Link>
          ) : (
            <Link href="/settings" className="btn btn-sm btn-block" style={{ textDecoration: "none" }}>
              <IconYoutube />
              Connecter YouTube
            </Link>
          )}
          <div className="row between small muted" style={{ padding: "2px 4px 0" }}>
            <span className="row" style={{ gap: 6 }}>
              <span className={`dot ${workerAlive ? "ok" : "bad"}`} />
              {workerAlive ? "Worker actif" : "Worker arrêté"}
            </span>
            {session.auth_required ? (
              <button type="button" className="icon-btn" title="Se déconnecter" aria-label="Se déconnecter" onClick={() => logout()}>
                <IconLogout />
              </button>
            ) : null}
          </div>
        </div>
      </aside>

      <div className="main-area">
        {simulation ? (
          <div className="banner-sim" role="status">
            <strong>Mode simulation actif</strong> — aucune requête réelle vers YouTube n&apos;est envoyée. Les vidéos sont factices.
          </div>
        ) : null}
        <header className="topbar">
          <div className="topbar-left">
            <div className="topbar-mobile-brand">
              <BrandMark />
              <span>{session.app_name || "TownTube"}</span>
            </div>
            <div className="topbar-title">{pageTitle}</div>
          </div>
          <div className="topbar-right">
            <span className={`pill ${workerAlive ? "pill-ok" : "pill-danger"}`} title="État du worker d'envoi">
              <span className="dot" />
              {workerAlive ? "Worker actif" : "Worker arrêté"}
            </span>
            {simulation ? <span className="pill pill-sim">Simulation</span> : null}
            <Link href="/new" className="btn btn-primary btn-sm">
              <IconPlus />
              Nouvelle publication
            </Link>
          </div>
        </header>
        <main className="content">{children}</main>
      </div>

      <nav className="mobile-nav" aria-label="Navigation mobile">
        {NAV.map((item) => {
          const Icon = item.icon;
          const active = isActive(pathname, item.href);
          return (
            <Link
              key={item.href}
              href={item.href}
              className={`${active ? "active" : ""}${item.accent ? " mobile-new" : ""}`}
            >
              <Icon />
              <span>{item.short}</span>
            </Link>
          );
        })}
      </nav>
      {exactMatch.length === 0 && pathname !== "/login" ? <span className="sr-only"><IconMenu /></span> : null}
    </div>
  );
}
