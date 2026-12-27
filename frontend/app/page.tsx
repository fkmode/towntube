"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import {
  IconAlert,
  IconCalendar,
  IconCheck,
  IconClock,
  IconPlus,
  IconYoutube,
} from "@/components/Icons";
import { ProgressBar } from "@/components/ProgressBar";
import { PublicationRow } from "@/components/PublicationRow";
import { useSession } from "@/components/SessionContext";
import { useSettings } from "@/components/SettingsContext";
import { api, errorMessage } from "@/lib/api";
import { formatDateTime, relativeTime } from "@/lib/format";
import type { DashboardResponse, ListResponse, Publication } from "@/lib/types";

export default function DashboardPage() {
  const { session } = useSession();
  const { timezone, reload: reloadSettings } = useSettings();
  const [data, setData] = useState<DashboardResponse | null>(null);
  const [scheduled, setScheduled] = useState<Publication[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);

  const load = useCallback(async () => {
    try {
      const [dash, sched] = await Promise.all([
        api.get<DashboardResponse>("/api/dashboard"),
        api.get<ListResponse<Publication>>("/api/publications?status=SCHEDULED&limit=200"),
      ]);
      setData(dash);
      setScheduled(sched.items);
      setError(null);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    if (!session?.authenticated) return;
    load();
    const id = window.setInterval(() => {
      if (document.visibilityState === "visible") load();
    }, 4500);
    return () => window.clearInterval(id);
  }, [session?.authenticated, load]);

  const upcoming = useMemo(() => {
    const list = [...scheduled].filter((p) => p.publish_at);
    list.sort((a, b) => (a.publish_at || "").localeCompare(b.publish_at || ""));
    return list.slice(0, 5);
  }, [scheduled]);

  function replacePub(updated: Publication) {
    setData((prev) =>
      prev ? { ...prev, recent: prev.recent.map((p) => (p.id === updated.id ? updated : p)) } : prev
    );
    setScheduled((prev) => {
      const exists = prev.some((p) => p.id === updated.id);
      if (updated.status === "SCHEDULED") {
        return exists ? prev.map((p) => (p.id === updated.id ? updated : p)) : [...prev, updated];
      }
      return prev.filter((p) => p.id !== updated.id);
    });
    load();
    reloadSettings();
  }

  function removePub(id: string) {
    setData((prev) => (prev ? { ...prev, recent: prev.recent.filter((p) => p.id !== id) } : prev));
    setScheduled((prev) => prev.filter((p) => p.id !== id));
    load();
  }

  if (!loaded) {
    return (
      <div className="loading-screen">
        <span className="spinner lg" />
        <span>Chargement du tableau de bord…</span>
      </div>
    );
  }

  if (error && !data) {
    return (
      <div className="card card-pad">
        <div className="alert alert-error">
          <IconAlert />
          <div className="alert-body">
            <strong>Impossible de charger le tableau de bord.</strong> {error}
          </div>
        </div>
        <button type="button" className="btn mt-12" onClick={load}>
          Réessayer
        </button>
      </div>
    );
  }

  if (!data) return null;

  const counts = data.counts;
  const total =
    (counts.DRAFT || 0) +
    (counts.QUEUED || 0) +
    (counts.UPLOADING || 0) +
    (counts.PROCESSING || 0) +
    (counts.SCHEDULED || 0) +
    (counts.PUBLISHED || 0) +
    (counts.FAILED || 0) +
    (counts.CANCELLED || 0);
  const quota = data.quota;
  const quotaPct = quota.units_limit > 0 ? (quota.units_used / quota.units_limit) * 100 : 0;
  const quotaTone = quotaPct >= 85 ? "red" : quotaPct >= 60 ? "amber" : "blue";
  const channel = data.channel;
  const hasChannel = Boolean(channel && channel.status === "connected");
  const channelBroken = Boolean(channel && channel.status !== "connected");

  const stats: { label: string; value: number; sub: string; cls: string; href: string }[] = [
    { label: "Brouillons", value: counts.DRAFT || 0, sub: "Prêts à envoyer", cls: "stat-draft", href: "/publications?tab=drafts" },
    { label: "En file", value: counts.QUEUED || 0, sub: "En attente du worker", cls: "stat-blue", href: "/publications?tab=active" },
    {
      label: "En cours",
      value: (counts.UPLOADING || 0) + (counts.PROCESSING || 0),
      sub: `${counts.UPLOADING || 0} envoi · ${counts.PROCESSING || 0} traitement`,
      cls: "stat-amber",
      href: "/publications?tab=active",
    },
    { label: "Programmées", value: counts.SCHEDULED || 0, sub: "Publiées automatiquement", cls: "stat-purple", href: "/calendar" },
    { label: "Publiées", value: counts.PUBLISHED || 0, sub: "En ligne sur YouTube", cls: "stat-green", href: "/publications?tab=published" },
    { label: "Échecs", value: counts.FAILED || 0, sub: "À vérifier / relancer", cls: "stat-red", href: "/publications?tab=failed" },
  ];

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Tableau de bord</h1>
          <p>Vue d&apos;ensemble de vos publications YouTube : envois, programmation, miniatures et quota API.</p>
        </div>
        <div className="page-actions">
          <Link href="/new" className="btn btn-primary">
            <IconPlus />
            Nouvelle publication
          </Link>
        </div>
      </div>

      {channelBroken ? (
        <div className="alert alert-error mb-16">
          <IconAlert />
          <div className="alert-body">
            <strong>Connexion YouTube à rétablir.</strong> {channel?.last_error || "Le jeton Google a expiré ou a été révoqué."}{" "}
            <Link href="/settings">Reconnecter la chaîne dans Paramètres</Link>.
          </div>
        </div>
      ) : null}

      {!hasChannel && total === 0 ? (
        <div className="card card-pad mb-16">
          <div className="row wrap" style={{ gap: 18, alignItems: "flex-start" }}>
            <div className="grow" style={{ minWidth: 260 }}>
              <h3 style={{ fontSize: 17, marginBottom: 6 }}>Bien démarrer avec TownTube</h3>
              <p className="muted" style={{ margin: 0 }}>
                Trois étapes pour publier votre première vidéo via l&apos;API officielle YouTube, sans Buffer ni outil tiers.
              </p>
            </div>
            <div className="row wrap">
              <Link href="/settings" className="btn btn-blue">
                <IconYoutube />1. Connecter YouTube
              </Link>
              <Link href="/new" className="btn btn-primary">
                <IconPlus />
                2. Créer une publication
              </Link>
            </div>
          </div>
          <div className="divider mt-16 mb-12" />
          <div className="row wrap muted small" style={{ gap: 18 }}>
            <span className="row" style={{ gap: 6 }}>
              <IconCheck width={15} height={15} /> Envoi resumable par morceaux
            </span>
            <span className="row" style={{ gap: 6 }}>
              <IconCheck width={15} height={15} /> Programmation officielle (private + publishAt)
            </span>
            <span className="row" style={{ gap: 6 }}>
              <IconCheck width={15} height={15} /> Miniature envoyée après traitement
            </span>
            <span className="row" style={{ gap: 6 }}>
              <IconCheck width={15} height={15} /> Aucune vidéo YouTube supprimée
            </span>
          </div>
        </div>
      ) : null}

      <div className="stats-grid">
        {stats.map((s) => (
          <Link key={s.label} href={s.href} className={`stat-card ${s.cls}`}>
            <div className="stat-label">{s.label}</div>
            <div className="stat-value">{s.value}</div>
            <div className="stat-sub">{s.sub}</div>
          </Link>
        ))}
      </div>

      <div className="dash-grid">
        <div className="stack">
          <div className="card">
            <div className="card-head">
              <div>
                <div className="card-title">Activité récente</div>
                <div className="card-sub">Les 8 dernières publications, tous statuts confondus.</div>
              </div>
              <Link href="/publications" className="btn btn-sm">
                Tout voir
              </Link>
            </div>
            <div className="card-body">
              {data.recent.length === 0 ? (
                <div className="empty">
                  <div className="empty-icon">
                    <IconPlus />
                  </div>
                  <strong>Aucune publication pour le moment</strong>
                  <p>Créez une publication pour envoyer une vidéo, la programmer ou simplement la préparer en brouillon.</p>
                  <Link href="/new" className="btn btn-primary">
                    <IconPlus />
                    Nouvelle publication
                  </Link>
                </div>
              ) : (
                <div className="pub-list">
                  {data.recent.map((p) => (
                    <PublicationRow key={p.id} pub={p} onChanged={replacePub} onDeleted={removePub} compact />
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>

        <div className="stack">
          <div className="card">
            <div className="card-head">
              <div className="card-title">
                <IconYoutube />
                Chaîne YouTube
              </div>
              <Link href="/settings" className="btn btn-sm btn-ghost">
                Gérer
              </Link>
            </div>
            <div className="card-body">
              {channel ? (
                <>
                  <div className="channel-card">
                    {channel.thumbnail_url ? (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img className="channel-avatar" src={channel.thumbnail_url} alt="" referrerPolicy="no-referrer" />
                    ) : (
                      <span className="channel-avatar">{(channel.title || "?").slice(0, 1).toUpperCase()}</span>
                    )}
                    <div className="grow">
                      <div className="channel-name">{channel.title}</div>
                      <div className="channel-id">{channel.channel_id}</div>
                      <div className="row wrap mt-4" style={{ gap: 6 }}>
                        {channel.status === "connected" ? (
                          <span className="pill pill-ok">
                            <span className="dot" />
                            Connectée
                          </span>
                        ) : (
                          <span className="pill pill-danger">
                            <span className="dot" />
                            Réautorisation requise
                          </span>
                        )}
                        {channel.is_simulation ? <span className="pill pill-sim">Simulation</span> : null}
                      </div>
                    </div>
                  </div>
                  {channel.last_error ? <div className="pub-error mt-12">{channel.last_error}</div> : null}
                </>
              ) : (
                <div className="empty" style={{ padding: "18px 10px" }}>
                  <div className="empty-icon">
                    <IconYoutube />
                  </div>
                  <strong>Aucune chaîne connectée</strong>
                  <p>Connectez votre chaîne avec l&apos;autorisation officielle Google (OAuth 2.0) pour activer l&apos;envoi.</p>
                  <Link href="/settings" className="btn btn-blue">
                    <IconYoutube />
                    Connecter YouTube
                  </Link>
                </div>
              )}
            </div>
          </div>

          <div className="card">
            <div className="card-head">
              <div className="card-title">
                <IconClock />
                Prochaines publications
              </div>
              <Link href="/calendar" className="btn btn-sm btn-ghost">
                <IconCalendar />
                Calendrier
              </Link>
            </div>
            <div className="card-body">
              {upcoming.length === 0 ? (
                <div className="muted small">Aucune vidéo programmée. Créez une publication et choisissez une date pour la voir ici.</div>
              ) : (
                <div className="stack" style={{ gap: 8 }}>
                  {upcoming.map((p) => (
                    <Link
                      key={p.id}
                      href="/calendar"
                      className="row between"
                      style={{
                        textDecoration: "none",
                        color: "inherit",
                        padding: "9px 10px",
                        borderRadius: 10,
                        border: "1px solid var(--border-soft)",
                        background: "rgba(255,255,255,0.025)",
                        gap: 10,
                      }}
                    >
                      <span className="grow" style={{ minWidth: 0 }}>
                        <span style={{ display: "block", fontWeight: 600, fontSize: 13, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                          {p.title}
                        </span>
                        <span className="small muted">
                          {formatDateTime(p.publish_at, timezone, true)} · {relativeTime(p.publish_at)}
                        </span>
                      </span>
                      <span className="badge badge-scheduled">Programmée</span>
                    </Link>
                  ))}
                </div>
              )}
            </div>
          </div>

          <div className="card">
            <div className="card-head">
              <div className="card-title">Quota YouTube (aujourd&apos;hui)</div>
              <Link href="/settings" className="btn btn-sm btn-ghost">
                Détail
              </Link>
            </div>
            <div className="card-body">
              <div className="quota-big">
                <div className="quota-number">
                  {quota.units_used.toLocaleString("fr-FR")}{" "}
                  <small>/ {quota.units_limit.toLocaleString("fr-FR")} unités</small>
                </div>
                <span className="small muted">{Math.round(quotaPct)} %</span>
              </div>
              <ProgressBar value={quotaPct} tone={quotaTone} />
              <div className="quota-stats">
                <div className="quota-stat">
                  <div className="k">Envois de vidéos</div>
                  <div className="v">
                    {quota.uploads_used} / {quota.uploads_limit}
                  </div>
                </div>
                <div className="quota-stat">
                  <div className="k">Réinitialisation</div>
                  <div className="v" style={{ fontSize: 12.5 }}>
                    {formatDateTime(quota.reset_at, timezone, true)}
                  </div>
                </div>
              </div>
              <div className="small faint mt-8">Estimation locale des appels API — le quota réel est géré par Google.</div>
            </div>
          </div>
        </div>
      </div>
    </>
  );
}
