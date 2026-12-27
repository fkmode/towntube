"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
} from "react";

import {
  IconAlert,
  IconClock,
  IconFilm,
  IconImage,
  IconLock,
  IconUpload,
  IconX,
  IconYoutube,
} from "@/components/Icons";
import { ProgressBar } from "@/components/ProgressBar";
import { useSession } from "@/components/SessionContext";
import { useSettings } from "@/components/SettingsContext";
import { TagsInput, tagsTotalLength } from "@/components/TagsInput";
import { useToast } from "@/components/Toast";
import { ApiError, UNAUTHORIZED_EVENT, api, errorMessage } from "@/lib/api";
import { formatBytes, formatDateTime, utcIsoToZonedLocal, zonedLocalToUtcIso } from "@/lib/format";
import type { PrivacyStatus, Publication } from "@/lib/types";

const VIDEO_EXT = ["mp4", "mov", "m4v", "webm", "mkv", "avi", "wmv", "flv", "3gp"];

const PRIVACY_OPTIONS: { value: PrivacyStatus; title: string; desc: string }[] = [
  { value: "public", title: "Publique", desc: "Visible par tout le monde dès la publication." },
  { value: "unlisted", title: "Non répertoriée", desc: "Accessible uniquement avec le lien." },
  { value: "private", title: "Privée", desc: "Visible uniquement par vous / votre chaîne." },
];

function defaultScheduleLocal(tz: string): string {
  try {
    const tomorrow = new Date(Date.now() + 24 * 3600 * 1000);
    const local = utcIsoToZonedLocal(tomorrow.toISOString(), tz);
    return `${local.slice(0, 10)}T18:00`;
  } catch {
    return "";
  }
}

function uploadPublicationXhr(form: FormData, onProgress: (pct: number) => void): Promise<Publication> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/publications");
    xhr.withCredentials = true;
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(Math.round((e.loaded / e.total) * 100));
    };
    xhr.onload = () => {
      let data: Record<string, unknown> | null = null;
      try {
        data = JSON.parse(xhr.responseText) as Record<string, unknown>;
      } catch {
        data = null;
      }
      if (xhr.status >= 200 && xhr.status < 300 && data) {
        resolve(data as unknown as Publication);
        return;
      }
      if (xhr.status === 401) window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT));
      const raw = data?.message ?? data?.detail ?? `Erreur HTTP ${xhr.status}`;
      const message = typeof raw === "string" ? raw : JSON.stringify(raw);
      const code = typeof data?.code === "string" ? data.code : "http_error";
      reject(new ApiError(message, xhr.status, code));
    };
    xhr.onerror = () =>
      reject(
        new ApiError(
          "Connexion interrompue pendant l'envoi vers le serveur. Réessayez : grâce au jeton unique, aucun doublon ne sera créé.",
          0,
          "network_error"
        )
      );
    xhr.onabort = () => reject(new ApiError("Envoi annulé.", 0, "aborted"));
    xhr.send(form);
  });
}

