# Déploiement gratuit sans carte — Render + Neon

Guide pas à pas pour mettre TownTube en ligne 24 h/24 **sans carte bancaire** et **sans laisser ton PC allumé**.

```
Navigateur ──HTTPS──▶ https://<ton-service>.onrender.com   (Render, service web unique)
                          ├── /            interface Next.js (export statique)
                          ├── /api/*       API FastAPI
                          ├── worker       thread intégré (EMBED_WORKER=true)
                          └── PostgreSQL   base hébergée chez Neon (DATABASE_URL)
                                                │
                                                ▼
                                        Google / YouTube Data API
```

- **Render** (offre Free, aucune carte) : un seul service web Docker construit depuis `Dockerfile.render`. Il sert l'interface, l'API et fait tourner le worker dans le même processus. Le disque local est **temporaire** (`STORAGE_PATH=/tmp/towntube-storage`).
- **Neon** (offre Free, aucune carte, sans expiration) : la base PostgreSQL qui garde les publications, la file de tâches, les réglages et les jetons YouTube chiffrés. Rien de tout ça n'est perdu quand Render s'endort ou redémarre.
- Le HTTPS et l'adresse `*.onrender.com` sont fournis par Render : **pas besoin de DuckDNS ni d'Oracle**.

> Limites à connaître avant de commencer : le service Render gratuit s'endort après 15 min sans visite (réveil ≈ 1 min) → on le garde éveillé avec un ping gratuit (§5). Si Render redémarre **pendant** l'envoi d'une vidéo (déploiement, crash), cette vidéo pas encore partie sur YouTube est perdue et doit être recréée. 512 Mo de RAM / 0,1 CPU.

---

## 0. Ce qu'il te faut

- Un compte **GitHub** gratuit (pour le code).
- Un compte **Render** créé via GitHub (bouton « Sign in with GitHub »).
- Un compte **Neon** (via GitHub ou e-mail).
- Plus tard, pour le vrai YouTube : un projet Google Cloud avec un client OAuth **Application Web** (§6).

Aucune carte bancaire n'est demandée par ces trois services.

---

## 1. Créer la base de données Neon

1. Va sur [neon.com](https://neon.com) → **Sign up** → **Create project**.
   - Nom : `towntube`
   - Version Postgres : celle par défaut
   - Région : **AWS us-east-1 (N. Virginia)** (la plus proche de Render `virginia`)
2. Ouvre le projet → **Connect** (ou *Connection string*).
3. Choisis l'hôte **Pooled connection** (recommandé pour un petit service qui s'endort) et copie la chaîne, qui ressemble à :

   ```text
   postgresql://neondb_owner:MOT_DE_PASSE@ep-xxxxxx-pooler.us-east-1.aws.neon.tech/neondb?sslmode=require
   ```

4. Colle-la telle quelle comme valeur de `DATABASE_URL` (à garder secrète). TownTube accepte le format Neon brut `postgresql://...` et sélectionne automatiquement le pilote `psycopg` 3 ; l'ancienne forme `postgresql+psycopg://...` reste valable. Garde les éventuels paramètres supplémentaires (`&channel_binding=require`, etc.).

   ```text
   postgresql://neondb_owner:MOT_DE_PASSE@ep-xxxxxx-pooler.us-east-1.aws.neon.tech/neondb?sslmode=require
   ```

   > Le dossier `youtube_hub/` est déjà relié au projet Neon `little-thunder-82079609` (branche `production`) via `neon init` : `.neon`, `neon.ts`, `package.json`, `package-lock.json` et les variables `DATABASE_URL`, `DATABASE_URL_UNPOOLED`, `NEON_BRANCH`, `NEON_BRANCH_ID` dans `.env`. Les tables sont déjà créées dans Neon.

> Les tables sont créées automatiquement au premier démarrage de TownTube. Si le mot de passe Neon contient des caractères spéciaux (`@ : / # ? %`), utilise l'encodage URL ou régénère un mot de passe alphanumérique dans Neon.

---

## 2. Mettre `youtube_hub` sur GitHub

Le dossier `youtube_hub/` devient **son propre dépôt** (privé). Dans Git Bash, à la racine de `town-story-engine-main` :

```bash
cd youtube_hub
git init -b main
git add .
git status          # vérifie que .env, backend/.venv, frontend/node_modules, data/ et storage/ n'y sont PAS
git commit -m "TownTube"
```

