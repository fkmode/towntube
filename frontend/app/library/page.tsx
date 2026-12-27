"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import { EditPublicationModal } from "@/components/EditPublicationModal";
import {
  IconAlert,
  IconExternal,
  IconFilm,
  IconImage,
  IconLibrary,
  IconPlus,
  IconRefresh,
  IconSearch,
  IconYoutube,
} from "@/components/Icons";
import { useSession } from "@/components/SessionContext";
import { useSettings } from "@/components/SettingsContext";
import { PrivacyBadge, SimBadge, StatusBadge, ThumbBadge } from "@/components/StatusBadge";
import { useToast } from "@/components/Toast";
import { api, errorMessage } from "@/lib/api";
import { PRIVACY_LABELS, displayDateFor, formatBytes, formatDateTime, truncate } from "@/lib/format";
import type { ListResponse, Publication } from "@/lib/types";

type FilterKey = "all" | "published" | "scheduled" | "imported";

const FILTERS: { key: FilterKey; label: string }[] = [
  { key: "all", label: "Toutes" },
  { key: "published", label: "Publiées" },
  { key: "scheduled", label: "Programmées" },
  { key: "imported", label: "Historique importé" },
];

export default function LibraryPage() {
  const { session } = useSession();
  const { timezone } = useSettings();
  const toast = useToast();

  const [items, setItems] = useState<Publication[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<FilterKey>("all");
  const [query, setQuery] = useState("");
  const [editId, setEditId] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await api.get<ListResponse<Publication>>("/api/publications?limit=1000");
      setItems(res.items);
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
  }, [session?.authenticated, load]);

  const libraryItems = useMemo(() => {
    return items
      .filter((p) => Boolean(p.youtube_video_id) || p.status === "PUBLISHED" || p.source === "buffer_csv")
      .sort((a, b) => {
        const da = a.published_at || a.publish_at || a.created_at || "";
        const db = b.published_at || b.publish_at || b.created_at || "";
        return db.localeCompare(da);
      });
  }, [items]);

  const counts = useMemo(() => {
    const base: Record<FilterKey, number> = { all: libraryItems.length, published: 0, scheduled: 0, imported: 0 };
    for (const p of libraryItems) {
      if (p.status === "PUBLISHED") base.published += 1;
      if (p.status === "SCHEDULED") base.scheduled += 1;
      if (p.source === "buffer_csv") base.imported += 1;
    }
    return base;
  }, [libraryItems]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return libraryItems.filter((p) => {
      if (filter === "published" && p.status !== "PUBLISHED") return false;
      if (filter === "scheduled" && p.status !== "SCHEDULED") return false;
      if (filter === "imported" && p.source !== "buffer_csv") return false;
      if (!q) return true;
      return (
        p.title.toLowerCase().includes(q) ||
        (p.description || "").toLowerCase().includes(q) ||
        (p.youtube_video_id || "").toLowerCase().includes(q) ||
        p.tags.some((t) => t.toLowerCase().includes(q))
      );
    });
  }, [libraryItems, filter, query]);

  function replacePub(updated: Publication) {
    setItems((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
  }

  async function retryThumb(pub: Publication) {
    setBusyId(pub.id);
    try {
      const updated = await api.post<Publication>(`/api/publications/${pub.id}/retry-thumbnail`);
      replacePub(updated);
      toast.success("Envoi de la miniature relancé.");
      window.setTimeout(load, 2500);
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setBusyId(null);
    }
  }

  const editing = editId ? items.find((p) => p.id === editId) || null : null;

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Bibliothèque</h1>
          <p>Vos vidéos envoyées ou publiées sur YouTube, miniatures et historique importé. Aucune vidéo n&apos;est jamais supprimée de YouTube.</p>
        </div>
        <div className="page-actions">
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
        {FILTERS.map((f) => (
          <button
            key={f.key}
            type="button"
            role="tab"
            aria-selected={filter === f.key}
            className={`tab${filter === f.key ? " active" : ""}`}
            onClick={() => setFilter(f.key)}
          >
            {f.label}
            <span className="tab-count">{counts[f.key]}</span>
          </button>
        ))}
      </div>

      <div className="toolbar">
        <div className="search-box">
          <IconSearch />
          <input
            className="input"
            placeholder="Rechercher dans la bibliothèque…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        <span className="small muted">
          {filtered.length} vidéo{filtered.length > 1 ? "s" : ""}
        </span>
      </div>

      {!loaded ? (
        <div className="loading-screen">
          <span className="spinner lg" />
          <span>Chargement de la bibliothèque…</span>
        </div>
      ) : filtered.length === 0 ? (
        <div className="card">
          <div className="empty">
            <div className="empty-icon">
              <IconLibrary />
            </div>
            <strong>{query || filter !== "all" ? "Aucun résultat" : "Bibliothèque vide"}</strong>
            <p>
              {query || filter !== "all"
                ? "Essayez un autre filtre ou une autre recherche."
                : "Les vidéos envoyées sur YouTube et l'historique importé depuis Buffer apparaîtront ici."}
            </p>
            {query || filter !== "all" ? (
              <button
                type="button"
                className="btn"
                onClick={() => {
                  setQuery("");
                  setFilter("all");
                }}
              >
                Réinitialiser les filtres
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
        <div className="lib-grid">
          {filtered.map((p) => {
            const dateInfo = displayDateFor(p);
            const thumbFailed = p.thumbnail_status === "FAILED" && Boolean(p.youtube_video_id);
            return (
              <article key={p.id} className="lib-card">
                <button type="button" className="lib-thumb" onClick={() => setEditId(p.id)} aria-label={`Détails de ${p.title}`}>
                  {p.display_thumbnail ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img src={p.display_thumbnail} alt="" loading="lazy" />
                  ) : (
                    <IconFilm width={38} height={38} />
                  )}
                  <span className="lib-top-badges">
                    <StatusBadge status={p.status} />
                    {p.is_simulation ? <SimBadge /> : null}
                  </span>
                  <span className="lib-duration">{PRIVACY_LABELS[p.privacy_status] ?? p.privacy_status}</span>
                </button>
                <div className="lib-body">
                  <div className="lib-title" title={p.title}>
                    {p.title}
                  </div>
                  <div className="lib-meta">
                    <span>
                      {dateInfo.label} : {formatDateTime(dateInfo.iso, timezone)}
                    </span>
                  </div>
                  <div className="lib-meta">
                    {p.youtube_video_id ? <span className="mono">{p.youtube_video_id}</span> : <span>Aucun ID YouTube</span>}
                    {p.video_size > 0 ? <span>{formatBytes(p.video_size)}</span> : null}
                  </div>
                  {p.source === "buffer_csv" ? (
                    <div className="row wrap" style={{ gap: 5 }}>
                      <span className="badge badge-draft">Import Buffer</span>
                      {p.status === "PUBLISHED" ? <PrivacyBadge privacy={p.privacy_status} /> : null}
                    </div>
                  ) : null}
                  {p.description ? <div className="pub-desc small">{truncate(p.description, 150)}</div> : null}
                  {p.tags.length > 0 ? (
                    <div className="pub-tags">
                      {p.tags.slice(0, 4).map((t) => (
                        <span key={t} className="tag-chip tag-chip-static">
                          #{t}
                        </span>
                      ))}
                      {p.tags.length > 4 ? <span className="small faint">+{p.tags.length - 4}</span> : null}
                    </div>
                  ) : null}
                  {thumbFailed ? (
                    <div className="pub-error warn">
                      Miniature : {p.thumbnail_error || "échec de l'envoi"}
                      <div className="alert-actions">
                        <button type="button" className="btn btn-sm" onClick={() => retryThumb(p)} disabled={busyId === p.id}>
                          {busyId === p.id ? <span className="spinner" /> : <IconRefresh />}
                          Réessayer la miniature
                        </button>
                        <button type="button" className="btn btn-sm" onClick={() => setEditId(p.id)}>
                          <IconImage />
                          Remplacer
                        </button>
                      </div>
                    </div>
                  ) : p.thumbnail_status === "PENDING" && p.youtube_processing_status === "succeeded" ? (
                    <div className="pub-error warn">Miniature en cours d&apos;envoi…</div>
                  ) : p.thumbnail_status === "NONE" && p.youtube_video_id ? (
                    <div className="row wrap" style={{ gap: 5 }}>
                      <ThumbBadge status="NONE" />
                      <span className="small faint">Aucune miniature envoyée</span>
                    </div>
                  ) : null}
                  <div className="lib-foot">
                    <button type="button" className="btn btn-sm" onClick={() => setEditId(p.id)} disabled={p.status === "CANCELLED"}>
                      Modifier
                    </button>
                    {p.youtube_url && !p.is_simulation ? (
                      <a className="btn btn-sm" href={p.youtube_url} target="_blank" rel="noreferrer">
                        <IconYoutube />
                        YouTube
                        <IconExternal width={13} height={13} />
                      </a>
                    ) : (
                      <span className="small faint" style={{ alignSelf: "center" }}>
                        {p.is_simulation ? "Vidéo simulée" : "Pas de lien YouTube"}
                      </span>
                    )}
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}

      {editing ? (
        <EditPublicationModal pub={editing} onClose={() => setEditId(null)} onSaved={replacePub} />
      ) : null}
    </>
  );
}
