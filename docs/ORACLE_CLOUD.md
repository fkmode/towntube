# Déploiement TownTube sur Oracle Cloud (Always Free, ARM64)

Guide complet pour héberger TownTube sur une VM Oracle Cloud **A1 (ARM64, amd64/arm64 compatible Docker)**, dans une région **US**, avec HTTPS automatique (Caddy + Let's Encrypt), PostgreSQL persistant et sauvegardes.

> Tous les exemples utilisent `video.example.com` et `ubuntu@IP_PUBLIQUE` : remplacez-les par votre domaine et votre IP.

---

## 1. Prérequis

- Un compte Oracle Cloud (offre **Always Free**).
- Un domaine (ex. `video.example.com`) dont vous gérez le DNS.
- Un projet Google Cloud avec **YouTube Data API v3** activée (voir §8).
- Sur votre PC : `ssh`, `scp` ou `tar` + `ssh` (Git Bash sous Windows fait très bien l'affaire).

---

## 2. Créer la VM A1 (ARM64) dans une région US

1. Console Oracle Cloud → **Compute → Instances → Create instance**.
2. **Image** : Ubuntu 24.04 (aarch64 / ARM).
3. **Shape** : `VM.Standard.A1.Flex` — l'offre gratuite couvre jusqu'à **4 OCPU et 24 Go de RAM** (utilisez par ex. 2 OCPU / 12 Go, largement suffisant, ou 4 / 24).
4. **Région** : une région US (ex. `us-ashburn-1`, `us-phoenix-1`, `us-sanjose-1`). Si « Out of host capacity » apparaît, réessayez à un autre moment ou essayez une autre AD/région US.
5. **Réseau** : créez un VCN avec sous-réseau public, et **ajoutez votre clé SSH publique** (`.pub`).
6. **Boot volume** : 50–100 Go (inclus dans les 200 Go gratuits).
7. Après création : **Instance → Attached VNICs → Primary VNIC → IP address** → réservez l'IP publique (**Reserved public IP**) pour qu'elle ne change pas.

> La base PostgreSQL n'est **jamais** exposée sur Internet : elle reste sur le réseau interne Docker.

---

## 3. Ouvrir les ports 80 / 443

### 3.1 Security List / Network Security Group (côté Oracle)

Dans le VCN → **Security Lists** (ou NSG associé à l'instance) → **Add Ingress Rules** :

| Source | Protocole | Port destination | Usage |
|---|---|---|---|
| `0.0.0.0/0` | TCP | 80 | Défi Let's Encrypt + redirection HTTPS |
| `0.0.0.0/0` | TCP | 443 | HTTPS |
| `0.0.0.0/0` | UDP | 443 | HTTP/3 (optionnel) |

Ne laissez le port 22 ouvert que depuis votre IP si possible.

### 3.2 Pare-feu de l'OS (images Ubuntu Oracle = iptables)

Les images Ubuntu Oracle bloquent par défaut tout sauf SSH. Connectez-vous en SSH puis :

```bash
sudo iptables -L INPUT --line-numbers -n
```

Repérez la ligne `REJECT` (souvent n°6). Insérez les règles **avant** celle-ci (remplacez `6` par le numéro de la ligne REJECT courant) :

```bash
sudo iptables -I INPUT 6 -p tcp --dport 80 -m state --state NEW -j ACCEPT
sudo iptables -I INPUT 6 -p tcp --dport 443 -m state --state NEW -j ACCEPT
sudo iptables -I INPUT 6 -p udp --dport 443 -m state --state NEW -j ACCEPT
sudo netfilter-persistent save
```

Si `netfilter-persistent` n'existe pas : `sudo apt-get install -y iptables-persistent` puis relancez `sudo netfilter-persistent save`.

Vérifiez : `sudo iptables -L INPUT --line-numbers -n` (les 3 règles ACCEPT doivent apparaître avant REJECT).

---

## 4. DNS

Chez votre registrar / fournisseur DNS, créez un enregistrement **A** :

- `video.example.com` → **IP publique réservée** de la VM.

Attendez la propagation (`ping video.example.com` ou `dig +short video.example.com`). Caddy a besoin que ce nom pointe déjà sur la VM pour délivrer le certificat TLS.

---

## 5. Installer Docker sur Ubuntu ARM64

```bash
sudo apt-get update
sudo apt-get install -y docker.io docker-compose-v2
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"
```

Déconnectez-vous puis reconnectez-vous en SSH (pour prendre en compte le groupe `docker`), puis vérifiez :

```bash
docker --version
docker compose version
```

---

## 6. Copier le projet sur la VM

Depuis votre PC, dans le dossier `youtube_hub` (Git Bash / Linux / macOS) :

```bash
tar --exclude=backend/.venv --exclude=backend/__pycache__ --exclude=backend/.pytest_cache \
    --exclude=frontend/node_modules --exclude=frontend/.next --exclude=data --exclude=storage \
    --exclude=backups --exclude=.env -czf - . \
  | ssh ubuntu@IP_PUBLIQUE 'sudo mkdir -p /opt/towntube && sudo chown $USER:$USER /opt/towntube && tar -xzf - -C /opt/towntube'
```

> Le fichier `.env` local n'est **pas** copié : le `.env` de production est créé directement sur la VM (§7).
> Le dossier `youtube_hub/` historique (Buffer, TikTok, `bounce/`, etc.) n'est pas nécessaire sur la VM.

Sur la VM :

```bash
cd /opt/towntube
chmod +x deploy/backup.sh
cp .env.example .env
```

---

## 7. Configurer `.env` de production

Éditez `/opt/towntube/.env` (`nano .env`) et renseignez au minimum :

```dotenv
APP_NAME=TownTube
APP_ENV=production
APP_BASE_URL=https://video.example.com

# Interface protégée par ce mot de passe (choisissez-le long et unique)
ADMIN_PASSWORD=un-mot-de-passe-tres-long-et-unique

# Clé Fernet : générée à l'étape 9 (docker compose run ... keygen)
TOKEN_ENCRYPTION_KEY=

# Client OAuth Google de type « Application Web » (voir §8)
GOOGLE_CLIENT_ID=....apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=GOCSPX-...
GOOGLE_REDIRECT_URI=https://video.example.com/api/auth/google/callback

# Base PostgreSQL (docker-compose.yml force DATABASE_URL vers le service db)
# IMPORTANT : lettres et chiffres uniquement (pas de @ : / # ? % &)
POSTGRES_PASSWORD=MotDePassePostgresLong
POSTGRES_USER=towntube
POSTGRES_DB=towntube

# Domaine + e-mail Let's Encrypt pour Caddy
DOMAIN=video.example.com
ACME_EMAIL=vous@example.com

# Mode réel (false). Pour tester d'abord sans toucher à YouTube : true
SIMULATION_MODE=false
```

Notes :
- `DATABASE_URL` et `STORAGE_PATH` sont **écrasés** par `docker-compose.yml` (`postgresql+psycopg://...@db:5432/towntube` et `/data/storage`) : vous pouvez laisser les valeurs d'exemple.
- `WORKER_HEARTBEAT_FILE=/tmp/towntube_worker_heartbeat` est aussi fourni par `docker-compose.yml` pour le healthcheck du worker.
- Ne partagez jamais `.env` et ne le commitez pas.

---

## 8. Google Cloud Console / YouTube Data API v3

1. **Activer l'API** : [Google Cloud Console → API YouTube Data v3](https://console.cloud.google.com/apis/library/youtube.googleapis.com) → sélectionnez votre projet → **Activer**.
2. **Écran de consentement OAuth** (APIs & Services → OAuth consent screen) :
   - Type : **Externe**.
   - Ajoutez votre compte Google dans **Utilisateurs test** (si l'application reste en mode « Testing »).
   - Ajoutez les scopes `.../auth/youtube.upload` et `.../auth/youtube.force-ssl`.
   - En mode **Testing**, les refresh tokens expirent au bout de **7 jours** : pour un fonctionnement durable, cliquez sur **Publier l'application** (Production). En production non vérifiée, Google affiche un avertissement « Application non vérifiée » : cliquez sur **Paramètres avancés → Accéder à l'application** (c'est votre propre application, votre propre compte). La vérification Google n'est pas obligatoire pour un usage personnel.
3. **Créer l'identifiant OAuth** (APIs & Services → Identifiants → Créer des identifiants → **ID client OAuth**) :
   - Type d'application : **Application Web** (pas « Application de bureau »).
   - **URI de redirection autorisés** : ajoutez **les deux** :
     - `https://video.example.com/api/auth/google/callback`
     - `http://localhost:3000/api/auth/google/callback` (pour vos tests locaux)
4. Copiez `GOOGLE_CLIENT_ID` et `GOOGLE_CLIENT_SECRET` dans `/opt/towntube/.env`.

---

## 9. Construire et démarrer la pile

Sur la VM, dans `/opt/towntube` :

```bash
# Construit les images (backend/worker + frontend Next.js)
docker compose build

# Génère la clé de chiffrement des jetons OAuth, copiez la valeur dans TOKEN_ENCRYPTION_KEY dans .env
docker compose run --rm --no-deps backend python -m app.cli keygen

nano .env                      # collez TOKEN_ENCRYPTION_KEY=...

# Démarre PostgreSQL, backend, worker, frontend, Caddy
docker compose up -d
```

Vérifications :

```bash
docker compose ps               # tous les services doivent être "healthy" / "running"
docker compose logs -f backend worker caddy
curl -fsS https://video.example.com/api/health
```

Réponse attendue de `/api/health` : `{"status":"ok","db":true,"worker_alive":true,"simulation_mode":false,"version":"1.0.0"}`.

> Le certificat HTTPS est délivré automatiquement par Caddy au premier accès (vérifiez que les ports 80/443 sont bien ouverts et que le DNS pointe sur la VM).

---

## 10. Première connexion YouTube

1. Ouvrez `https://video.example.com` → connectez-vous avec `ADMIN_PASSWORD`.
2. **Paramètres → Chaîne YouTube → Connecter YouTube**.
3. Choisissez le compte Google **propriétaire de la chaîne**, acceptez toutes les autorisations (upload + force-ssl).
4. Vous revenez sur `https://video.example.com/settings?youtube=connected` : la chaîne (nom, ID, avatar) doit s'afficher.
5. Test conseillé : créez une publication **privée** avec une petite vidéo, vérifiez qu'elle passe `EN FILE → ENVOI → TRAITEMENT → PUBLIÉE`, avec `thumbnail_status = SENT` si vous avez ajouté une miniature.

> Aucune vidéo YouTube n'est jamais supprimée par TownTube. « Annuler la programmation » remet la vidéo en privé et retire `publishAt`, sans supprimer la vidéo.

---

## 11. Sauvegardes et restauration

### Sauvegarde manuelle

```bash
cd /opt/towntube
./deploy/backup.sh
# fichiers créés dans backups/ : db-AAAAMMJJ-HHMMSS.sql.gz et storage-AAAAMMJJ-HHMMSS.tar.gz
```

### Cron quotidien

```bash
crontab -e
```

Ajoutez :

```cron
15 4 * * * cd /opt/towntube && ./deploy/backup.sh >> /var/log/towntube-backup.log 2>&1
```

(4h15 UTC ≈ 23h15 en Haïti.) La rétention par défaut est de 14 jours (`BACKUP_RETENTION_DAYS=30 ./deploy/backup.sh` pour modifier).

### Copie hors VM (recommandé)

Un backup sur la même VM ne protège pas d'une perte d'instance. Copiez régulièrement `backups/` ailleurs (PC personnel via `scp`, ou Oracle Object Storage / rclone).

Sauvegardez aussi `.env` **séparément et chiffré** (gestionnaire de mots de passe) : sans `TOKEN_ENCRYPTION_KEY`, les jetons OAuth en base ne sont pas déchiffrables (il suffirait alors de reconnecter YouTube).

### Restauration

```bash
cd /opt/towntube
# 1) Base de données
gunzip -c backups/db-AAAAMMJJ-HHMMSS.sql.gz | docker compose exec -T db psql -U towntube -d towntube

# 2) Stockage (miniatures / vidéos locales)
docker compose run --rm --no-deps -T -v "$PWD/backups:/backup" \
  worker tar xzf /backup/storage-AAAAMMJJ-HHMMSS.tar.gz -C /data/storage

docker compose restart backend worker frontend
```

---

## 12. Mises à jour

Depuis votre PC, recopiez le code (même commande `tar | ssh` qu'au §6, sans `.env`), puis sur la VM :

```bash
cd /opt/towntube
docker compose up -d --build
docker compose ps
```

Les volumes (`pgdata`, `storage_data`, `caddy_data`) et le `.env` sont conservés.

---

## 13. Dépannage

| Symptôme | Piste |
|---|---|
| `Out of host capacity` à la création | Changer d'Availability Domain / région US, ou réessayer plus tard. |
| Caddy n'obtient pas de certificat | DNS pas encore propagé, ports 80/443 fermés (Security List **et** iptables), `ACME_EMAIL`/`DOMAIN` absents. Voir `docker compose logs caddy`. |
| `redirect_uri_mismatch` chez Google | L'URI `https://DOMAIN/api/auth/google/callback` n'est pas exactement dans les URI autorisés du client **Web**, ou `GOOGLE_REDIRECT_URI` / `APP_BASE_URL` ne correspondent pas. |
| Connexion YouTube perdue après 7 jours | Application OAuth en mode « Testing » → publier l'application en Production (§8). |
| Erreur 403 `quotaExceeded` | Quota YouTube Data API atteint (10 000 unités/jour par défaut, reset à minuit heure de Los Angeles). Le worker réessaie automatiquement après le reset (visible dans Paramètres → Quota). |
| `invalid_grant` / `Token has been expired or revoked` | Refresh token expiré/révoqué : Paramètres → Reconnecter. |
| Frontend/backend en `unhealthy` | `docker compose logs <service>`, vérifier `.env` et `docker compose ps`. |
| Miniature refusée | Chaîne non vérifiée pour les miniatures personnalisées ou erreur passagère : la vidéo reste publiée, utilisez « Réessayer la miniature » ou « Remplacer la miniature ». |
| Le worker n'est plus actif | `docker compose restart worker`, puis `docker compose logs --tail=100 worker`. |

---

## 14. Sécurité

- `ADMIN_PASSWORD` obligatoire en ligne : l'interface et toute l'API (hors `/api/health` et callback OAuth) sont protégées par cookie HttpOnly signé.
- Aucun secret dans le frontend : les jetons OAuth sont chiffrés en base (Fernet) et ne quittent jamais le serveur.
- Seuls les ports 80 et 443 sont exposés ; PostgreSQL n'est pas publié.
- Limitez SSH (port 22) à votre IP dans la Security List Oracle.
- Gardez le système à jour : `sudo apt-get update && sudo apt-get upgrade -y`.
- Ne forcez jamais un renvoi de vidéo : TownTube ne supprime jamais de vidéo YouTube et ne crée pas de doublon après une coupure (reprise de session resumable).
