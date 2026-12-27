"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { IconAlert, IconList, IconPlus, IconSearch } from "@/components/Icons";
import { PublicationRow } from "@/components/PublicationRow";
import { useSession } from "@/components/SessionContext";
import { api, errorMessage } from "@/lib/api";
import { hasActiveWork } from "@/lib/format";
import type { ListResponse, Publication, PublicationStatus } from "@/lib/types";

type TabKey = "all" | "drafts" | "scheduled" | "active" | "published" | "failed";

const TABS: { key: TabKey; label: string; statuses: PublicationStatus[] | null; empty: string; emptyHint: string }[] = [
  { key: "all", label: "Toutes", statuses: null, empty: "Aucune publication", emptyHint: "Créez votre première publication pour la voir apparaître ici." },
  { key: "drafts", label: "Brouillons", statuses: ["DRAFT"], empty: "Aucun brouillon", emptyHint: "Les publications non envoyées apparaissent ici." },
  { key: "scheduled", label: "Programmées", statuses: ["SCHEDULED"], empty: "Aucune vidéo programmée", emptyHint: "Envoyez une vidéo avec une date pour la retrouver ici et dans le calendrier." },
  { key: "active", label: "En cours", statuses: ["QUEUED", "UPLOADING", "PROCESSING"], empty: "Rien en cours", emptyHint: "Les envois et traitements YouTube en cours s'affichent ici avec leur progression." },
  { key: "published", label: "Publiées", statuses: ["PUBLISHED"], empty: "Aucune vidéo publiée", emptyHint: "Vos vidéos en ligne sur YouTube apparaîtront ici." },
  { key: "failed", label: "Échecs & annulées", statuses: ["FAILED", "CANCELLED"], empty: "Aucun échec", emptyHint: "Les publications en échec ou annulées apparaissent ici." },
];

export default function PublicationsPage() {
  const { session } = useSession();
  const [items, setItems] = useState<Publication[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<TabKey>("all");
  const [query, setQuery] = useState("");
  const activeRef = useRef(false);

  const load = useCallback(async () => {
    try {
      const res = await api.get<ListResponse<Publication>>("/api/publications?limit=1000");
      setItems(res.items);
      activeRef.current = hasActiveWork(res.items);
      setError(null);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    if (typeof window !== "undefined") {
      const params = new URLSearchParams(window.location.search);
      const t = params.get("tab");
      if (t && TABS.some((x) => x.key === t)) setTab(t as TabKey);
    }
  }, []);

  useEffect(() => {
    if (!session?.authenticated) return;
    load();
  }, [session?.authenticated, load]);

  useEffect(() => {
    if (!session?.authenticated) return;
    const id = window.setInterval(() => {
      if (document.visibilityState === "visible" && activeRef.current) load();
    }, 2500);
    return () => window.clearInterval(id);
  }, [session?.authenticated, load]);

  const counts = useMemo(() => {
    const base: Record<TabKey, number> = { all: items.length, drafts: 0, scheduled: 0, active: 0, published: 0, failed: 0 };
    for (const p of items) {
      if (p.status === "DRAFT") base.drafts += 1;
      else if (p.status === "SCHEDULED") base.scheduled += 1;
      else if (p.status === "PUBLISHED") base.published += 1;
      else if (p.status === "FAILED" || p.status === "CANCELLED") base.failed += 1;
      else base.active += 1;
    }
    return base;
  }, [items]);

  const filtered = useMemo(() => {
    const current = TABS.find((t) => t.key === tab) || TABS[0];
    const q = query.trim().toLowerCase();
    return items.filter((p) => {
      if (current.statuses && !current.statuses.includes(p.status)) return false;
      if (!q) return true;
      return (
        p.title.toLowerCase().includes(q) ||
        (p.description || "").toLowerCase().includes(q) ||
        (p.youtube_video_id || "").toLowerCase().includes(q) ||
        (p.tags || []).some((t) => t.toLowerCase().includes(q))
      );
    });
  }, [items, tab, query]);

  function replacePub(updated: Publication) {
    setItems((prev) => {
      const next = prev.map((p) => (p.id === updated.id ? updated : p));
      activeRef.current = hasActiveWork(next);
      return next;
    });
    // Refresh in background to keep counts accurate (e.g. status transitions).
    window.setTimeout(() => load(), 600);
  }

  function removePub(id: string) {
    setItems((prev) => prev.filter((p) => p.id !== id));
  }

  const currentTab = TABS.find((t) => t.key === tab) || TABS[0];

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Publications</h1>
          <p>Toutes vos vidéos : brouillons, file d&apos;envoi, traitement YouTube, programmées, publiées et échecs.</p>
        </div>
        <div className="page-actions">
          <button type="button" className="btn" onClick={load}>
            Actualiser
          </button>
          <Link href="/new" className="btn btn-primary">
            <IconPlus />
            Nouvelle publication
          </Link>
        </div>
      </div>

      {error ? (
        <div className="alert alert-error mb-16">
          <IconAlert />
          <div className="alert-body">{error}</div>
        </div>
      ) : null}

      <div className="tabs" role="tablist">
        {TABS.map((t) => (
          <button
            key={t.key}
            type="button"
            role="tab"
            aria-selected={tab === t.key}
            className={`tab${tab === t.key ? " active" : ""}`}
            onClick={() => setTab(t.key)}
          >
            {t.label}
            <span className="tab-count">{counts[t.key]}</span>
          </button>
        ))}
      </div>

      <div className="toolbar">
        <div className="search-box">
          <IconSearch />
          <input
            className="input"
            placeholder="Rechercher un titre, un tag, un ID YouTube…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        <span className="small muted">
          {filtered.length} publication{filtered.length > 1 ? "s" : ""}
        </span>
      </div>

      {!loaded ? (
        <div className="loading-screen">
          <span className="spinner lg" />
          <span>Chargement des publications…</span>
        </div>
      ) : filtered.length === 0 ? (
        <div className="card">
          <div className="empty">
            <div className="empty-icon">
              <IconList />
            </div>
            <strong>{query ? "Aucun résultat" : currentTab.empty}</strong>
            <p>{query ? "Essayez un autre mot-clé ou changez d'onglet." : currentTab.emptyHint}</p>
            {!query && tab !== "all" ? (
              <button type="button" className="btn" onClick={() => setTab("all")}>
                Voir toutes les publications
              </button>
            ) : (
              <Link href="/new" className="btn btn-primary">
                <IconPlus />
                Nouvelle publication
              </Link>
            )}
          </div>
        </div>
      ) : (
        <div className="pub-list">
          {filtered.map((p) => (
            <PublicationRow key={p.id} pub={p} onChanged={replacePub} onDeleted={removePub} />
          ))}
        </div>
      )}
    </>
  );
}
