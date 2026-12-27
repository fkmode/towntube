# TownTube — plateforme personnelle de publication YouTube

TownTube remplace Buffer/Publer pour la publication YouTube : il parle **directement à l'API officielle YouTube Data v3** (OAuth 2.0 Google), sans intermédiaire. Le workflow historique Buffer/TikTok du dépôt (`bounce/`, `.claude/skills/publish-in-this-town/`, etc.) n'est pas modifié et reste utilisable en parallèle.

## Sommaire

- [Fonctionnalités](#fonctionnalités)
- [Architecture](#architecture)
- [Démarrage local](#démarrage-local)
- [Mode simulation / mode réel](#mode-simulation--mode-réel)
- [Google Cloud / OAuth 2.0](#google-cloud--oauth-20)
- [Configuration `.env`](#configuration-env)
- [Workflow d'une publication](#workflow-dune-publication)
- [Sécurité](#sécurité)
- [Quota YouTube](#quota-youtube)
- [Import historique Buffer (CSV)](#import-historique-buffer-csv)
- [Tests](#tests)
- [Hébergement gratuit sans carte (Render + Neon)](#hébergement-gratuit-sans-carte-render--neon)
- [Docker / production Oracle Cloud](#docker--production-oracle-cloud)
- [Limites connues](#limites-connues)

---

## Fonctionnalités

- **Tableau de bord** : compteurs par statut, activité récente, chaîne connectée, prochaines publications, quota du jour, état du worker.
- **Calendrier** : vues mois et semaine, glisser-déposer d'une vidéo programmée pour la replanifier (l'heure locale est conservée, mise à jour via `videos.update` et nouveau `publishAt`).
- **Bibliothèque** : vidéos envoyées/publiées, miniatures, historique importé, retry de miniature.
- **Nouvelle publication** : dépôt vidéo (streaming vers le disque, jamais chargée en RAM), miniature optionnelle, titre/description/tags validés aux limites YouTube, catégorie, langue, visibilité ou programmation.
- **Publications** : onglets Toutes / Brouillons / Programmées / En cours / Publiées / Échecs, recherche, édition, annulation, relance, suppression des seuls brouillons locaux.
- **Paramètres** : connexion/déconnexion YouTube, checklist Google Cloud, préférences (fuseau `America/Port-au-Prince` par défaut, visibilité/catégorie/langue par défaut), quota, état système, import CSV, session.
- **Sécurité** : mot de passe admin unique (`ADMIN_PASSWORD`), cookie HttpOnly signé, état OAuth `state` à usage unique (10 min), jetons chiffrés Fernet, aucun secret dans le navigateur ou les logs.
- **Worker séparé** : file de tâches persistée en base (leases, backoff exponentiel, reprise après redémarrage, `SKIP LOCKED` sur PostgreSQL).
- **Upload resumable** : `videos.insert` par blocs (8 Mo par défaut, multiple de 256 Ko), position et session persistées après chaque bloc, interrogation de l'offset réel chez Google en cas de reprise, garde anti-doublon si un `youtube_video_id` existe déjà.
- **Traitement** : suivi de `processingDetails.processingStatus` jusqu'à `succeeded` avant toute autre action.
- **Miniatures isolées** : `thumbnails.set` uniquement après `succeeded` ; un échec de miniature ne fait **jamais** échouer la vidéo ni ne relance d'upload. Boutons « Réessayer la miniature » et « Remplacer la miniature ».
- **Programmation officielle** : `privacyStatus=private` + `publishAt` ISO 8601 UTC ; date affichée et saisie dans le fuseau configuré (`America/Port-au-Prince` par défaut), stockée en UTC. Annulation = `videos.update` privé sans `publishAt` (la vidéo n'est pas supprimée).
- **Jamais de suppression de vidéo YouTube** : la plateforme ne supprime aucune vidéo en ligne ; la suppression locale n'est autorisée que pour les brouillons sans vidéo YouTube.
- **Nettoyage** : la vidéo source locale est supprimée après confirmation de l'envoi (`CLEANUP_SOURCE_AFTER_UPLOAD=true`), la miniature est conservée.
- **Simulation** : `SIMULATION_MODE=true` exécute tout le pipeline (y compris OAuth, upload, traitement, miniatures, programmation) avec un client factice, sans aucune requête Google.

## Architecture

```
Navigateur (Next.js 16 / React 19, thème sombre, FR)
        │  HTTPS
        ▼
   Caddy (TLS auto)  ── /api/* ──▶  FastAPI (backend, port 8000)  ──▶  PostgreSQL
        │                                   │  (métadonnées, file jobs,
        └── /* ─────▶  Frontend Next.js     │   jetons chiffrés, quota)
                                            ▼
                                    Worker (processus séparé)
                                            │  videos.insert resumable
                                            │  videos.list (processing)
                                            │  thumbnails.set
                                            │  videos.update / videos.list
                                            ▼
                                  Google / YouTube Data API v3
```

- **Backend** : `backend/app/` — FastAPI, SQLAlchemy 2, PostgreSQL (prod) / SQLite (local & tests).
- **Worker** : `backend/app/worker.py` — `python -m app.worker`, même image Docker que le backend.
- **Frontend** : `frontend/` — Next.js 16 (App Router), sortie `standalone` activée dans l'image Docker (`NEXT_STANDALONE=1`) ou export statique (`NEXT_STATIC_EXPORT=1`, servi par FastAPI en mode un seul service), CSS personnalisé.
- **Trois façons de déployer le même code** : local (SQLite + 3 processus), Docker Compose / Oracle Cloud (PostgreSQL + worker séparé + Caddy), ou un seul service gratuit sans carte sur Render + Neon (`EMBED_WORKER=true`, `SERVE_STATIC_DIR`, `Dockerfile.render`, `render.yaml`).
- **Stockage** : volume `/data/storage` (`uploads/`, `thumbnails/`, `parts/` temporaires nettoyés).

### Statuts

`DRAFT` → `QUEUED` → `UPLOADING` → `PROCESSING` → `SCHEDULED` → `PUBLISHED`, plus `FAILED` et `CANCELLED`.

### Endpoints API principaux

| Méthode | Route | Rôle |
|---|---|---|
| GET | `/api/health` | Santé (public) |
| GET | `/api/auth/session` | État de session (public) |
| POST | `/api/auth/login`, `/api/auth/logout` | Session admin |
| GET | `/api/auth/google/login` | Démarre OAuth Google (`authorize_url`) |
| GET | `/api/auth/google/callback` | Retour Google (state + échange code) |
| GET/POST | `/api/publications` | Liste / création (multipart vidéo + miniature) |
| GET/PATCH/DELETE | `/api/publications/{id}` | Détail / édition / suppression brouillon |
| POST | `/api/publications/{id}/queue` | Mise en file (`now` ou `schedule` + `publish_at`) |
| POST | `/api/publications/{id}/cancel` | Annulation / retrait programmation |
| POST | `/api/publications/{id}/retry` | Relance après échec |
| POST | `/api/publications/{id}/retry-thumbnail` | Relance uniquement la miniature |
| POST | `/api/publications/{id}/thumbnail` | Remplace la miniature (sans renvoyer la vidéo) |
| GET | `/api/publications/{id}/video`, `/thumbnail` | Fichiers locaux |
| GET/PATCH | `/api/settings` | Réglages, chaîne, quota, worker |
| POST | `/api/youtube/disconnect` | Révocation + suppression des jetons |
| GET | `/api/dashboard`, `/api/quota` | Tableau de bord, quota |
| POST | `/api/import/buffer-csv` | Import historique CSV |

Documentation interactive : `/api/docs` (Swagger).

## Démarrage local

Prérequis : Python 3.12+ (testé 3.13), Node.js 22+ (testé 25), npm.

### 1. Backend

```bash
cd youtube_hub/backend
python -m venv .venv
# Windows Git Bash :
.venv/Scripts/python.exe -m pip install -r requirements.txt
# Linux/macOS : .venv/bin/python -m pip install -r requirements.txt
```

Le fichier `youtube_hub/.env` (copié depuis `.env.example`) est lu automatiquement. Pour un démarrage local :

```dotenv
SIMULATION_MODE=true
ADMIN_PASSWORD=            # vide = pas de connexion en local
DATABASE_URL=sqlite:///./data/towntube.db
STORAGE_PATH=./storage
```

Puis :

```bash
cd youtube_hub/backend
.venv/Scripts/python.exe -m app.cli init-db        # crée les tables
.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Dans un **second terminal** (worker séparé, indispensable pour que la file avance) :

```bash
cd youtube_hub/backend
.venv/Scripts/python.exe -m app.worker
```

### 2. Frontend

```bash
cd youtube_hub/frontend
npm install
npm run dev            # http://localhost:3000
```

En développement, Next.js redirige `/api/*` vers `http://127.0.0.1:8000` (`BACKEND_URL`). Ouvrez **http://localhost:3000**.

### 3. Production locale (build)

```bash
cd youtube_hub/frontend
npm run build
npm run start          # http://localhost:3000
```

## Mode simulation / mode réel

| | Simulation (`SIMULATION_MODE=true`) | Réel (`SIMULATION_MODE=false`) |
|---|---|---|
| Requêtes Google | Aucune (client factice) | API officielle YouTube Data v3 |
| OAuth | Chaîne de démonstration immédiate | Consentement Google réel |
| Identifiants vidéo | `sim…`, URL `simulation://video/…` | IDs YouTube réels, `https://youtu.be/…` |
| Quota | 0 unité consommée | Estimation locale comptabilisée |
| Risque | Nul | Publication réelle sur votre chaîne |

En simulation, l'état de la fausse chaîne (vidéos, confidentialité, `publishAt`, modifications) est conservé dans `STORAGE_PATH/sim_state.json` : le comportement reste cohérent entre l'API, le worker et les redémarrages. Supprimez ce fichier pour repartir de zéro.

Pour passer au réel : renseignez `SIMULATION_MODE=false`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI`, `TOKEN_ENCRYPTION_KEY` dans `youtube_hub/.env`, redémarrez backend et worker, puis Paramètres → Connecter YouTube. Les confirmations navigateur demandent une validation explicite avant tout envoi public/programmé.

## Google Cloud / OAuth 2.0

1. Activer **YouTube Data API v3** dans [Google Cloud Console](https://console.cloud.google.com/apis/library/youtube.googleapis.com).
2. Écran de consentement OAuth (Externe) : ajouter les scopes `youtube.upload` et `youtube.force-ssl` ; ajouter votre compte en testeur, ou publier l'application en Production (sinon le refresh token expire au bout de 7 jours en mode Testing).
3. Créer un identifiant OAuth de type **Application Web** avec les URI de redirection :
   - `http://localhost:3000/api/auth/google/callback`
   - `https://VOTRE_DOMAINE/api/auth/google/callback`
4. Renseigner `.env` :

```dotenv
GOOGLE_CLIENT_ID=...
GOOGLE_CLIENT_SECRET=...
GOOGLE_REDIRECT_URI=http://localhost:3000/api/auth/google/callback
TOKEN_ENCRYPTION_KEY=...       # généré par : python -m app.cli keygen
```

L'ancien `youtube_token.json` du dossier `publish-in-this-town` (scope `youtube.upload` seul) n'est pas réutilisé : un nouveau consentement complet est nécessaire.

## Configuration `.env`

Le modèle complet commenté est dans [`.env.example`](.env.example). Les variables principales :

| Variable | Défaut | Rôle |
|---|---|---|
| `APP_BASE_URL` | `http://localhost:3000` | URL publique (redirections OAuth, liens) |
| `ADMIN_PASSWORD` | vide | Mot de passe admin (vide = auth désactivée, local uniquement) |
| `SESSION_SECRET` | dérivé de la clé Fernet | Signature HMAC du cookie `tt_session` |
| `TOKEN_ENCRYPTION_KEY` | vide | Clé Fernet pour chiffrer les jetons OAuth |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | vide | Client OAuth « Application Web » |
| `GOOGLE_REDIRECT_URI` | `http://localhost:3000/api/auth/google/callback` | URI de redirection déclarée chez Google |
| `DATABASE_URL` | `sqlite:///./youtube_hub.db` | SQLite ou PostgreSQL (`postgresql://…` Neon accepté tel quel, converti en `postgresql+psycopg://…`) |
| `STORAGE_PATH` | `youtube_hub/storage` | Dossier des vidéos/miniatures (`/data/storage` en Docker) |
| `SIMULATION_MODE` | `false` | Client YouTube factice |
| `CLEANUP_SOURCE_AFTER_UPLOAD` | `true` | Supprime la vidéo source locale après envoi confirmé |
| `MAX_VIDEO_BYTES` / `MAX_THUMBNAIL_BYTES` | 2 Go / 2 Mo | Limites d'envoi |
| `UPLOAD_CHUNK_SIZE` | 8 Mo | Taille des blocs resumable (multiple de 256 Ko) |
| `DAILY_QUOTA_UNITS` / `DAILY_UPLOAD_LIMIT` | 10000 / 100 | Plafonds locaux configurables |
| `WORKER_HEARTBEAT_FILE` | vide | Fichier touché par le worker (healthcheck Docker) |
| `EMBED_WORKER` | `false` | `true` = worker dans un thread du processus API (hébergement un seul service, Render) |
| `SERVE_STATIC_DIR` | vide | Dossier de l'export statique Next.js servi par FastAPI (ex. `/app/static`) |
| `DOMAIN` / `ACME_EMAIL` | — | Utilisés par Caddy / docker-compose |

## Workflow d'une publication

1. Le navigateur envoie la vidéo en flux au backend → écrite par blocs dans `storage/uploads` (jamais en RAM), validation de type/taille, miniature contrôlée avec Pillow (JPEG/PNG, max 2 Mo).
2. La publication est créée en `DRAFT` (idempotence via `client_token`).
3. « Publier » / « Programmer » → `QUEUED` + tâche `UPLOAD` persistée.
4. Le worker prend la tâche (`UPLOADING`) : `videos.insert` resumable, offset enregistré après chaque bloc.
5. Fin d'upload → `PROCESSING` + tâche `PROCESS` : `videos.list(part=processingDetails,status,snippet)` jusqu'à `succeeded`.
6. Puis `SCHEDULED` (si `publishAt` futur) ou `PUBLISHED` ; la tâche `THUMBNAIL` envoie la miniature (`thumbnails.set`).
7. Pour une vidéo programmée, le worker vérifie à l'heure prévue que YouTube l'a bien passée publique (`STATUS_SYNC` → `PUBLISHED`), sinon réessaie sans jamais renvoyer la vidéo.
8. Après confirmation de l'envoi, la vidéo source locale est supprimée (miniature conservée).
9. Toute modification ultérieure (titre, description, tags, visibilité, date) d'une vidéo déjà sur YouTube passe par `videos.update` — jamais par un nouvel upload.

## Sécurité

- Cookie de session `tt_session` : HttpOnly, SameSite=Lax, Secure automatique si `APP_BASE_URL` est en HTTPS ; signature HMAC-SHA256.
- Jetons OAuth chiffrés en base avec Fernet (`TOKEN_ENCRYPTION_KEY`), jamais exposés par l'API ni journalisés.
- `state` OAuth stocké en base, à usage unique, expiration 10 minutes, vérifié au callback.
- Téléversements limités (taille, type, extension), miniatures revalidées (image réelle, format, poids), noms de fichiers aléatoires.
- En-têtes de sécurité et HTTPS gérés par Caddy en production.
- Aucune suppression de vidéo YouTube n'est possible depuis la plateforme.

## Quota YouTube

Estimation locale dans `api_usage` (ignorée en simulation) : `videos.insert` 1600 unités, `videos.update` 50, `thumbnails.set` 50, `videos.list` 1, `channels.list` 1. Les appels en échec comptent 0 unité et sont tracés comme erreurs de quota. Journée comptée selon le fuseau API de Google (`America/Los_Angeles`). Plafonds locaux configurables (`DAILY_QUOTA_UNITS=10000`, `DAILY_UPLOAD_LIMIT=100`) ; en cas de quota dépassé, le worker attend la réinitialisation et réessaie automatiquement. Cette estimation ne remplace pas le quota réel géré par Google.

## Import historique Buffer (CSV)

Paramètres → « Importer l'historique Buffer (CSV) » (ou `python -m app.cli import-csv fichier.csv`). Colonnes reconnues (insensibles à la casse, espaces/`-` → `_`) : `Title` (ou `Text`), `Description`, `Tags`, `YouTube URL` (ou `Link`/`URL`), `YouTube Video ID`, `Published At`. L'import est idempotent (doublon = même ID vidéo, ou même titre pour une ligne sans URL). Les lignes avec URL/ID sont classées `PUBLISHED` et ne peuvent être ni supprimées ni renvoyées.

## Tests

```bash
cd youtube_hub/backend
.venv/Scripts/python.exe -m pip install -r requirements-dev.txt
.venv/Scripts/python.exe -m pytest -q -p no:warnings
```

35 tests couvrent : validation `state`, expiration, échange de code et identification de chaîne, refresh/révocation des jetons, upload privé, progression, métadonnées persistées, envoi de miniature, programmation, reprise après interruption/redémarrage, réponse finale perdue sans doublon, échec non retryable + relance, quota dépassé, échec de miniature isolé, édition de titre via `videos.update`, annulation de programmation, import CSV, sécurité API (mot de passe, session, validation des fichiers), le mode simulation de bout en bout, et le mode « un seul service » (export statique servi par FastAPI + worker intégré qui traite une publication puis s'arrête proprement), et la normalisation de `DATABASE_URL` (chemins SQLite + URL PostgreSQL Neon/libpq routées vers psycopg 3).

Frontend : `cd youtube_hub/frontend && npm run typecheck && npm run build` (ou `NEXT_STATIC_EXPORT=1 npm run build` pour l'export statique dans `frontend/out/`).

## Hébergement gratuit sans carte (Render + Neon)

Pour tourner 24 h/24 sans PC allumé et **sans carte bancaire** : un seul service web gratuit sur **Render** (interface + API + worker intégré) et une base PostgreSQL gratuite sur **Neon**.

- `Dockerfile.render` : construit l'export statique Next.js (`NEXT_STATIC_EXPORT=1`) et l'image Python qui le sert avec l'API sur le même domaine (`SERVE_STATIC_DIR=/app/static`, `EMBED_WORKER=true`, écoute sur `$PORT`).
- `render.yaml` : Blueprint Render (plan `free`, région `virginia`, health check `/api/health`, variables à renseigner à la création).
- Worker intégré : même file de tâches persistée en base, mêmes leases/backoff/heartbeat/reprise que le worker séparé ; démarré et arrêté proprement par le cycle de vie FastAPI.
- Disque local temporaire (`/tmp/towntube-storage`) : la vidéo source est supprimée après envoi confirmé ; un redémarrage pendant un upload impose de recréer cette publication.
- Service gratuit endormi après 15 min sans trafic → ping gratuit toutes les 5–10 min sur `/api/health` (cron-job.org) pour que les publications programmées partent à l'heure.
- Pas de domaine à acheter : l'URL `https://<service>.onrender.com` fournie par Render sert d'URI de redirection Google OAuth.

Guide complet pas à pas : **[`docs/RENDER_NEON.md`](docs/RENDER_NEON.md)**.

## Docker / production Oracle Cloud

- `docker-compose.yml` : `db` (PostgreSQL 16, non exposé), `backend` (FastAPI), `worker` (processus séparé), `frontend` (Next.js standalone), `caddy` (HTTPS automatique). Volumes persistants : `pgdata`, `storage_data`, `caddy_data`.
- Images multi-étapes compatibles **amd64 et arm64** (Oracle A1).
- `deploy/Caddyfile` : `/api/*` → backend, reste → frontend.
- `deploy/backup.sh` : dump PostgreSQL + archive du stockage, rotation automatique.
- Guide pas à pas : **[`docs/ORACLE_CLOUD.md`](docs/ORACLE_CLOUD.md)**.

## Limites connues

- Application **mono-utilisateur** (un mot de passe admin, une chaîne YouTube connectée).
- La détection de quota est une **estimation locale** ; en cas de dépassement réel, Google renvoie 403 et le worker attend le reset.
- Les vidéos avec une URL/ID importées de Buffer ne sont pas ré-uploadées ni supprimées ; leurs miniatures historiques ne sont pas récupérées.
- En mode OAuth « Testing », le refresh token expire après 7 jours → publier l'application en Production.
- Les miniatures personnalisées nécessitent une chaîne autorisée par YouTube (vérification du compte) ; en cas de refus, la vidéo reste publiée et la miniature peut être réessayée/remplacée.
- SQLite convient au développement local ; la production doit utiliser PostgreSQL (fourni par `docker-compose.yml`, ou Neon pour Render).
- En hébergement Render gratuit : mise en veille sans ping, redémarrage ~1 min, 512 Mo de RAM, disque temporaire (voir `docs/RENDER_NEON.md`).