export default function NewPublicationPage() {
  const router = useRouter();
  const toast = useToast();
  const { session } = useSession();
  const { data: settingsData, timezone, reload: reloadSettings } = useSettings();
  const settings = settingsData?.settings;

  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [tags, setTags] = useState<string[]>([]);
  const [categoryId, setCategoryId] = useState("24");
  const [language, setLanguage] = useState("en");
  const [privacy, setPrivacy] = useState<PrivacyStatus>("private");
  const [scheduleOn, setScheduleOn] = useState(false);
  const [scheduleLocal, setScheduleLocal] = useState("");

  const [videoFile, setVideoFile] = useState<File | null>(null);
  const [thumbFile, setThumbFile] = useState<File | null>(null);
  const [thumbPreview, setThumbPreview] = useState<string | null>(null);
  const [dragVideo, setDragVideo] = useState(false);
  const [dragThumb, setDragThumb] = useState(false);

  const [fieldError, setFieldError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState<"draft" | "publish" | null>(null);
  const [uploadPct, setUploadPct] = useState(0);

  const videoInputRef = useRef<HTMLInputElement>(null);
  const thumbInputRef = useRef<HTMLInputElement>(null);
  const didInit = useRef(false);
  const clientTokenRef = useRef<string>("");

  const initDefaults = useCallback(
    (s: typeof settings) => {
      if (!s) return;
      setCategoryId(s.default_category_id || "24");
      setLanguage(s.default_language || "en");
      if (s.default_privacy) setPrivacy(s.default_privacy);
      setScheduleLocal((prev) => prev || defaultScheduleLocal(timezone));
    },
    [timezone]
  );

  useEffect(() => {
    if (settings && !didInit.current) {
      didInit.current = true;
      initDefaults(settings);
    }
  }, [settings, initDefaults]);

  useEffect(() => {
    if (!thumbFile) {
      setThumbPreview(null);
      return;
    }
    const url = URL.createObjectURL(thumbFile);
    setThumbPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [thumbFile]);

  const channel = settingsData?.channel ?? null;
  const channelOk = Boolean(channel && channel.status === "connected");

  function pickVideo(file: File | null | undefined) {
    if (!file) return;
    setFieldError(null);
    const ext = (file.name.split(".").pop() || "").toLowerCase();
    if (!VIDEO_EXT.includes(ext)) {
      toast.error(`Format vidéo non pris en charge (.${ext || "?"}). Formats acceptés : ${VIDEO_EXT.map((e) => "." + e).join(", ")}.`);
      return;
    }
    if (file.size === 0) {
      toast.error("Le fichier vidéo est vide.");
      return;
    }
    const maxMb = settings?.max_video_mb ?? 2048;
    if (maxMb > 0 && file.size > maxMb * 1024 * 1024) {
      toast.error(`Vidéo trop lourde (${formatBytes(file.size)}). Maximum autorisé : ${maxMb} Mo.`);
      return;
    }
    setVideoFile(file);
  }

  function pickThumb(file: File | null | undefined) {
    if (!file) return;
    setFieldError(null);
    if (!["image/jpeg", "image/png"].includes(file.type)) {
      toast.error("Miniature : formats JPEG ou PNG uniquement.");
      return;
    }
    const maxMb = settings?.max_thumbnail_mb ?? 2;
    if (file.size > maxMb * 1024 * 1024) {
      toast.error(`Miniature trop lourde (${formatBytes(file.size)}). Maximum : ${maxMb} Mo.`);
      return;
    }
    setThumbFile(file);
  }

  function onVideoInput(e: ChangeEvent<HTMLInputElement>) {
    pickVideo(e.target.files?.[0]);
    e.target.value = "";
  }

  function onThumbInput(e: ChangeEvent<HTMLInputElement>) {
    pickThumb(e.target.files?.[0]);
    e.target.value = "";
  }

  function onVideoDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setDragVideo(false);
    pickVideo(e.dataTransfer.files?.[0]);
  }

  function onThumbDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setDragThumb(false);
    pickThumb(e.dataTransfer.files?.[0]);
  }

  const titleOver = title.length > 100;
  const descOver = description.length > 5000;
  const tagChars = tagsTotalLength(tags);
  const tagsOver = tags.length > 30 || tagChars > 500;

  async function submit(mode: "draft" | "publish") {
    if (submitting) return;
    setFieldError(null);

    if (!videoFile) {
      setFieldError("Choisissez un fichier vidéo (MP4, MOV, WebM…).");
      window.scrollTo({ top: 0, behavior: "smooth" });
      return;
    }
    const cleanTitle = title.trim();
    if (!cleanTitle) {
      setFieldError("Le titre est obligatoire.");
      return;
    }
    if (cleanTitle.length > 100) {
      setFieldError("Le titre dépasse la limite YouTube de 100 caractères.");
      return;
    }
    if (/[<>]/.test(cleanTitle)) {
      setFieldError("Le titre ne peut pas contenir < ou >.");
      return;
    }
    if (description.length > 5000) {
      setFieldError("La description dépasse la limite YouTube de 5000 caractères.");
      return;
    }
    if (/[<>]/.test(description)) {
      setFieldError("La description ne peut pas contenir < ou >.");
      return;
    }
    if (tags.length > 30) {
      setFieldError("30 tags maximum.");
      return;
    }
    if (tagChars > 500) {
      setFieldError("Les tags dépassent la limite YouTube de 500 caractères au total.");
      return;
    }

    let publishIso: string | null = null;
    if (mode === "publish") {
      if (!channelOk) {
        toast.error("Aucune chaîne YouTube connectée : enregistrez un brouillon ou connectez votre chaîne dans Paramètres.");
        return;
      }
      if (scheduleOn) {
        if (!scheduleLocal) {
          setFieldError("Choisissez une date et une heure de programmation.");
          return;
        }
        publishIso = zonedLocalToUtcIso(scheduleLocal, timezone);
        if (new Date(publishIso).getTime() <= Date.now() + 30_000) {
          setFieldError("La date programmée doit être dans le futur (au moins 1 minute).");
          return;
        }
      }
      if (!session?.simulation_mode) {
        if (scheduleOn && publishIso) {
          const ok = window.confirm(
            `Programmer « ${cleanTitle} » au ${formatDateTime(publishIso, timezone, true)} ?\n\n` +
              "La vidéo sera envoyée en privé sur YouTube, puis publiée automatiquement (publique) à cette date."
          );
          if (!ok) return;
        } else if (privacy === "public") {
          const ok = window.confirm(
            `Publier immédiatement « ${cleanTitle} » en PUBLIC sur votre chaîne YouTube ?\n\nCette vidéo sera visible par tout le monde.`
          );
          if (!ok) return;
        } else if (privacy === "unlisted") {
          const ok = window.confirm(`Publier immédiatement « ${cleanTitle} » en NON RÉPERTORIÉE sur YouTube ?`);
          if (!ok) return;
        }
      }
    }

    if (!clientTokenRef.current) {
      clientTokenRef.current =
        typeof crypto !== "undefined" && "randomUUID" in crypto
          ? crypto.randomUUID()
          : `tok-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    }

    const fd = new FormData();
    fd.append("title", cleanTitle);
    fd.append("description", description);
    fd.append("tags", tags.join(", "));
    fd.append("category_id", categoryId);
    fd.append("language", language);
    fd.append("privacy_status", scheduleOn ? "private" : privacy);
    if (publishIso) fd.append("publish_at", publishIso);
    fd.append("client_token", clientTokenRef.current);
    fd.append("video", videoFile, videoFile.name);
    if (thumbFile) fd.append("thumbnail", thumbFile, thumbFile.name);

    setSubmitting(mode);
    setUploadPct(0);
    let created: Publication;
    try {
      created = await uploadPublicationXhr(fd, setUploadPct);
    } catch (err) {
      setSubmitting(null);
      const msg = errorMessage(err);
      setFieldError(msg);
      toast.error(msg);
      return;
    }

    if (mode === "draft") {
      setSubmitting(null);
      toast.success("Brouillon enregistré. Vous pouvez l'envoyer ou le modifier depuis Publications.");
      router.push("/publications?tab=drafts");
      return;
    }

    try {
      await api.post<Publication>(`/api/publications/${created.id}/queue`, {
        mode: scheduleOn ? "schedule" : "now",
        publish_at: scheduleOn ? publishIso : undefined,
      });
      toast.success(
        scheduleOn
          ? "Publication programmée : le worker va envoyer la vidéo en privé, YouTube la publiera à la date prévue."
          : "Envoi lancé : le worker prend la vidéo en charge. Suivez la progression dans Publications."
      );
      reloadSettings();
      router.push(scheduleOn ? "/publications?tab=active" : "/publications?tab=active");
    } catch (err) {
      const msg = errorMessage(err);
      toast.error(`Brouillon enregistré, mais la mise en file a échoué : ${msg}`);
      router.push("/publications?tab=drafts");
    } finally {
      setSubmitting(null);
    }
  }

  const canSubmit = !submitting;
  const categories = settings?.categories || [];
  const languages = settings?.languages || [];

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Nouvelle publication</h1>
          <p>Importez une vidéo, rédigez les informations YouTube, choisissez la visibilité ou une date de programmation.</p>
        </div>
        <div className="page-actions">
          <Link href="/publications" className="btn btn-ghost">
            Retour aux publications
          </Link>
        </div>
      </div>

      {fieldError ? (
        <div className="alert alert-error mb-16" role="alert">
          <IconAlert />
          <div className="alert-body">{fieldError}</div>
        </div>
      ) : null}

      <div className="new-grid">
        <div className="stack">
          <div className="card">
            <div className="card-head">
              <div>
                <div className="card-title">
                  <IconFilm />
                  1. Médias
                </div>
                <div className="card-sub">
                  La vidéo est envoyée au serveur en flux puis stockée sur disque (jamais chargée entièrement en mémoire).
                </div>
              </div>
            </div>
            <div className="card-body stack" style={{ gap: 14 }}>
              <div className="field">
                <label className="label">
                  <span>
                    Fichier vidéo<span className="req">*</span>
                  </span>
                  <span className="char-count">max {settings?.max_video_mb ?? 2048} Mo</span>
                </label>
                <input ref={videoInputRef} type="file" accept="video/*,.mp4,.mov,.m4v,.webm,.mkv,.avi,.wmv,.flv,.3gp" className="sr-only" onChange={onVideoInput} />
                {videoFile ? (
                  <div className="file-card">
                    <div className="file-card-icon">
                      <IconFilm />
                    </div>
                    <div className="file-card-info">
                      <div className="file-card-name">{videoFile.name}</div>
                      <div className="file-card-meta">
                        {formatBytes(videoFile.size)} · prêt à être envoyé
                      </div>
                    </div>
                    <button type="button" className="icon-btn" aria-label="Retirer la vidéo" onClick={() => setVideoFile(null)} disabled={!canSubmit}>
                      <IconX />
                    </button>
                  </div>
                ) : (
                  <div
                    className={`dropzone${dragVideo ? " drag" : ""}`}
                    role="button"
                    tabIndex={0}
                    onClick={() => videoInputRef.current?.click()}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        videoInputRef.current?.click();
                      }
                    }}
                    onDragOver={(e) => {
                      e.preventDefault();
                      setDragVideo(true);
                    }}
                    onDragLeave={() => setDragVideo(false)}
                    onDrop={onVideoDrop}
                  >
                    <div className="dz-icon">
                      <IconUpload width={20} height={20} />
                    </div>
                    <strong>Déposez votre vidéo ici ou cliquez pour choisir</strong>
                    <span className="small">MP4, MOV, M4V, WebM, MKV, AVI, WMV, FLV, 3GP · max {settings?.max_video_mb ?? 2048} Mo</span>
                  </div>
                )}
              </div>

              <div className="field">
                <label className="label">
                  <span>Miniature (optionnelle)</span>
                  <span className="char-count">JPEG / PNG · max {settings?.max_thumbnail_mb ?? 2} Mo</span>
                </label>
                <input ref={thumbInputRef} type="file" accept="image/jpeg,image/png" className="sr-only" onChange={onThumbInput} />
                {thumbFile ? (
                  <div className="file-card">
                    <div className="file-card-icon">
                      {thumbPreview ? (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img src={thumbPreview} alt="Aperçu de la miniature" />
                      ) : (
                        <IconImage />
                      )}
                    </div>
                    <div className="file-card-info">
                      <div className="file-card-name">{thumbFile.name}</div>
                      <div className="file-card-meta">
                        {formatBytes(thumbFile.size)} · envoyée uniquement après le traitement YouTube
                      </div>
                    </div>
                    <button type="button" className="btn btn-sm" onClick={() => thumbInputRef.current?.click()} disabled={!canSubmit}>
                      Changer
                    </button>
                    <button type="button" className="icon-btn" aria-label="Retirer la miniature" onClick={() => setThumbFile(null)} disabled={!canSubmit}>
                      <IconX />
                    </button>
                  </div>
                ) : (
                  <div
                    className={`dropzone${dragThumb ? " drag" : ""}`}
                    role="button"
                    tabIndex={0}
                    onClick={() => thumbInputRef.current?.click()}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        thumbInputRef.current?.click();
                      }
                    }}
                    onDragOver={(e) => {
                      e.preventDefault();
                      setDragThumb(true);
                    }}
                    onDragLeave={() => setDragThumb(false)}
                    onDrop={onThumbDrop}
                    style={{ padding: "14px 16px" }}
                  >
                    <div className="row" style={{ gap: 10 }}>
                      <div className="dz-icon" style={{ width: 34, height: 34, borderRadius: 10 }}>
                        <IconImage width={17} height={17} />
                      </div>
                      <div style={{ textAlign: "left" }}>
                        <strong style={{ fontSize: 13.5 }}>Ajouter une miniature</strong>
                        <div className="small">Recommandé : 1280×720 (16:9), JPEG ou PNG.</div>
                      </div>
                    </div>
                  </div>
                )}
              </div>
            </div>
          </div>

          <div className="card">
            <div className="card-head">
              <div>
                <div className="card-title">2. Informations YouTube</div>
                <div className="card-sub">Ces champs sont validés selon les limites officielles de l&apos;API YouTube Data v3.</div>
              </div>
            </div>
            <div className="card-body stack" style={{ gap: 16 }}>
              <div className="field">
                <label className="label" htmlFor="new-title">
                  <span>
                    Titre<span className="req">*</span>
                  </span>
                  <span className={`char-count${titleOver ? " over" : ""}`}>{title.length}/100</span>
                </label>
                <input
                  id="new-title"
                  className="input"
                  value={title}
                  disabled={!canSubmit}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder="Ex : In this town, nobody goes out after midnight…"
                  maxLength={140}
                />
              </div>

              <div className="field">
                <label className="label" htmlFor="new-desc">
                  <span>Description</span>
                  <span className={`char-count${descOver ? " over" : ""}`}>{description.length}/5000</span>
                </label>
                <textarea
                  id="new-desc"
                  className="textarea"
                  rows={6}
                  value={description}
                  disabled={!canSubmit}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="Description de la vidéo, liens, hashtags…"
                />
              </div>

              <div className="field">
                <label className="label">
                  <span>Tags</span>
                  <span className={`char-count${tagsOver ? " over" : ""}`}>
                    {tags.length}/30 tags · {tagChars}/500 caractères
                  </span>
                </label>
                <TagsInput tags={tags} onChange={setTags} disabled={!canSubmit} />
                <div className="hint">Entrée ou virgule pour ajouter un tag. Les # sont retirés automatiquement.</div>
              </div>

              <div className="form-grid">
                <div className="field">
                  <label className="label" htmlFor="new-cat">
                    Catégorie YouTube
                  </label>
                  <select id="new-cat" className="select" value={categoryId} disabled={!canSubmit} onChange={(e) => setCategoryId(e.target.value)}>
                    {categories.length === 0 ? <option value={categoryId}>{categoryId}</option> : null}
                    {categories.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label className="label" htmlFor="new-lang">
                    Langue
                  </label>
                  <select id="new-lang" className="select" value={language} disabled={!canSubmit} onChange={(e) => setLanguage(e.target.value)}>
                    {!languages.some((l) => l.code === language) ? <option value={language}>{language}</option> : null}
                    {languages.map((l) => (
                      <option key={l.code} value={l.code}>
                        {l.name}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
            </div>
          </div>

          <div className="card">
            <div className="card-head">
              <div>
                <div className="card-title">3. Visibilité et programmation</div>
                <div className="card-sub">Fuseau horaire de l&apos;interface : {timezone}. Les dates sont stockées et envoyées en UTC.</div>
              </div>
            </div>
            <div className="card-body stack" style={{ gap: 14 }}>
              <label className="switch-row">
                <button
                  type="button"
                  role="switch"
                  aria-checked={scheduleOn}
                  className={`switch${scheduleOn ? " on" : ""}`}
                  disabled={!canSubmit}
                  onClick={() => setScheduleOn((v) => !v)}
                  aria-label="Programmer la publication"
                />
                <span className="switch-text">
                  <strong>Programmer la publication</strong>
                  <span>
                    Envoi immédiat en privé avec <code>publishAt</code> ; YouTube publie automatiquement à la date choisie.
                  </span>
                </span>
              </label>

              {scheduleOn ? (
                <>
                  <div className="field">
                    <label className="label" htmlFor="new-schedule">
                      <span>
                        Date et heure de publication ({timezone})<span className="req">*</span>
                      </span>
                    </label>
                    <div className="form-row">
                      <input
                        id="new-schedule"
                        type="datetime-local"
                        className="input"
                        style={{ maxWidth: 270 }}
                        value={scheduleLocal}
                        disabled={!canSubmit}
                        onChange={(e) => setScheduleLocal(e.target.value)}
                      />
                      {scheduleLocal ? (
                        <span className="small muted">
                          Soit {formatDateTime(zonedLocalToUtcIso(scheduleLocal, timezone), timezone, true)} · envoyé en UTC
                        </span>
                      ) : null}
                    </div>
                  </div>
                  <div className="alert alert-warn">
                    <IconLock />
                    <div className="alert-body">
                      <strong>Visibilité forcée à « Privée ».</strong> Une vidéo programmée est toujours envoyée en
                      <code> privacyStatus=private</code> avec <code>publishAt</code> ; elle devient publique automatiquement à
                      l&apos;heure prévue.
                    </div>
                  </div>
                </>
              ) : (
                <div className="field">
                  <label className="label">Visibilité à la publication</label>
                  <div className="choice-grid">
                    {PRIVACY_OPTIONS.map((opt) => (
                      <button
                        key={opt.value}
                        type="button"
                        className={`choice${privacy === opt.value ? " active" : ""}`}
                        disabled={!canSubmit}
                        onClick={() => setPrivacy(opt.value)}
                      >
                        <span className="choice-title">{opt.title}</span>
                        <span className="choice-desc">{opt.desc}</span>
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>

        <div className="stack new-side">
          <div className="card">
            <div className="card-head">
              <div className="card-title">Récapitulatif</div>
            </div>
            <div className="card-body stack" style={{ gap: 13 }}>
              {!channelOk ? (
                <div className="alert alert-warn">
                  <IconYoutube />
                  <div className="alert-body">
                    <strong>Aucune chaîne YouTube connectée.</strong> Vous pouvez enregistrer un brouillon, mais l&apos;envoi
                    nécessite une connexion. <Link href="/settings">Connecter dans Paramètres</Link>.
                  </div>
                </div>
              ) : (
                <div className="alert alert-success">
                  <IconYoutube />
                  <div className="alert-body">
                    Chaîne connectée : <strong>{channel?.title}</strong>
                    {channel?.is_simulation ? " (simulation)" : ""}.
                  </div>
                </div>
              )}

              {session?.simulation_mode ? (
                <div className="alert alert-info">
                  <IconAlert />
                  <div className="alert-body">
                    <strong>Mode simulation :</strong> aucune requête réelle ne sera envoyée à Google, la vidéo sera marquée
                    « Simulation ».
                  </div>
                </div>
              ) : null}

              <dl className="kv" style={{ gridTemplateColumns: "110px minmax(0, 1fr)" }}>
                <dt>Vidéo</dt>
                <dd>{videoFile ? `${videoFile.name} (${formatBytes(videoFile.size)})` : <span className="faint">Non choisie</span>}</dd>
                <dt>Miniature</dt>
                <dd>{thumbFile ? thumbFile.name : <span className="faint">Aucune</span>}</dd>
                <dt>Titre</dt>
                <dd>{title.trim() || <span className="faint">—</span>}</dd>
                <dt>Mode</dt>
                <dd>
                  {scheduleOn ? (
                    <span>
                      Programmée le {scheduleLocal ? formatDateTime(zonedLocalToUtcIso(scheduleLocal, timezone), timezone, true) : "—"}
                    </span>
                  ) : (
                    <span>Publication immédiate · {PRIVACY_OPTIONS.find((p) => p.value === privacy)?.title}</span>
                  )}
                </dd>
              </dl>

              {submitting ? (
                <div>
                  <div className="row between small mb-8">
                    <span className="muted">
                      {uploadPct >= 100
                        ? "Finalisation de l'enregistrement…"
                        : "Envoi de la vidéo vers le serveur…"}
                    </span>
                    <span className="mono">{uploadPct}%</span>
                  </div>
                  <ProgressBar value={uploadPct} tone="blue" />
                  <div className="hint mt-4">
                    Ne fermez pas cette page. Les gros fichiers sont écrits en flux sur le disque du serveur.
                  </div>
                </div>
              ) : null}

              <div className="divider" />

              {scheduleOn ? (
                <button
                  type="button"
                  className="btn btn-primary btn-lg btn-block"
                  onClick={() => submit("publish")}
                  disabled={!canSubmit || !videoFile}
                >
                  {submitting === "publish" ? <span className="spinner" /> : <IconClock />}
                  {submitting === "publish" ? "Enregistrement…" : "Programmer la publication"}
                </button>
              ) : (
                <button
                  type="button"
                  className="btn btn-primary btn-lg btn-block"
                  onClick={() => submit("publish")}
                  disabled={!canSubmit || !videoFile}
                >
                  {submitting === "publish" ? <span className="spinner" /> : <IconUpload />}
                  {submitting === "publish" ? "Enregistrement…" : "Publier maintenant"}
                </button>
              )}
              <button
                type="button"
                className="btn btn-block"
                onClick={() => submit("draft")}
                disabled={!canSubmit || !videoFile}
              >
                {submitting === "draft" ? <span className="spinner" /> : null}
                {submitting === "draft" ? "Enregistrement…" : "Enregistrer le brouillon"}
              </button>
              <div className="hint">
                L&apos;envoi vers YouTube est réalisé en arrière-plan par le worker (upload resumable par morceaux, reprise
                automatique, sans doublon). La miniature n&apos;est envoyée qu&apos;après le traitement complet de la vidéo.
              </div>
            </div>
          </div>

          <div className="card">
            <div className="card-head">
              <div className="card-title">Bon à savoir</div>
            </div>
            <div className="card-body">
              <ul className="setup-steps" style={{ gap: 7 }}>
                <li>
                  <strong>Programmation</strong> : <code>publishAt</code> ISO 8601 UTC, toujours avec <code>privacyStatus=private</code>.
                </li>
                <li>
                  <strong>Miniature</strong> : si son envoi échoue, la vidéo reste publiée ; vous pourrez réessayer ou la remplacer
                  sans renvoyer la vidéo.
                </li>
                <li>
                  <strong>Nettoyage</strong> : le fichier vidéo local est supprimé après confirmation de l&apos;envoi (la miniature est conservée).
                </li>
                <li>
                  <strong>Sécurité</strong> : aucune vidéo n&apos;est jamais supprimée de YouTube par la plateforme.
                </li>
              </ul>
            </div>
          </div>
        </div>
      </div>
    </>
  );
}