Crée ensuite un dépôt **vide et privé** nommé `towntube` sur [github.com/new](https://github.com/new) (ne coche ni README ni .gitignore), puis :

```bash
git remote add origin https://github.com/TON_COMPTE/towntube.git
git push -u origin main
```

> `render.yaml`, `Dockerfile.render`, `.dockerignore`, `backend/`, `frontend/` sont à la racine de ce dépôt. Le `.gitignore` exclut déjà les secrets et les dossiers lourds.

---

## 3. Créer le service sur Render

### Option A — Blueprint (recommandé, 3 clics)

1. [dashboard.render.com](https://dashboard.render.com) → **New +** → **Blueprint**.
2. Choisis le dépôt `towntube` (autorise Render à le lire si demandé).
3. Render lit `render.yaml` et propose le service **towntube** (plan **Free**, région Virginie).
4. Renseigne les variables demandées :

   | Variable | Valeur |
   |---|---|
   | `DATABASE_URL` | la chaîne Neon transformée (§1) |
   | `TOKEN_ENCRYPTION_KEY` | générée sur ton PC (commande ci-dessous) |
   | `ADMIN_PASSWORD` | un mot de passe long et unique pour ouvrir l'interface |
   | `APP_BASE_URL` | `https://<nom-du-service>.onrender.com` |
   | `SIMULATION_MODE` | `true` pour le premier test (aucune clé Google requise) |

   Pour générer la clé de chiffrement (une seule fois, garde-la précieusement) :

   ```bash
   cd youtube_hub/backend
   .venv/Scripts/python.exe -m app.cli keygen
   ```

   > Si le nom `towntube` est déjà pris sur Render, Render te demande d'en choisir un autre : prends par ex. `towntube-tonpseudo` et mets `APP_BASE_URL=https://towntube-tonpseudo.onrender.com`. Tu peux aussi modifier `name:` dans `render.yaml` avant de pousser.

5. Clique sur **Apply** / **Deploy**. Le premier build prend 3 à 6 minutes (installation npm, export Next.js, installation Python).

### Option B — Création manuelle (équivalent)

**New +** → **Web Service** → dépôt `towntube` → puis :

- **Runtime** : Docker
- **Dockerfile Path** : `./Dockerfile.render`
- **Docker Context** : `.`
- **Instance Type** : Free
- **Health Check Path** : `/api/health`
- **Auto-Deploy** : Yes
- **Environment variables** :

  ```dotenv
  APP_ENV=production
  EMBED_WORKER=true
  SERVE_STATIC_DIR=/app/static
  STORAGE_PATH=/tmp/towntube-storage
  WORKER_POLL_SECONDS=2
  CORS_ORIGINS=
  SESSION_SECRET=<chaîne aléatoire longue, ou laisser Render la générer>
  DATABASE_URL=postgresql+psycopg://...neon.tech/neondb?sslmode=require
  TOKEN_ENCRYPTION_KEY=<sortie de app.cli keygen>
  ADMIN_PASSWORD=<mot de passe long>
  APP_BASE_URL=https://<nom-du-service>.onrender.com
  SIMULATION_MODE=true
  ```

---

## 4. Vérifier le déploiement

1. Ouvre `https://<nom-du-service>.onrender.com` : la page de connexion TownTube s'affiche → connecte-toi avec `ADMIN_PASSWORD`.
2. Ouvre `https://<nom-du-service>.onrender.com/api/health` : tu dois voir

   ```json
   {"status":"ok","db":true,"worker_alive":true,"simulation_mode":true,"version":"1.0.0"}
   ```

   - `db: true` → Neon est bien joint.
   - `worker_alive: true` → le worker intégré tourne (attends quelques secondes après le démarrage s'il est encore à `false`).
3. En mode simulation : **Paramètres → Connecter YouTube** (chaîne de démonstration), puis crée une publication de test avec une miniature et une programmation. Elle doit passer par `EN FILE → ENVOI → TRAITEMENT → PROGRAMMÉE`, avec miniature « envoyée » et vidéo source nettoyée.

---

## 5. Garder le service éveillé (gratuit)

Render endort un service gratuit après **15 minutes sans trafic entrant** ; au réveil il faut ≈ 1 min. Sans rien faire, les publications programmées la nuit ne partiraient pas à l'heure. Solution : un ping HTTP gratuit toutes les 5 à 10 minutes.

1. Crée un compte gratuit sur [cron-job.org](https://cron-job.org) (aucune carte).
2. **Create cronjob** :
   - URL : `https://<nom-du-service>.onrender.com/api/health`
   - Schedule : toutes les **5 minutes** (ou 10 minutes)
   - Timeout : 30 s
3. Enregistre. Le ping compte comme du trafic entrant et empêche la mise en veille.

> 750 heures gratuites/mois ≈ un service éveillé 24 h/24 (744 h). Ne crée pas d'autre service web gratuit sur le même espace de travail. Un service endormi ne consomme pas d'heures, mais rate ses échéances : le ping est important.
> Alternative : UptimeRobot (monitor HTTP toutes les 5 min).

---

## 6. Passer au vrai YouTube

1. **Google Cloud Console** : active **YouTube Data API v3**, configure l'écran de consentement (scopes `youtube.upload` et `youtube.force-ssl`), crée un identifiant OAuth de type **Application Web** avec l'URI de redirection :

   ```text
   https://<nom-du-service>.onrender.com/api/auth/google/callback
   ```

   (Tu peux aussi y ajouter `http://localhost:3000/api/auth/google/callback` pour tes tests locaux.)
2. **Render → ton service → Environment** : modifie / ajoute

   ```dotenv
   SIMULATION_MODE=false
   GOOGLE_CLIENT_ID=....apps.googleusercontent.com
   GOOGLE_CLIENT_SECRET=GOCSPX-...
   GOOGLE_REDIRECT_URI=https://<nom-du-service>.onrender.com/api/auth/google/callback
   ```

   (`APP_BASE_URL` reste `https://<nom-du-service>.onrender.com`.) Enregistre → Render redéploie automatiquement (~2–4 min).
3. Ouvre le site → **Paramètres → Connecter YouTube** → choisis le compte propriétaire de la chaîne → reviens sur Paramètres : la chaîne réelle doit s'afficher.
4. Premier test réel conseillé : une petite vidéo **privée**, avec miniature, publiée immédiatement. Vérifie qu'elle apparaît dans YouTube Studio et que `thumbnail_status` passe à « envoyée ».

> En mode « Testing » de l'écran de consentement Google, le refresh token expire au bout de 7 jours → publie l'application en **Production** pour un fonctionnement durable.

---

## 7. Sauvegardes

- Les données utiles sont dans **Neon** (les vidéos sont sur YouTube). Neon conserve un historique de restauration sur l'offre gratuite ; tu peux aussi faire un export manuel depuis ton PC si `pg_dump` est installé :

  ```bash
  pg_dump "postgresql://neondb_owner:MOT_DE_PASSE@ep-xxxxxx.us-east-1.aws.neon.tech/neondb?sslmode=require" -Fc -f towntube-$(date +%F).dump
  ```

- Garde `TOKEN_ENCRYPTION_KEY` et le `.env` de côté (gestionnaire de mots de passe) : sans cette clé, les jetons OAuth en base ne sont pas déchiffrables (il suffirait alors de reconnecter YouTube).

---

## 8. Mettre à jour TownTube

```bash
cd youtube_hub
git add -A
git commit -m "Mise à jour"
git push
```

Render reconstruit et redéploie automatiquement. Les variables d'environnement et la base Neon ne changent pas.

---

## 9. Dépannage

| Symptôme | Piste |
|---|---|
| Premier chargement très lent (≈ 1 min) | Service endormi → mets en place le ping cron-job.org (§5). |
| Build Render en échec | Vérifie que `render.yaml`, `Dockerfile.render` et les dossiers `backend/` + `frontend/` sont bien à la **racine** du dépôt GitHub ; consulte les logs de build. |
| `/api/health` affiche `"db": false` ou erreur 500 | `DATABASE_URL` doit être la chaîne Neon (`postgresql://...` ou `postgresql+psycopg://...`) avec `?sslmode=require` ; mot de passe encodé si caractères spéciaux ; base Neon réveillée (quelques secondes après 5 min d'inactivité). |
| `/api/health` affiche `"worker_alive": false` | Attends 10 s après le démarrage ; vérifie les logs Render (`worker started ... embedded`). |
| Page blanche / 404 sur l'interface | Vérifie `SERVE_STATIC_DIR=/app/static` et que le build frontend a réussi dans les logs. |
| `redirect_uri_mismatch` chez Google | L'URI `https://<service>.onrender.com/api/auth/google/callback` doit être **exactement** dans le client OAuth Web, et identique à `GOOGLE_REDIRECT_URI` et `APP_BASE_URL`. |
| Connexion YouTube perdue après 7 jours | Application OAuth en mode « Testing » → la publier en Production (§6). |
| Vidéo en échec après un redémarrage en plein envoi | Disque Render temporaire : la vidéo source locale a disparu → recrée la publication. Une vidéo déjà envoyée sur YouTube n'est jamais perdue ni renvoyée. |
| Miniature en échec | La vidéo reste publiée : utilise « Réessayer la miniature » ou « Remplacer la miniature » (aucun nouvel upload vidéo). |
| Erreur 403 `quotaExceeded` | Quota YouTube atteint (10 000 unités/jour, reset à minuit heure de Los Angeles) : le worker attend et réessaie automatiquement. |
| Le service redémarre sans cesse / erreur mémoire | Offre gratuite limitée à 512 Mo : évite les vidéos énormes en parallèle ; consulte les logs Render. |
| `Out of host capacity`… | C'est un message Oracle, pas Render : ici tu n'es pas concerné. |

---

## 10. Revenir à Oracle Cloud plus tard

Le code reste compatible avec les deux modes. Si tu obtiens un jour une carte bancaire, le guide `docs/ORACLE_CLOUD.md` et `docker-compose.yml` (PostgreSQL + backend + worker séparé + frontend + Caddy) fonctionnent sans modification : c'est l'architecture la plus robuste (pas de mise en veille, disque persistant, worker séparé).
