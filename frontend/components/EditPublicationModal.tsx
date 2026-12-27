"use client";

import { useEffect, useRef, useState, type ChangeEvent } from "react";

import { api, errorMessage } from "@/lib/api";
import {
  JOB_LABELS,
  PRIVACY_LABELS,
  formatBytes,
  formatDateTime,
  utcIsoToZonedLocal,
  zonedLocalToUtcIso,
} from "@/lib/format";
import type { PrivacyStatus, Publication } from "@/lib/types";
import { IconAlert, IconExternal, IconImage, IconLock, IconUpload } from "./Icons";
import { Modal } from "./Modal";
import { useSettings } from "./SettingsContext";
import { StatusBadge } from "./StatusBadge";
import { TagsInput, tagsTotalLength } from "./TagsInput";
import { useToast } from "./Toast";

interface Props {
  pub: Publication;
  onClose: () => void;
  onSaved: (pub: Publication) => void;
}

const PRIVACY_OPTIONS: { value: PrivacyStatus; title: string; desc: string }[] = [
  { value: "public", title: "Publique", desc: "Visible par tout le monde sur YouTube." },
  { value: "unlisted", title: "Non répertoriée", desc: "Accessible uniquement par le lien." },
  { value: "private", title: "Privée", desc: "Visible uniquement par vous / votre chaîne." },
];

