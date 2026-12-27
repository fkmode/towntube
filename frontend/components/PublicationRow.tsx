"use client";

import { useRef, useState } from "react";

import { api, errorMessage } from "@/lib/api";
import {
  THUMB_LABELS,
  displayDateFor,
  formatBytes,
  formatDateTime,
  isActiveStatus,
  relativeTime,
} from "@/lib/format";
import type { Publication } from "@/lib/types";
import { EditPublicationModal } from "./EditPublicationModal";
import {
  IconAlert,
  IconClock,
  IconCopy,
  IconExternal,
  IconFilm,
  IconImage,
  IconPlay,
  IconRefresh,
  IconTrash,
  IconUpload,
  IconX,
  IconYoutube,
} from "./Icons";
import { Modal } from "./Modal";
import { ProgressBar, progressTone } from "./ProgressBar";
import { useSettings } from "./SettingsContext";
import { PrivacyBadge, SimBadge, StatusBadge, ThumbBadge } from "./StatusBadge";
import { useToast } from "./Toast";

interface Props {
  pub: Publication;
  onChanged: (pub: Publication) => void;
  onDeleted: (id: string) => void;
  compact?: boolean;
}

export function PublicationRow({ pub, onChanged, onDeleted, compact = false }: Props) {
  const { timezone } = useSettings();
  const toast = useToast();
  const [busy, setBusy] = useState<string | null>(null);
  const [editOpen, setEditOpen] = useState(false);
  const [previewOpen, setPreviewOpen] = useState(false);
  const replaceRef = useRef<HTMLInputElement>(null);

  const status = pub.status;
  const dateInfo = displayDateFor(pub);
  const active = isActiveStatus(status);

  async function run(key: string, fn: () => Promise<void>) {
    if (busy) return;
    setBusy(key);
    try {
      await fn();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  function queueNow() {
    const scheduled = Boolean(pub.publish_at);
    if (!pub.is_simulation) {
      if (scheduled) {
        const when = formatDateTime(pub.publish_at, timezone, true);
        if (!window.confirm(`Programmer « ${pub.title} » pour le ${when} ?\n\nLa vidéo sera envoyée en privé sur YouTube puis publiée automatiquement à cette date.`)) return;
      } else if (pub.privacy_status === "public") {
        if (!window.confirm(`Publier immédiatement « ${pub.title} » en PUBLIC sur votre chaîne YouTube ?\n\nCette action est visible par tous.`)) return;
      } else if (pub.privacy_status === "unlisted") {
        if (!window.confirm(`Publier immédiatement « ${pub.title} » en NON RÉPERTORIÉE sur YouTube ?`)) return;
      }
    }
    run("queue", async () => {
      const updated = await api.post<Publication>(`/api/publications/${pub.id}/queue`, {
        mode: scheduled ? "schedule" : "now",
        publish_at: scheduled ? pub.publish_at : undefined,
      });
      onChanged(updated);
      toast.success(scheduled ? "Publication programmée : envoi en file d'attente." : "Envoi lancé : la vidéo est en file d'attente.");
    });
  }

  function cancel() {
    const msg =
      status === "SCHEDULED"
        ? `Annuler la programmation de « ${pub.title} » ?\n\nLa vidéo restera privée sur YouTube (elle n'est pas supprimée) et publishAt sera retiré.`
        : status === "QUEUED"
          ? `Retirer « ${pub.title} » de la file d'attente ?`
          : `Annuler la publication de « ${pub.title} » ?`;
    if (!window.confirm(msg)) return;
    run("cancel", async () => {
      const updated = await api.post<Publication>(`/api/publications/${pub.id}/cancel`);
      onChanged(updated);
      toast.success("Publication annulée.");
    });
  }

  function retry() {
    run("retry", async () => {
      const updated = await api.post<Publication>(`/api/publications/${pub.id}/retry`);
      onChanged(updated);
      toast.success("Nouvel essai lancé.");
    });
  }

  function retryThumb() {
    run("thumb", async () => {
      const updated = await api.post<Publication>(`/api/publications/${pub.id}/retry-thumbnail`);
      onChanged(updated);
      toast.success("Envoi de la miniature relancé (la vidéo n'est pas renvoyée).");
    });
  }

  async function onReplacePicked(file: File | null) {
    if (!file) return;
    setBusy("thumb-replace");
    try {
      const fd = new FormData();
      fd.append("thumbnail", file);
      const updated = await api.upload<Publication>(`/api/publications/${pub.id}/thumbnail`, fd);
      onChanged(updated);
      toast.success("Miniature remplacée. Elle sera envoyée sans renvoyer la vidéo.");
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setBusy(null);
      if (replaceRef.current) replaceRef.current.value = "";
    }
  }

  function remove() {
    const warning = pub.youtube_video_id
      ? "Cette vidéo existe sur YouTube : la suppression est refusée par sécurité."
      : `Supprimer définitivement « ${pub.title} » (brouillon local et fichiers) ?`;
    if (!window.confirm(warning)) return;
    run("delete", async () => {
      await api.delete(`/api/publications/${pub.id}`);
      onDeleted(pub.id);
      toast.success("Publication supprimée.");
    });
  }

  async function copyTitle() {
    try {
      await navigator.clipboard.writeText(pub.title);
      toast.success("Titre copié dans le presse-papiers.");
    } catch {
      toast.error("Copie impossible dans ce navigateur.");
    }
  }

  function openPreview() {
    if (pub.video_available && pub.video_url) {
      setPreviewOpen(true);
    } else if (pub.display_thumbnail) {
      setPreviewOpen(true);
    } else {
      toast.info("Aucun aperçu local : la vidéo source a été nettoyée après l'envoi.");
    }
  }

  const showProgress = status === "UPLOADING" || (status === "QUEUED" && pub.upload_offset > 0);
  const progressToneValue = progressTone(status);
  const canEdit = status !== "CANCELLED";
  const thumbFailed = pub.thumbnail_status === "FAILED" && Boolean(pub.youtube_video_id);
  const thumbPending =
    pub.thumbnail_status === "PENDING" && (status === "SCHEDULED" || status === "PUBLISHED") && pub.youtube_processing_status === "succeeded";

  return (
    <>
      <div className={`pub-row${compact ? " compact" : ""}`}>
        <button type="button" className="pub-thumb" onClick={openPreview} aria-label={`Aperçu de ${pub.title}`}>
          {pub.display_thumbnail ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img src={pub.display_thumbnail} alt="" loading="lazy" />
          ) : (
            <IconFilm width={30} height={30} />
          )}
          <span className="play-overlay">
            <IconPlay width={26} height={26} />
          </span>
        </button>

        <div className="pub-main">
          <div className="pub-title-row">
            <button type="button" className="pub-title" onClick={() => (canEdit ? setEditOpen(true) : openPreview())}>
              {pub.title}
            </button>
            <div className="pub-badges">
              <StatusBadge status={status} />
              {pub.source === "buffer_csv" ? <span className="badge badge-draft">Import Buffer</span> : null}
              {!pub.is_simulation ? <PrivacyBadge privacy={pub.privacy_status} /> : null}
              {pub.is_simulation ? <SimBadge /> : null}
              <ThumbBadge status={thumbFailed || thumbPending ? pub.thumbnail_status : "NONE"} />
            </div>
          </div>

          <div className="pub-meta">
            <span>
              <IconClock />
              {dateInfo.label} : {formatDateTime(dateInfo.iso, timezone, true)}
              {status === "SCHEDULED" && pub.publish_at ? ` (${relativeTime(pub.publish_at)})` : ""}
            </span>
            {pub.video_size > 0 ? (
              <span>
                <IconFilm />
                {formatBytes(pub.video_size)}
              </span>
            ) : null}
            {pub.youtube_video_id ? <span className="mono">ID {pub.youtube_video_id}</span> : null}
            {pub.attempts > 1 ? <span>Tentatives : {pub.attempts}</span> : null}
          </div>

          {!compact && pub.description ? <div className="pub-desc">{pub.description}</div> : null}

          {!compact && pub.tags.length > 0 ? (
            <div className="pub-tags">
              {pub.tags.slice(0, 8).map((t) => (
                <span key={t} className="tag-chip tag-chip-static">
                  #{t}
                </span>
              ))}
              {pub.tags.length > 8 ? <span className="small faint">+{pub.tags.length - 8}</span> : null}
            </div>
          ) : null}

          {showProgress ? (
            <div className="pub-progress">
              <ProgressBar value={pub.upload_progress} tone="blue" showLabel />
              <div className="small muted mt-4">
                {pub.cancel_requested
                  ? "Annulation demandée — en attente du worker…"
                  : `Envoi vers YouTube : ${formatBytes(pub.upload_offset)} / ${formatBytes(pub.upload_total || pub.video_size)}`}
                {pub.next_attempt_at ? ` · reprise ${relativeTime(pub.next_attempt_at)}` : ""}
              </div>
            </div>
          ) : null}

          {status === "PROCESSING" ? (
            <div className="pub-progress">
              <ProgressBar value={100} tone="amber" />
              <div className="small muted mt-4">YouTube traite la vidéo (processingDetails) — la miniature sera envoyée après confirmation.</div>
            </div>
          ) : null}

          {status === "QUEUED" && !showProgress && pub.cancel_requested ? (
            <div className="pub-error warn">Annulation demandée — en attente du worker…</div>
          ) : null}

          {status === "QUEUED" && !showProgress && !pub.cancel_requested && pub.attempts > 0 && pub.next_attempt_at ? (
            <div className="pub-error warn">
              {pub.last_error || "Nouvel essai planifié."} — prochain essai {relativeTime(pub.next_attempt_at)}.
            </div>
          ) : null}

          {status === "FAILED" && pub.last_error ? <div className="pub-error">Échec : {pub.last_error}</div> : null}

          {thumbFailed ? (
            <div className="pub-error warn">
              Miniature non envoyée : {pub.thumbnail_error || THUMB_LABELS.FAILED}. La vidéo n&apos;est pas affectée.
              <div className="alert-actions">
                <button type="button" className="btn btn-sm" onClick={retryThumb} disabled={busy !== null}>
                  {busy === "thumb" ? <span className="spinner" /> : <IconRefresh />}
                  Réessayer la miniature
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => replaceRef.current?.click()}
                  disabled={busy !== null}
                >
                  <IconImage />
                  Remplacer la miniature
                </button>
              </div>
            </div>
          ) : null}

          {thumbPending ? <div className="pub-error warn">Miniature en cours d&apos;envoi vers YouTube…</div> : null}

          {pub.source === "buffer_csv" && !compact ? (
            <div className="small faint">Historique importé depuis Buffer — jamais modifié, renvoyé ni supprimé sur YouTube.</div>
          ) : null}
        </div>

        <div className="pub-actions">
          {canEdit ? (
            <button type="button" className="btn btn-sm" onClick={() => setEditOpen(true)} disabled={busy !== null}>
              Modifier
            </button>
          ) : null}

          {status === "DRAFT" ? (
            <>
              <button type="button" className="btn btn-primary btn-sm" onClick={queueNow} disabled={busy !== null || pub.cancel_requested}>
                {busy === "queue" ? <span className="spinner" /> : <IconUpload />}
                {pub.publish_at ? "Programmer" : "Publier"}
              </button>
              <button type="button" className="btn btn-danger btn-sm" onClick={remove} disabled={busy !== null}>
                <IconTrash />
                Supprimer
              </button>
            </>
          ) : null}

          {status === "QUEUED" || status === "UPLOADING" || status === "PROCESSING" || status === "SCHEDULED" ? (
            <button type="button" className="btn btn-danger btn-sm" onClick={cancel} disabled={busy !== null || pub.cancel_requested}>
              {busy === "cancel" ? <span className="spinner" /> : <IconX />}
              {status === "SCHEDULED" ? "Annuler la programmation" : pub.cancel_requested ? "Annulation…" : "Annuler"}
            </button>
          ) : null}

          {status === "FAILED" ? (
            <>
              <button type="button" className="btn btn-primary btn-sm" onClick={retry} disabled={busy !== null}>
                {busy === "retry" ? <span className="spinner" /> : <IconRefresh />}
                Réessayer
              </button>
              {!pub.youtube_video_id ? (
                <button type="button" className="btn btn-danger btn-sm" onClick={remove} disabled={busy !== null}>
                  <IconTrash />
                  Supprimer
                </button>
              ) : null}
            </>
          ) : null}

          {status === "CANCELLED" && !pub.youtube_video_id ? (
            <button type="button" className="btn btn-danger btn-sm" onClick={remove} disabled={busy !== null}>
              <IconTrash />
              Supprimer
            </button>
          ) : null}

          {pub.youtube_url && !pub.is_simulation && (status === "SCHEDULED" || status === "PUBLISHED" || status === "PROCESSING") ? (
            <a className="btn btn-sm" href={pub.youtube_url} target="_blank" rel="noreferrer">
              <IconYoutube />
              Voir sur YouTube
            </a>
          ) : null}

          {!compact ? (
            <button type="button" className="btn btn-ghost btn-sm" onClick={copyTitle} title="Copier le titre">
              <IconCopy />
              Copier le titre
            </button>
          ) : null}
        </div>

        <input
          ref={replaceRef}
          type="file"
          accept="image/jpeg,image/png"
          className="sr-only"
          onChange={(e) => onReplacePicked(e.target.files?.[0] ?? null)}
        />
      </div>

      {editOpen ? (
        <EditPublicationModal
          pub={pub}
          onClose={() => setEditOpen(false)}
          onSaved={(updated) => onChanged(updated)}
        />
      ) : null}

      {previewOpen ? (
        <Modal title={pub.title} subtitle="Aperçu local" size="lg" onClose={() => setPreviewOpen(false)}>
          {pub.video_available && pub.video_url ? (
            <video className="video-preview" controls autoPlay playsInline src={pub.video_url} />
          ) : pub.display_thumbnail ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img className="image-preview" src={pub.display_thumbnail} alt={pub.title} />
          ) : (
            <div className="alert alert-info">
              <IconAlert />
              <div className="alert-body">Aucun aperçu disponible.</div>
            </div>
          )}
        </Modal>
      ) : null}
    </>
  );
}
