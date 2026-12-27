"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type ChangeEvent } from "react";

import {
  IconAlert,
  IconCheck,
  IconCopy,
  IconDownload,
  IconExternal,
  IconLogout,
  IconRefresh,
  IconUpload,
  IconYoutube,
} from "@/components/Icons";
import { ProgressBar } from "@/components/ProgressBar";
import { useSession } from "@/components/SessionContext";
import { useSettings } from "@/components/SettingsContext";
import { useToast } from "@/components/Toast";
import { api, errorMessage } from "@/lib/api";
import { PRIVACY_LABELS, formatDateTime, tzLabel } from "@/lib/format";
import type { HealthResponse, PrivacyStatus } from "@/lib/types";

interface CsvResult {
  imported: number;
  skipped: number;
}

export default function SettingsPage() {
  const { session, logout } = useSession();
  const { data, reload, loading } = useSettings();
  const toast = useToast();

  const [savingPrefs, setSavingPrefs] = useState(false);
  const [prefsError, setPrefsError] = useState<string | null>(null);
  const [tz, setTz] = useState("");
  const [privacy, setPrivacy] = useState<PrivacyStatus>("private");
  const [categoryId, setCategoryId] = useState("24");
  const [language, setLanguage] = useState("en");
  const prefsDirty = useRef(false);

  const [connecting, setConnecting] = useState(false);
  const [disconnecting, setDisconnecting] = useState(false);
  const [csvBusy, setCsvBusy] = useState(false);
  const [csvName, setCsvName] = useState<string | null>(null);
  const [csvResult, setCsvResult] = useState<CsvResult | null>(null);
  const csvInputRef = useRef<HTMLInputElement>(null);

  const [health, setHealth] = useState<HealthResponse | null>(null);

  const settings = data?.settings;
  const channel = data?.channel ?? null;
  const quota = data?.quota;
  const workerAlive = data?.worker_alive ?? false;

  useEffect(() => {
    if (settings && !prefsDirty.current) {
      setTz(settings.timezone);
      setPrivacy(settings.default_privacy);
      setCategoryId(settings.default_category_id);
      setLanguage(settings.default_language);
    }
  }, [settings]);

  useEffect(() => {
    if (!session?.authenticated) return;
    api
      .get<HealthResponse>("/api/health")
      .then(setHealth)
      .catch(() => setHealth(null));
  }, [session?.authenticated]);

  // Handle the OAuth callback redirect: /settings?youtube=connected|error&message=...
  useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    const yt = params.get("youtube");
    if (!yt) return;
    if (yt === "connected") {
      const sim = params.get("simulation") === "1";
      toast.success(sim ? "Chaîne de démonstration connectée (mode simulation)." : "Chaîne YouTube connectée avec succès.");
    } else if (yt === "error") {
      toast.error(params.get("message") || "La connexion YouTube a échoué.");
    }
    window.history.replaceState({}, "", window.location.pathname);
    reload();
  }, [toast, reload]);

  async function connectYoutube() {
    if (connecting) return;
    setConnecting(true);
    try {
      const res = await api.get<{ authorize_url: string; simulation: boolean }>("/api/auth/google/login");
      if (res.authorize_url) {
        window.location.href = res.authorize_url;
      } else {
        setConnecting(false);
      }
    } catch (err) {
      toast.error(errorMessage(err));
      setConnecting(false);
    }
  }

  async function disconnectYoutube() {
    if (disconnecting) return;
    if (
      !window.confirm(
        "Déconnecter la chaîne YouTube ?\n\nLes jetons OAuth seront révoqués et supprimés du serveur. Aucune vidéo YouTube n'est supprimée."
      )
    )
      return;
    setDisconnecting(true);
    try {
      await api.post("/api/youtube/disconnect");
      toast.success("Chaîne YouTube déconnectée.");
      await reload();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setDisconnecting(false);
    }
  }

  async function savePreferences() {
    if (savingPrefs) return;
    setSavingPrefs(true);
    setPrefsError(null);
    try {
      await api.patch("/api/settings", {
        timezone: tz,
        default_privacy: privacy,
        default_category_id: categoryId,
        default_language: language,
      });
      prefsDirty.current = false;
      await reload();
      toast.success("Préférences enregistrées.");
    } catch (err) {
      const msg = errorMessage(err);
      setPrefsError(msg);
      toast.error(msg);
    } finally {
      setSavingPrefs(false);
    }
  }

  async function onCsvPicked(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (file.size > 5 * 1024 * 1024) {
      toast.error("Fichier CSV trop volumineux (max 5 Mo).");
      return;
    }
    setCsvBusy(true);
    setCsvResult(null);
    setCsvName(file.name);
    try {
      const fd = new FormData();
      fd.append("file", file, file.name);
      const res = await api.upload<CsvResult>("/api/import/buffer-csv", fd);
      setCsvResult(res);
      toast.success(`Import terminé : ${res.imported} ajoutée(s), ${res.skipped} ignorée(s).`);
      await reload();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setCsvBusy(false);
    }
  }

  async function copyText(text: string, label: string) {
    try {
      await navigator.clipboard.writeText(text);
      toast.success(`${label} copié dans le presse-papiers.`);
    } catch {
      toast.error("Copie impossible dans ce navigateur.");
    }
  }

  if (loading && !data) {
    return (
      <div className="loading-screen">
        <span className="spinner lg" />
        <span>Chargement des paramètres…</span>
      </div>
    );
  }

  if (!data || !settings || !quota) {
    return (
      <div className="card card-pad">
        <div className="alert alert-error">
          <IconAlert />
          <div className="alert-body">Impossible de charger les paramètres. Vérifiez que le backend est démarré.</div>
        </div>
        <button type="button" className="btn mt-12" onClick={() => reload()}>
          Réessayer
        </button>
      </div>
    );
  }

  const simulation = settings.simulation_mode;
  const googleOk = settings.google_configured && settings.encryption_key_configured;
  const quotaPct = quota.units_limit > 0 ? (quota.units_used / quota.units_limit) * 100 : 0;
  const quotaTone = quotaPct >= 85 ? "red" : quotaPct >= 60 ? "amber" : "blue";
  const methodRows = Object.entries(quota.by_method)
    .filter(([, v]) => v.calls > 0 || v.units > 0)
    .sort((a, b) => b[1].units - a[1].units || a[0].localeCompare(b[0]));
  const totalCalls = Object.values(quota.by_method).reduce((sum, v) => sum + v.calls, 0);
  const channelConnected = channel?.status === "connected";
  const scopesMissing = Boolean(
    channel && !channel.is_simulation && !channel.scopes.some((s) => s.includes("youtube.force-ssl"))
  );
  const httpStatusOk = health?.status === "ok";

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Paramètres</h1>
          <p>Connexion YouTube officielle (OAuth 2.0), préférences d&apos;affichage, quota API, import d&apos;historique et sécurité.</p>
        </div>
        <div className="page-actions">
          <button
            type="button"
            className="btn"
            onClick={async () => {
              await reload();
              toast.info("Paramètres actualisés.");
            }}
          >
            <IconRefresh />
            Actualiser
          </button>
        </div>
      </div>

      <div className="settings-grid">
        {/* ------------------------------------------------ LEFT */}
        <div className="stack">
          <div className="card">
            <div className="card-head">
              <div>
                <div className="card-title">
                  <IconYoutube />
                  Chaîne YouTube
                </div>
                <div className="card-sub">Connexion directe via l&apos;API officielle YouTube Data v3 — sans Buffer ni intermédiaire.</div>
              </div>
              {channel ? (
                channelConnected ? (
                  <span className="pill pill-ok">
                    <span className="dot" />
                    Connectée
                  </span>
                ) : (
                  <span className="pill pill-danger">
                    <span className="dot" />
                    Réautorisation requise
                  </span>
                )
              ) : null}
            </div>
            <div className="card-body stack" style={{ gap: 14 }}>
              {!channel ? (
                <>
                  <div className="empty" style={{ padding: "20px 10px 14px" }}>
                    <div className="empty-icon">
                      <IconYoutube />
                    </div>
                    <strong>Aucune chaîne connectée</strong>
                    <p>
                      Autorisez TownTube à gérer vos vidéos YouTube avec votre compte Google. Les jetons sont chiffrés sur le
                      serveur et ne transitent jamais vers le navigateur.
                    </p>
                    <button
                      type="button"
                      className="btn btn-blue btn-lg"
                      onClick={connectYoutube}
                      disabled={connecting || (!simulation && !googleOk)}
                    >
                      {connecting ? <span className="spinner" /> : <IconYoutube />}
                      {connecting ? "Redirection vers Google…" : "Connecter YouTube"}
                    </button>
                  </div>
                  {!simulation && !googleOk ? (
                    <div className="alert alert-warn">
                      <IconAlert />
                      <div className="alert-body">
                        <strong>Configuration Google incomplète.</strong>{" "}
                        {!settings.google_configured
                          ? "GOOGLE_CLIENT_ID et/ou GOOGLE_CLIENT_SECRET sont absents du fichier .env du serveur."
                          : "TOKEN_ENCRYPTION_KEY est absent du fichier .env du serveur."}{" "}
                        Suivez les étapes ci-dessous puis redémarrez le backend et le worker.
                      </div>
                    </div>
                  ) : null}
                </>
              ) : (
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
                        {channelConnected ? (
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

                  {channel.status !== "connected" ? (
                    <div className="alert alert-error">
                      <IconAlert />
                      <div className="alert-body">
                        <strong>La connexion doit être rétablie.</strong>{" "}
                        {channel.last_error || "Le jeton Google a expiré ou a été révoqué. Reconnectez la chaîne pour reprendre les envois."}
                        <div className="alert-actions">
                          <button type="button" className="btn btn-sm btn-blue" onClick={connectYoutube} disabled={connecting || (!simulation && !googleOk)}>
                            {connecting ? <span className="spinner" /> : <IconYoutube />}
                            Reconnecter
                          </button>
                        </div>
                      </div>
                    </div>
                  ) : null}

                  {scopesMissing ? (
                    <div className="alert alert-warn">
                      <IconAlert />
                      <div className="alert-body">
                        <strong>Autorisations incomplètes.</strong> Cette connexion ne couvre pas{" "}
                        <code>youtube.force-ssl</code> (lecture de la chaîne, modification des vidéos, annulation de
                        programmation, miniatures). Déconnectez puis reconnectez la chaîne en acceptant toutes les autorisations.
                      </div>
                    </div>
                  ) : null}

                  <dl className="kv">
                    <dt>Connectée le</dt>
                    <dd>{formatDateTime(channel.connected_at, settings.timezone, true)}</dd>
                    <dt>Expiration du jeton d&apos;accès</dt>
                    <dd>{formatDateTime(channel.token_expires_at, settings.timezone, true)} (renouvelé automatiquement)</dd>
                    <dt>Autorisations (scopes)</dt>
                    <dd>
                      <div className="row wrap" style={{ gap: 5 }}>
                        {channel.scopes.length === 0 ? (
                          <span className="faint">—</span>
                        ) : (
                          channel.scopes.map((s) => (
                            <span key={s} className="tag-chip tag-chip-static mono">
                              {s.replace("https://www.googleapis.com/auth/", "")}
                            </span>
                          ))
                        )}
                      </div>
                    </dd>
                  </dl>

                  <div className="row wrap">
                    <button type="button" className="btn btn-blue" onClick={connectYoutube} disabled={connecting || (!simulation && !googleOk)}>
                      {connecting ? <span className="spinner" /> : <IconYoutube />}
                      {connecting ? "Redirection…" : "Reconnecter / remplacer la chaîne"}
                    </button>
                    <button type="button" className="btn btn-danger" onClick={disconnectYoutube} disabled={disconnecting}>
                      {disconnecting ? <span className="spinner" /> : <IconLogout />}
                      {disconnecting ? "Déconnexion…" : "Déconnecter"}
                    </button>
                  </div>
                  <div className="hint">
                    La déconnexion révoque le jeton auprès de Google et le supprime de la base. Vos vidéos YouTube ne sont jamais
                    supprimées.
                  </div>
                </>
              )}
            </div>
          </div>

          <div className="card">
            <div className="card-head">
              <div>
                <div className="card-title">Configuration Google Cloud / OAuth 2.0</div>
                <div className="card-sub">À faire une seule fois pour utiliser le mode réel (SIMULATION_MODE=false).</div>
              </div>
              {simulation ? (
                <span className="pill pill-sim">Simulation</span>
              ) : googleOk ? (
                <span className="pill pill-ok">
                  <span className="dot" />
                  Client OAuth détecté
                </span>
              ) : (
                <span className="pill pill-danger">
                  <span className="dot" />
                  Configuration manquante
                </span>
              )}
            </div>
            <div className="card-body stack" style={{ gap: 14 }}>
              {simulation ? (
                <div className="alert alert-info">
                  <IconAlert />
                  <div className="alert-body">
                    <strong>Mode simulation actif.</strong> Aucune configuration Google n&apos;est nécessaire : la connexion crée
                    une chaîne de démonstration et les envois sont factices (identifiants <code>sim…</code>). Pour passer au réel,
                    mettez <code>SIMULATION_MODE=false</code> dans <code>youtube_hub/.env</code>, renseignez les variables ci-dessous
                    et redémarrez le backend et le worker.
                  </div>
                </div>
              ) : null}

              {!simulation && !settings.google_configured ? (
                <div className="alert alert-error">
                  <IconAlert />
                  <div className="alert-body">
                    <strong>GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET manquants.</strong> Ajoutez-les dans{" "}
                    <code>youtube_hub/.env</code> puis redémarrez le backend et le worker.
                  </div>
                </div>
              ) : null}
              {!simulation && settings.google_configured && !settings.encryption_key_configured ? (
                <div className="alert alert-error">
                  <IconAlert />
                  <div className="alert-body">
                    <strong>TOKEN_ENCRYPTION_KEY manquant.</strong> Générez une clé avec{" "}
                    <code>python -m app.cli keygen</code> (dossier <code>backend</code>) puis ajoutez-la dans{" "}
                    <code>youtube_hub/.env</code>.
                  </div>
                </div>
              ) : null}

              <div className="field">
                <label className="label">URI de redirection autorisée (à déclarer dans Google Cloud Console)</label>
                <div className="copy-field">
                  <code>{settings.oauth_redirect_uri}</code>
                  <button type="button" className="btn btn-sm" onClick={() => copyText(settings.oauth_redirect_uri, "URI de redirection")}>
                    <IconCopy />
                    Copier
                  </button>
                </div>
              </div>

              <div className="field">
                <label className="label">URL publique de l&apos;application (APP_BASE_URL)</label>
                <div className="copy-field">
                  <code>{settings.app_base_url}</code>
                  <button type="button" className="btn btn-sm" onClick={() => copyText(settings.app_base_url, "URL publique")}>
                    <IconCopy />
                    Copier
                  </button>
                </div>
              </div>

              <div className="field">
                <label className="label">Scopes OAuth demandés</label>
                <div className="row wrap" style={{ gap: 6 }}>
                  {settings.oauth_scopes.map((s) => (
                    <span key={s} className="tag-chip tag-chip-static mono">
                      {s}
                    </span>
                  ))}
                </div>
                <div className="hint">
                  <code>youtube.upload</code> pour l&apos;envoi des vidéos et miniatures ; <code>youtube.force-ssl</code> pour
                  identifier la chaîne, lire le traitement, modifier les métadonnées, planifier/annuler.
                </div>
              </div>

              {!simulation ? (
                <ol className="setup-steps">
                  <li>
                    <strong>Activer l&apos;API :</strong> dans la{" "}
                    <a href="https://console.cloud.google.com/apis/library/youtube.googleapis.com" target="_blank" rel="noreferrer">
                      Google Cloud Console <IconExternal width={12} height={12} />
                    </a>
                    , activez « YouTube Data API v3 » sur le projet.
                  </li>
                  <li>
                    <strong>Créer un client OAuth « Application Web »</strong> (pas « Application de bureau ») dans{" "}
                    <a href="https://console.cloud.google.com/apis/credentials" target="_blank" rel="noreferrer">
                      Identifiants <IconExternal width={12} height={12} />
                    </a>
                    . Ajoutez l&apos;URI de redirection autorisée copiée ci-dessus (une ligne par environnement : local et
                    production).
                  </li>
                  <li>
                    <strong>Écran de consentement OAuth :</strong> ajoutez les scopes <code>youtube.upload</code> et{" "}
                    <code>youtube.force-ssl</code>. En mode « Testing », les refresh tokens expirent au bout de 7 jours : ajoutez
                    votre compte en testeur ou publiez l&apos;application en « Production » pour un fonctionnement durable.
                  </li>
                  <li>
                    <strong>Variables d&apos;environnement :</strong> renseignez <code>GOOGLE_CLIENT_ID</code>,{" "}
                    <code>GOOGLE_CLIENT_SECRET</code>, <code>GOOGLE_REDIRECT_URI</code> et <code>TOKEN_ENCRYPTION_KEY</code> dans{" "}
                    <code>youtube_hub/.env</code>, puis redémarrez le backend et le worker.
                  </li>
                  <li>
                    <strong>Connecter la chaîne :</strong> cliquez sur « Connecter YouTube » et acceptez l&apos;accès hors ligne
                    avec le compte propriétaire de la chaîne (les vidéos sont publiées sur la chaîne du compte connecté).
                  </li>
                </ol>
              ) : null}

              <div className="alert alert-info">
                <IconAlert />
                <div className="alert-body">
                  Les jetons OAuth (accès + rafraîchissement) sont chiffrés en base avec Fernet (<code>TOKEN_ENCRYPTION_KEY</code>)
                  et ne sont jamais renvoyés au navigateur ni écrits dans les logs. L&apos;état OAuth (<code>state</code>) est
                  à usage unique et expire au bout de 10 minutes.
                </div>
              </div>
            </div>
          </div>

          <div className="card">
            <div className="card-head">
              <div>
                <div className="card-title">Préférences</div>
                <div className="card-sub">Appliquées aux nouvelles publications et à l&apos;affichage des dates.</div>
              </div>
            </div>
            <div className="card-body stack" style={{ gap: 14 }}>
              {prefsError ? (
                <div className="alert alert-error">
                  <IconAlert />
                  <div className="alert-body">{prefsError}</div>
                </div>
              ) : null}
              <div className="form-grid">
                <div className="field">
                  <label className="label" htmlFor="pref-tz">
                    Fuseau horaire d&apos;affichage
                  </label>
                  <select
                    id="pref-tz"
                    className="select"
                    value={tz}
                    onChange={(e) => {
                      prefsDirty.current = true;
                      setTz(e.target.value);
                    }}
                  >
                    {!settings.timezones.includes(tz) && tz ? <option value={tz}>{tzLabel(tz)}</option> : null}
                    {settings.timezones.map((z) => (
                      <option key={z} value={z}>
                        {tzLabel(z)}
                      </option>
                    ))}
                  </select>
                  <div className="hint">Les dates sont stockées en UTC ; l&apos;interface et les conversions utilisent ce fuseau.</div>
                </div>
                <div className="field">
                  <label className="label" htmlFor="pref-privacy">
                    Visibilité par défaut
                  </label>
                  <select
                    id="pref-privacy"
                    className="select"
                    value={privacy}
                    onChange={(e) => {
                      prefsDirty.current = true;
                      setPrivacy(e.target.value as PrivacyStatus);
                    }}
                  >
                    {(Object.keys(PRIVACY_LABELS) as PrivacyStatus[]).map((p) => (
                      <option key={p} value={p}>
                        {PRIVACY_LABELS[p]}
                      </option>
                    ))}
                  </select>
                  <div className="hint">Une publication programmée est toujours envoyée en privé (règle YouTube).</div>
                </div>
                <div className="field">
                  <label className="label" htmlFor="pref-cat">
                    Catégorie par défaut
                  </label>
                  <select
                    id="pref-cat"
                    className="select"
                    value={categoryId}
                    onChange={(e) => {
                      prefsDirty.current = true;
                      setCategoryId(e.target.value);
                    }}
                  >
                    {settings.categories.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label className="label" htmlFor="pref-lang">
                    Langue par défaut
                  </label>
                  <select
                    id="pref-lang"
                    className="select"
                    value={language}
                    onChange={(e) => {
                      prefsDirty.current = true;
                      setLanguage(e.target.value);
                    }}
                  >
                    {!settings.languages.some((l) => l.code === language) ? <option value={language}>{language}</option> : null}
                    {settings.languages.map((l) => (
                      <option key={l.code} value={l.code}>
                        {l.name}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
              <div className="row wrap">
                <button type="button" className="btn btn-primary" onClick={savePreferences} disabled={savingPrefs}>
                  {savingPrefs ? <span className="spinner" /> : <IconCheck />}
                  {savingPrefs ? "Enregistrement…" : "Enregistrer les préférences"}
                </button>
                <span className="small muted">Fuseau actuel : {tzLabel(settings.timezone)}</span>
              </div>
            </div>
          </div>

          <div className="card">
            <div className="card-head">
              <div>
                <div className="card-title">
                  <IconDownload />
                  Importer l&apos;historique Buffer (CSV)
                </div>
                <div className="card-sub">
                  Archive tes anciennes publications dans la bibliothèque, sans jamais les modifier ni les renvoyer sur YouTube.
                </div>
              </div>
            </div>
            <div className="card-body stack" style={{ gap: 12 }}>
              <div className="file-card">
                <div className="file-card-icon">
                  <IconUpload />
                </div>
                <div className="file-card-info">
                  <div className="file-card-name">{csvName || "Aucun fichier sélectionné"}</div>
                  <div className="file-card-meta">
                    Colonnes reconnues : Title (ou Text), Description, Tags, YouTube URL, Published At · CSV UTF-8, max 5 Mo
                  </div>
                </div>
                <input ref={csvInputRef} type="file" accept=".csv,text/csv" className="sr-only" onChange={onCsvPicked} />
                <button type="button" className="btn btn-sm btn-blue" onClick={() => csvInputRef.current?.click()} disabled={csvBusy}>
                  {csvBusy ? <span className="spinner" /> : <IconUpload />}
                  {csvBusy ? "Import…" : "Choisir un CSV"}
                </button>
              </div>
              {csvResult ? (
                <div className="alert alert-success">
                  <IconCheck />
                  <div className="alert-body">
                    <strong>{csvResult.imported}</strong> publication(s) importée(s), <strong>{csvResult.skipped}</strong>{" "}
                    ignorée(s) (doublons ou lignes vides).{" "}
                    <Link href="/library">Voir la bibliothèque</Link>
                  </div>
                </div>
              ) : null}
              <div className="hint">
                L&apos;import est idempotent : un enregistrement déjà présent (même ID vidéo YouTube, ou même titre pour une ligne
                sans URL) est ignoré. Les vidéos avec une URL YouTube sont classées « Publiées » et ne peuvent pas être supprimées
                ni renvoyées.
              </div>
            </div>
          </div>
        </div>

        {/* ------------------------------------------------ RIGHT */}
        <div className="stack">
          <div className="card">
            <div className="card-head">
              <div>
                <div className="card-title">Quota YouTube (estimation locale)</div>
                <div className="card-sub">Journée côté API Google : {quota.date_pacific} ({quota.timezone})</div>
              </div>
            </div>
            <div className="card-body">
              <div className="quota-big">
                <div className="quota-number">
                  {quota.units_used.toLocaleString("fr-FR")}{" "}
                  <small>/ {quota.units_limit.toLocaleString("fr-FR")} unités</small>
                </div>
                <span className={`pill ${quotaPct >= 85 ? "pill-danger" : quotaPct >= 60 ? "pill-warn" : "pill-info"}`}>
                  {Math.round(quotaPct)} %
                </span>
              </div>
              <ProgressBar value={quotaPct} tone={quotaTone} />
              <div className="quota-stats">
                <div className="quota-stat">
                  <div className="k">Envois de vidéos aujourd&apos;hui</div>
                  <div className="v">
                    {quota.uploads_used} / {quota.uploads_limit}
                  </div>
                </div>
                <div className="quota-stat">
                  <div className="k">Appels API comptabilisés</div>
                  <div className="v">{totalCalls}</div>
                </div>
                <div className="quota-stat">
                  <div className="k">Unités restantes</div>
                  <div className="v">{quota.units_remaining.toLocaleString("fr-FR")}</div>
                </div>
                <div className="quota-stat">
                  <div className="k">Réinitialisation</div>
                  <div className="v" style={{ fontSize: 12.5 }}>
                    {formatDateTime(quota.reset_at, settings.timezone, true)}
                  </div>
                </div>
              </div>

              {methodRows.length > 0 ? (
                <table className="table mt-16">
                  <thead>
                    <tr>
                      <th>Méthode API</th>
                      <th className="num">Appels</th>
                      <th className="num">Unités</th>
                    </tr>
                  </thead>
                  <tbody>
                    {methodRows.map(([method, v]) => (
                      <tr key={method}>
                        <td>
                          <code>{method}</code>
                        </td>
                        <td className="num">{v.calls}</td>
                        <td className="num">{v.units.toLocaleString("fr-FR")}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <div className="muted small mt-16">Aucun appel API comptabilisé aujourd&apos;hui.</div>
              )}

              {quota.quota_errors.length > 0 ? (
                <div className="alert alert-error mt-16">
                  <IconAlert />
                  <div className="alert-body">
                    <strong>Refus de quota récents :</strong>
                    <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
                      {quota.quota_errors.slice(0, 5).map((e, i) => (
                        <li key={i} className="small">
                          <code>{e.method}</code> — HTTP {e.http_status ?? "?"} — {formatDateTime(e.at, settings.timezone, true)}
                        </li>
                      ))}
                    </ul>
                  </div>
                </div>
              ) : null}

              <div className="hint mt-12">{quota.note}</div>

              <details className="mt-12">
                <summary className="small muted" style={{ cursor: "pointer" }}>
                  Coûts estimés par méthode
                </summary>
                <table className="table mt-8">
                  <tbody>
                    {Object.entries(quota.costs).map(([m, u]) => (
                      <tr key={m}>
                        <td>
                          <code>{m}</code>
                        </td>
                        <td className="num">{u} unités</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </details>
            </div>
          </div>

          <div className="card">
            <div className="card-head">
              <div className="card-title">Système</div>
            </div>
            <div className="card-body">
              <dl className="kv">
                <dt>Mode d&apos;exécution</dt>
                <dd>
                  {simulation ? (
                    <span className="pill pill-sim">Simulation</span>
                  ) : (
                    <span className="pill pill-ok">
                      <span className="dot" />
                      Réel (API YouTube)
                    </span>
                  )}
                </dd>
                <dt>Worker d&apos;envoi</dt>
                <dd>
                  {workerAlive ? (
                    <span className="pill pill-ok">
                      <span className="dot" />
                      Actif
                    </span>
                  ) : (
                    <span className="pill pill-danger">
                      <span className="dot" />
                      Arrêté / sans battement
                    </span>
                  )}
                  {!workerAlive ? (
                    <div className="hint mt-4">
                      Lancez le worker (<code>python -m app.worker</code>) : sans lui, les vidéos restent « En file d&apos;attente ».
                    </div>
                  ) : null}
                </dd>
                <dt>Backend</dt>
                <dd>
                  {health ? (
                    <span>
                      {httpStatusOk ? "OK" : "Dégradé"} · version {health.version} · base {health.db ? "connectée" : "indisponible"}
                    </span>
                  ) : (
                    "—"
                  )}
                </dd>
                <dt>Chiffrement des jetons</dt>
                <dd>{settings.encryption_key_configured ? "Configuré (Fernet)" : "Non configuré"}</dd>
                <dt>Client Google OAuth</dt>
                <dd>{settings.google_configured ? "Configuré" : "Non configuré"}</dd>
                <dt>Taille max vidéo</dt>
                <dd>{settings.max_video_mb} Mo</dd>
                <dt>Taille max miniature</dt>
                <dd>{settings.max_thumbnail_mb} Mo</dd>
                <dt>Nettoyage source après envoi</dt>
                <dd>{settings.cleanup_source_after_upload ? "Oui (vidéo locale supprimée, miniature conservée)" : "Non"}</dd>
                <dt>URL publique</dt>
                <dd className="mono">{settings.app_base_url}</dd>
              </dl>
            </div>
          </div>

          <div className="card">
            <div className="card-head">
              <div className="card-title">Sécurité & session</div>
            </div>
            <div className="card-body stack" style={{ gap: 12 }}>
              {data.auth_required ? (
                <>
                  <div className="alert alert-success">
                    <IconCheck />
                    <div className="alert-body">
                      Interface protégée par le mot de passe administrateur (<code>ADMIN_PASSWORD</code>). Cookie de session
                      HttpOnly signé (HMAC), SameSite=Lax.
                    </div>
                  </div>
                  <button
                    type="button"
                    className="btn btn-danger"
                    onClick={async () => {
                      await logout();
                      toast.info("Déconnecté de l'interface.");
                    }}
                    style={{ alignSelf: "flex-start" }}
                  >
                    <IconLogout />
                    Se déconnecter de l&apos;interface
                  </button>
                </>
              ) : (
                <div className="alert alert-warn">
                  <IconAlert />
                  <div className="alert-body">
                    <strong>Aucun mot de passe administrateur.</strong> <code>ADMIN_PASSWORD</code> est vide : l&apos;interface
                    est accessible sans authentification. Réservez ce mode au développement local et définissez{" "}
                    <code>ADMIN_PASSWORD</code> avant toute exposition en ligne (voir <code>.env.example</code>).
                  </div>
                </div>
              )}
              <div className="hint">
                Authentification OAuth : <code>state</code> à usage unique (10 min), jetons chiffrés, aucun secret dans le
                navigateur ni dans les logs. Les vidéos publiées sur YouTube ne sont jamais supprimées par la plateforme.
              </div>
            </div>
          </div>
        </div>
      </div>
    </>
  );
}