export function EditPublicationModal({ pub, onClose, onSaved }: Props) {
  const { data: settingsData, timezone } = useSettings();
  const toast = useToast();
  const settings = settingsData?.settings;

  const [title, setTitle] = useState(pub.title);
  const [description, setDescription] = useState(pub.description || "");
  const [tags, setTags] = useState<string[]>(pub.tags || []);
  const [categoryId, setCategoryId] = useState(pub.category_id || "24");
  const [language, setLanguage] = useState(pub.language || "en");
  const [privacy, setPrivacy] = useState<PrivacyStatus>(pub.privacy_status || "private");
  const [scheduleOn, setScheduleOn] = useState<boolean>(Boolean(pub.publish_at));
  const [scheduleLocal, setScheduleLocal] = useState<string>(utcIsoToZonedLocal(pub.publish_at, timezone));
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [thumbBusy, setThumbBusy] = useState(false);
  const thumbInputRef = useRef<HTMLInputElement>(null);

  const pubIdRef = useRef(pub.id);
  useEffect(() => {
    if (pubIdRef.current === pub.id) return;
    pubIdRef.current = pub.id;
    setTitle(pub.title);
    setDescription(pub.description || "");
    setTags(pub.tags || []);
    setCategoryId(pub.category_id || "24");
    setLanguage(pub.language || "en");
    setPrivacy(pub.privacy_status || "private");
    setScheduleOn(Boolean(pub.publish_at));
    setScheduleLocal(utcIsoToZonedLocal(pub.publish_at, timezone));
    setError(null);
  }, [pub.id, pub.title, pub.description, pub.tags, pub.category_id, pub.language, pub.privacy_status, pub.publish_at, timezone]);

  const status = pub.status;
  const locked = status === "UPLOADING" || status === "PROCESSING" || status === "CANCELLED" || pub.cancel_requested;
  const supportsSchedule = status === "DRAFT" || status === "QUEUED" || status === "SCHEDULED";
  const scheduleForced = status === "SCHEDULED";
  const isPublished = status === "PUBLISHED";
  const isFailed = status === "FAILED";
  const hasYoutubeVideo = Boolean(pub.youtube_video_id);

  const titleOver = title.length > 100;
  const descOver = description.length > 5000;
  const tagChars = tagsTotalLength(tags);
  const tagsOver = tags.length > 30 || tagChars > 500;

  const categories = settings?.categories || [];
  const languages = settings?.languages || [];
  const thumbMaxMb = settings?.max_thumbnail_mb ?? 2;

  const liveThumb = pub.thumbnail_url || pub.youtube_thumbnail_url || null;
  const canReplaceThumb = !locked;

  async function onSave() {
    setError(null);
    const cleanTitle = title.trim();
    if (!cleanTitle) return setError("Le titre est obligatoire.");
    if (cleanTitle.length > 100) return setError("Le titre dépasse la limite YouTube de 100 caractères.");
    if (/[<>]/.test(cleanTitle)) return setError("Le titre ne peut pas contenir < ou >.");
    if (description.length > 5000) return setError("La description dépasse la limite YouTube de 5000 caractères.");
    if (/[<>]/.test(description)) return setError("La description ne peut pas contenir < ou >.");
    if (tags.length > 30) return setError("30 tags maximum.");
    if (tagChars > 500) return setError("Les tags dépassent la limite YouTube de 500 caractères au total.");

    const payload: Record<string, unknown> = {
      title: cleanTitle,
      description,
      tags,
      category_id: categoryId,
      language,
    };

    if (status === "PUBLISHED") {
      payload.privacy_status = privacy;
    } else if (supportsSchedule) {
      if (scheduleOn) {
        if (!scheduleLocal) return setError("Choisissez une date et une heure de publication.");
        const iso = zonedLocalToUtcIso(scheduleLocal, timezone);
        const originalLocal = utcIsoToZonedLocal(pub.publish_at, timezone);
        if (!(status === "SCHEDULED" && scheduleLocal === originalLocal)) {
          payload.publish_at = iso;
        }
        payload.privacy_status = "private";
      } else if (status === "SCHEDULED") {
        return setError("Une vidéo programmée doit garder une date. Utilisez le bouton Annuler pour retirer la programmation.");
      } else {
        payload.publish_at = null;
        payload.privacy_status = privacy;
      }
    }

    setSaving(true);
    try {
      const updated = await api.patch<Publication>(`/api/publications/${pub.id}`, payload);
      onSaved(updated);
      toast.success(
        status === "SCHEDULED" || status === "PUBLISHED"
          ? "Modifications enregistrées et envoyées à YouTube."
          : "Publication mise à jour."
      );
      onClose();
    } catch (err) {
      const message = errorMessage(err);
      setError(message);
      toast.error(message);
    } finally {
      setSaving(false);
    }
  }

  async function onThumbPicked(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    if (!["image/jpeg", "image/png"].includes(file.type)) {
      toast.error("Miniature : formats JPEG ou PNG uniquement.");
      e.target.value = "";
      return;
    }
    if (file.size > thumbMaxMb * 1024 * 1024) {
      toast.error(`Miniature trop lourde (max ${thumbMaxMb} Mo).`);
      e.target.value = "";
      return;
    }
    setThumbBusy(true);
    try {
      const fd = new FormData();
      fd.append("thumbnail", file);
      const updated = await api.upload<Publication>(`/api/publications/${pub.id}/thumbnail`, fd);
      onSaved(updated);
      toast.success(
        pub.youtube_video_id
          ? "Miniature remplacée. Elle sera envoyée à YouTube sans renvoyer la vidéo."
          : "Miniature enregistrée."
      );
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setThumbBusy(false);
      e.target.value = "";
    }
  }

  const footer = (
    <>
      <span className="left small muted">
        {status === "SCHEDULED" || status === "PUBLISHED"
          ? "Mise à jour YouTube directe (videos.update), sans nouvel upload."
          : locked
            ? "Modification verrouillée pendant cette étape."
            : ""}
      </span>
      <button type="button" className="btn" onClick={onClose}>
        Fermer
      </button>
      {!locked ? (
        <button type="button" className="btn btn-primary" onClick={onSave} disabled={saving || thumbBusy}>
          {saving ? <span className="spinner" /> : null}
          {saving ? "Enregistrement…" : "Enregistrer"}
        </button>
      ) : null}
    </>
  );

  return (
    <Modal
      title={locked ? "Détails de la publication" : "Modifier la publication"}
      subtitle={`${pub.title.slice(0, 70)}${pub.title.length > 70 ? "…" : ""}`}
      onClose={onClose}
      footer={footer}
      size="lg"
    >
      <div className="row wrap" style={{ gap: 7 }}>
        <StatusBadge status={pub.status} />
        <span className="badge badge-private" style={{ textTransform: "capitalize" }}>
          {PRIVACY_LABELS[pub.privacy_status] ?? pub.privacy_status}
        </span>
        {pub.is_simulation ? <span className="badge badge-sim">Simulation</span> : null}
        {pub.youtube_url && !pub.is_simulation ? (
          <a className="btn btn-sm" href={pub.youtube_url} target="_blank" rel="noreferrer">
            <IconExternal />
            Ouvrir sur YouTube
          </a>
        ) : null}
      </div>

      {locked ? (
        <div className="alert alert-info">
          <IconAlert />
          <div className="alert-body">
            {pub.cancel_requested
              ? "Annulation en cours : les modifications sont désactivées jusqu'à la fin de l'opération."
              : status === "CANCELLED"
                ? "Cette publication est annulée : elle ne peut plus être modifiée."
                : "La vidéo est en cours d'envoi ou de traitement par YouTube. Les modifications seront possibles dès que le statut sera stable."}
          </div>
        </div>
      ) : status === "SCHEDULED" || status === "PUBLISHED" ? (
        <div className="alert alert-info">
          <IconAlert />
          <div className="alert-body">
            Cette vidéo existe déjà sur YouTube. Les modifications de titre, description, tags, catégorie et visibilité sont
            appliquées directement via l&apos;API officielle, sans jamais renvoyer la vidéo ni la supprimer.
          </div>
        </div>
      ) : null}

      {pub.last_error ? (
        <div className="alert alert-error">
          <IconAlert />
          <div className="alert-body">
            <strong>Dernière erreur{pub.error_code ? ` (${pub.error_code})` : ""} :</strong> {pub.last_error}
            {pub.next_attempt_at ? (
              <div className="small muted mt-4">Prochain essai automatique : {formatDateTime(pub.next_attempt_at, timezone, true)}</div>
            ) : null}
          </div>
        </div>
      ) : null}

      {error ? (
        <div className="alert alert-error" role="alert">
          <IconAlert />
          <div className="alert-body">{error}</div>
        </div>
      ) : null}

      <div className="field">
        <label className="label" htmlFor="edit-title">
          <span>
            Titre<span className="req">*</span>
          </span>
          <span className={`char-count${titleOver ? " over" : ""}`}>{title.length}/100</span>
        </label>
        <input
          id="edit-title"
          className="input"
          value={title}
          maxLength={140}
          disabled={locked}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="Titre de la vidéo"
        />
      </div>

      <div className="field">
        <label className="label" htmlFor="edit-desc">
          <span>Description</span>
          <span className={`char-count${descOver ? " over" : ""}`}>{description.length}/5000</span>
        </label>
        <textarea
          id="edit-desc"
          className="textarea"
          value={description}
          rows={5}
          disabled={locked}
          onChange={(e) => setDescription(e.target.value)}
          placeholder="Description, liens, hashtags…"
        />
      </div>

      <div className="field">
        <label className="label">
          <span>Tags</span>
          <span className={`char-count${tagsOver ? " over" : ""}`}>
            {tags.length}/30 tags · {tagChars}/500 caractères
          </span>
        </label>
        <TagsInput tags={tags} onChange={setTags} disabled={locked} />
      </div>

      <div className="form-grid">
        <div className="field">
          <label className="label" htmlFor="edit-cat">
            Catégorie YouTube
          </label>
          <select id="edit-cat" className="select" value={categoryId} disabled={locked} onChange={(e) => setCategoryId(e.target.value)}>
            {categories.length === 0 ? <option value={categoryId}>{categoryId}</option> : null}
            {categories.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label className="label" htmlFor="edit-lang">
            Langue
          </label>
          <select id="edit-lang" className="select" value={language} disabled={locked} onChange={(e) => setLanguage(e.target.value)}>
            {!languages.some((l) => l.code === language) ? <option value={language}>{language}</option> : null}
            {languages.map((l) => (
              <option key={l.code} value={l.code}>
                {l.name}
              </option>
            ))}
          </select>
        </div>
      </div>

      {supportsSchedule ? (
        <div className="field">
          <label className="label">
            <span>Programmation</span>
            <span className="char-count">{timezone}</span>
          </label>
          <label className="switch-row">
            <button
              type="button"
              role="switch"
              aria-checked={scheduleOn}
              className={`switch${scheduleOn ? " on" : ""}`}
              disabled={locked || scheduleForced || status === "QUEUED"}
              onClick={() => {
                if (scheduleForced) return;
                setScheduleOn((v) => !v);
              }}
              aria-label="Programmer la publication"
            />
            <span className="switch-text">
              <strong>Programmer à une date et une heure précises</strong>
              <span>
                {scheduleForced
                  ? "Modifiez la date ci-dessous pour déplacer la publication. Pour retirer la programmation, utilisez Annuler."
                  : status === "QUEUED"
                    ? "La vidéo est déjà en file : la date peut être ajustée, mais la programmation reste active."
                    : "La vidéo est envoyée en privé (privacyStatus=private) avec publishAt ; YouTube la publie automatiquement à cette heure."}
              </span>
            </span>
          </label>
          {scheduleOn || scheduleForced ? (
            <div className="form-row mt-8">
              <input
                type="datetime-local"
                className="input"
                style={{ maxWidth: 260 }}
                value={scheduleLocal}
                disabled={locked}
                onChange={(e) => setScheduleLocal(e.target.value)}
                aria-label="Date et heure de publication"
              />
              <span className="small muted">
                Heure affichée en {timezone} — envoyée en UTC à YouTube.
              </span>
            </div>
          ) : null}
        </div>
      ) : null}

      {isPublished || ((status === "DRAFT" || status === "QUEUED") && !scheduleOn) ? (
        <div className="field">
          <label className="label">
            <span>Visibilité {status === "PUBLISHED" ? "(modifiée sur YouTube)" : ""}</span>
          </label>
          <div className="choice-grid">
            {PRIVACY_OPTIONS.map((opt) => (
              <button
                key={opt.value}
                type="button"
                className={`choice${privacy === opt.value ? " active" : ""}`}
                disabled={locked}
                onClick={() => setPrivacy(opt.value)}
              >
                <span className="choice-title">{opt.title}</span>
                <span className="choice-desc">{opt.desc}</span>
              </button>
            ))}
          </div>
        </div>
      ) : scheduleOn || scheduleForced ? (
        <div className="alert alert-warn">
          <IconLock />
          <div className="alert-body">
            <strong>Visibilité forcée à « Privée » tant que la publication est programmée.</strong> C&apos;est la règle
            officielle de YouTube : une vidéo programmée est privée jusqu&apos;à sa date de publication.
          </div>
        </div>
      ) : null}

      <div className="field">
        <label className="label">
          <span>Miniature</span>
          <span className="char-count">
            {pub.thumbnail_status === "SENT"
              ? "Envoyée sur YouTube"
              : pub.thumbnail_status === "PENDING"
                ? "En attente d'envoi"
                : pub.thumbnail_status === "FAILED"
                  ? "Échec de l'envoi"
                  : pub.thumbnail_available
                    ? "Locale, pas encore envoyée"
                    : "Aucune"}
          </span>
        </label>
        <div className="file-card">
          <div className="file-card-icon">
            {liveThumb ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={liveThumb} alt="Miniature" />
            ) : (
              <IconImage />
            )}
          </div>
          <div className="file-card-info">
            <div className="file-card-name">{pub.thumbnail_original_name || (liveThumb ? "Miniature de la vidéo" : "Aucune miniature")}</div>
            <div className="file-card-meta">
              {pub.thumbnail_size ? `${formatBytes(pub.thumbnail_size)} · ` : ""}JPEG ou PNG, max {thumbMaxMb} Mo
            </div>
          </div>
          {canReplaceThumb ? (
            <>
              <input
                ref={thumbInputRef}
                type="file"
                accept="image/jpeg,image/png"
                className="sr-only"
                onChange={onThumbPicked}
              />
              <button type="button" className="btn btn-sm" disabled={thumbBusy} onClick={() => thumbInputRef.current?.click()}>
                {thumbBusy ? <span className="spinner" /> : <IconUpload />}
                {thumbBusy ? "Envoi…" : liveThumb ? "Remplacer" : "Ajouter"}
              </button>
            </>
          ) : null}
        </div>
        {pub.thumbnail_error ? (
          <div className="alert alert-warn mt-8">
            <IconAlert />
            <div className="alert-body">
              <strong>Miniature non envoyée :</strong> {pub.thumbnail_error}
              <div className="small muted mt-4">
                L&apos;échec de la miniature n&apos;affecte jamais la vidéo : utilisez « Réessayer la miniature » ou remplacez
                l&apos;image, sans nouvel envoi de la vidéo.
              </div>
            </div>
          </div>
        ) : null}
      </div>

      <div className="divider" />

      <dl className="kv">
        <dt>Statut</dt>
        <dd>{pub.status}</dd>
        <dt>Identifiant YouTube</dt>
        <dd className="mono">{pub.youtube_video_id || "— (pas encore envoyée)"}</dd>
        {pub.youtube_processing_status ? (
          <>
            <dt>Traitement YouTube</dt>
            <dd>{pub.youtube_processing_status}</dd>
          </>
        ) : null}
        <dt>Visibilité sur YouTube</dt>
        <dd>{pub.youtube_privacy_status || "—"}</dd>
        <dt>publishAt sur YouTube</dt>
        <dd>{pub.youtube_publish_at ? formatDateTime(pub.youtube_publish_at, timezone, true) : "—"}</dd>
        <dt>Date souhaitée</dt>
        <dd>{pub.publish_at ? formatDateTime(pub.publish_at, timezone, true) : "—"}</dd>
        <dt>Envoyée le</dt>
        <dd>{pub.uploaded_at ? formatDateTime(pub.uploaded_at, timezone, true) : "—"}</dd>
        <dt>Publiée le</dt>
        <dd>{pub.published_at ? formatDateTime(pub.published_at, timezone, true) : "—"}</dd>
        <dt>Créée le</dt>
        <dd>{pub.created_at ? formatDateTime(pub.created_at, timezone, true) : "—"}</dd>
        <dt>Fichier vidéo</dt>
        <dd>
          {pub.video_original_name || "—"} {pub.video_size ? `· ${formatBytes(pub.video_size)}` : ""}
          {pub.source_cleaned ? " · source locale nettoyée après envoi" : pub.video_available ? " · fichier local présent" : ""}
        </dd>
        <dt>Source</dt>
        <dd>{pub.source === "buffer_csv" ? "Import CSV (historique Buffer)" : pub.source === "upload" ? "Envoi manuel" : pub.source}</dd>
        <dt>Tentatives</dt>
        <dd>{pub.attempts}</dd>
      </dl>

      {pub.jobs && pub.jobs.length > 0 ? (
        <div>
          <div className="label mb-8">Dernières tâches du worker</div>
          <table className="table">
            <thead>
              <tr>
                <th>Tâche</th>
                <th>Statut</th>
                <th className="num">Essais</th>
                <th>Erreur</th>
              </tr>
            </thead>
            <tbody>
              {pub.jobs.map((j) => (
                <tr key={j.id}>
                  <td>{JOB_LABELS[j.type] || j.type}</td>
                  <td>{j.status}</td>
                  <td className="num">{j.attempts}</td>
                  <td className="muted small">{j.last_error || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      {isFailed && hasYoutubeVideo ? (
        <div className="alert alert-warn">
          <IconAlert />
          <div className="alert-body">
            La vidéo existe déjà sur YouTube mais le traitement ou la miniature a échoué. Utilisez « Réessayer » dans la liste :
            la publication reprendra sans jamais renvoyer une deuxième vidéo.
          </div>
        </div>
      ) : null}
    </Modal>
  );
}
