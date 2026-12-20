# MiniBanque

Banque en ligne à deux niveaux (frontend Flask + MySQL 8.0), conteneurisée avec Docker puis orchestrée avec Kubernetes.
Projet 8CLD876 : Loic Ngue Tchana, Kuedjeu Madeo Guy Landry, Fernand Dief Tatchum.

**Version 2.1** : application client inspirée des applications des grandes banques canadiennes (BMO, RBC) : inscription en ligne, comptes chèques et épargne, carte de crédit, virements, virements Interac, paiement de factures, dépôt mobile de chèque, recherche, Face ID. La version 2.1 ajoute la vérification du courriel, la protection contre la double exécution d'une opération, des plafonds et le calcul réel des intérêts (voir `CHANGEMENTS.md`). MiniBanque garde son propre nom et son propre logo : aucun élément d'une vraie banque n'est copié.

## Organisation du dépôt

```
minibanque/
├── app/                  # Partie 1 : application Flask
│   ├── app.py            #   pages et routes
│   ├── banque.py         #   règles métier (comptes, virements, Interac, factures, chèques)
│   ├── auth.py           #   inscription, connexion, validation en deux étapes, Face ID
│   ├── db.py             #   connexion MySQL et schéma
│   ├── templates/        #   pages HTML (Jinja)
│   └── static/           #   CSS, JavaScript, polices
├── db/init.sql           # Partie 1 : schéma de la base
├── Dockerfile            # Partie 1 : image du frontend
├── docker-compose.yml    # Partie 1 : environnement local
├── .env.example          # Partie 1 : variables (sans vrais secrets)
├── k8s/                  # Partie 2 : manifestes Kubernetes (MySQL + volume, frontend, HPA, CronJob)
├── scripts/              # Partie 3 : déploiement, accès, test de charge, démonstration de résilience (PowerShell)
├── tests/                # test_metier.py : 16 tests (pytest + MySQL) ; parcours_navigateur.py : parcours Playwright
└── docs/                 # Cahier des charges, système de design, captures (docs/apercu)
```

## Fonctionnalités

| Domaine | Ce que le client peut faire | Page |
|---|---|---|
| Accès | Devenir client en ligne, ouvrir une session (courriel ou numéro de carte client + mot de passe), se déconnecter | `/inscription`, `/connexion` |
| Comptes | Voir ses comptes et cartes, le relevé avec recherche et filtres, exporter en CSV, donner un surnom, fermer un compte | `/`, `/comptes/<id>` |
| Ouvrir un compte | Compte chèques, compte d'épargne (avec dépôt d'ouverture), carte de crédit (limite au choix) | `/ouvrir` |
| Virements | Entre ses comptes, paiement de la carte de crédit | `/virements` |
| Interac | Envoyer (question de sécurité), gérer ses destinataires, annuler un virement en attente, déposer ou refuser un virement reçu, dépôt automatique, historique | `/interac`, `/interac/historique` |
| Factures | Ajouter un fournisseur (Hydro-Québec, Vidéotron, Bell, ville, UQAC, impôts…), payer maintenant ou à une date future, annuler un paiement prévu | `/factures` |
| Chèques | Dépôt mobile avec photos du recto et du verso | `/cheques` |
| Carte de crédit | Solde dû, crédit disponible, paiement minimum, échéance, verrouiller ou déverrouiller | `/comptes/<id>` |
| Recherche | Dans toutes les opérations : mot-clé, compte, période, montant, entrées ou sorties | `/recherche` |
| Paramètres | Téléphone, mot de passe, validation en deux étapes (facultative), Face ID, dépôt automatique Interac, verrouillage de la carte client, activité de connexion | `/parametres` |

Chaque opération d'argent suit trois étapes, comme dans une vraie application : **saisie**, **vérification** (rien n'est encore fait), **confirmation** avec un numéro de confirmation.

Sur téléphone (moins de 768 px), une barre de 5 onglets apparaît en bas : Comptes, Virer, Payer, Déposer, Plus.

### Règles métier

| Règle | Valeur |
|---|---|
| Âge minimum pour ouvrir un accès et pour une carte de crédit | 18 ans |
| Produits ouverts en ligne au maximum | 3 comptes chèques, 3 comptes d'épargne, 2 cartes de crédit |
| Carte de crédit | Exige un compte chèques ouvert ; limite de 500, 1 000, 2 500 ou 5 000 $ ; taux 20,99 % |
| Solde d'un compte chèques ou épargne | Jamais négatif (fonds insuffisants refusés) |
| Carte de crédit | Achat refusé au-delà de la limite ou si la carte est verrouillée ; paiement limité au solde dû |
| Virement depuis une carte | Refusé (pas d'avance de fonds en ligne) |
| Virement Interac | 3 000 $ par virement et par 24 heures ; question de 5 à 100 caractères ; réponse de 3 à 25 caractères, sans espace, absente de la question et du message ; expire après 30 jours ; annulable tant qu'il n'est pas déposé ; annulé après 3 mauvaises réponses ; pas de question si le destinataire est inscrit au dépôt automatique |
| Paiement de facture | 25 000 $ au plus ; date d'aujourd'hui ou jusqu'à un an ; un paiement prévu sans fonds le jour venu échoue |
| Dépôt de chèque | 2 500 $ par chèque et 5 000 $ par 24 heures ; ni postdaté ni de plus de 6 mois ; le même chèque (émetteur + numéro) ne peut être déposé deux fois ; photos JPEG, PNG, HEIC ou WEBP de 10 Mo au plus |
| Fermeture d'un compte | Solde à 0 $, aucun Interac en attente ni paiement prévu dessus ; on garde au moins un produit ; le compte chèques ne se ferme pas tant qu'une carte de crédit est ouverte |
| Retrait au guichet (démonstration) | Multiples de 20 $, 1 000 $ au plus, refusé si la carte client est verrouillée |
| Intérêts | Épargne 1,25 % et carte de crédit 20,99 % : comptés chaque jour sur le solde (taux ÷ 365), versés le 1er du mois avec une ligne « Intérêts » au relevé (crédit pour l'épargne, débit pour la carte). Pas de période de grâce sur la carte (simplification) |
| Courriel | Doit être vérifié (code à 6 chiffres) avant de recevoir un virement Interac ou d'activer le dépôt automatique : le courriel sert d'identité pour recevoir de l'argent |
| Inscription | 5 inscriptions par heure et par adresse IP (`INSCRIPTIONS_PAR_HEURE`) ; mot de passe de 10 caractères au moins, une lettre et un chiffre, pas dans la liste des mots de passe courants |
| Nouveau client | Reçoit une carte client (16 chiffres) et un compte chèques avec un dépôt de bienvenue fictif (`BONUS_BIENVENUE`, 1 000 $ par défaut) |

Toute opération qui touche un solde s'exécute dans **une seule transaction SQL**, avec les comptes verrouillés (`SELECT … FOR UPDATE`) dans l'ordre des id : deux opérations simultanées sur plusieurs pods ne peuvent ni rendre un solde négatif ni dépasser une limite.

### Correspondance avec le cahier des charges

| Exigence | Où |
|---|---|
| F1 Créer un compte | Ouvrir un compte, et compte chèques ouvert à l'inscription |
| F2 Consulter un compte | Accueil et page du compte (numéro, solde, date d'ouverture, relevé) |
| F3 Supprimer un compte | Fermer un compte (avec confirmation ; l'historique est gardé pour la recherche) |
| F4 Déposer | Dépôt mobile de chèque, virement Interac reçu |
| F5 Retirer | Retrait au guichet (outil de démonstration), paiement de facture, achat par carte |
| F6 Virement (bonus) | Entre ses comptes et Interac, tout ou rien dans une transaction SQL |
| F7 Historique (bonus) | Relevé de chaque compte (solde après chaque opération), recherche, historique Interac et factures |

## Lancer en local (Docker)

Prérequis : Docker Desktop (ou Docker Engine + Compose v2). Rien d'autre à installer : ni Python ni MySQL.

1. Créer le fichier de configuration :

   ```bash
   cp .env.example .env
   ```

   Remplir au minimum `DB_PASSWORD`, `MYSQL_ROOT_PASSWORD` et `SECRET_KEY`. `DEMO_COURRIEL` et `DEMO_MOT_DE_PASSE` (facultatifs) créent un client de démonstration déjà rempli.

2. Démarrer les deux conteneurs :

   ```bash
   docker compose up              # télécharge la dernière image publiée (presir197/minibanque-web:latest)
   docker compose up --build      # ou construit l'image à partir du code du dépôt
   ```

3. Ouvrir http://localhost:8000, puis :
   - **Devenir client** pour créer un accès (courriel, mot de passe, 18 ans ou plus) ;
   - ou se connecter avec le client de démonstration : `demo@minibanque.ca` / `Banque2026` (valeurs de `.env.example`).

Pour essayer Interac entre deux personnes : créez un deuxième client dans une fenêtre de navigation privée, **vérifiez son courriel** (le code s'affiche à l'écran si `AFFICHER_CODE_COURRIEL=1` dans `.env`, sinon dans `docker compose logs web`), ajoutez ce courriel comme destinataire, envoyez-lui un virement, puis déposez-le de son côté avec la réponse. Un courriel non vérifié ne peut pas recevoir de virement Interac.

Le premier démarrage prend environ 30 secondes : MySQL initialise la base avec `db/init.sql`, et le frontend attend que MySQL soit prêt.

Arrêter : `docker compose down`. Les données sont gardées dans le volume `mysql-data`.
Tout effacer, données comprises : `docker compose down -v`.

**Passer de la version 1.x à la 2.0** : `git pull`, ajouter les nouvelles variables facultatives au `.env` (voir `.env.example`), puis `docker compose up --build`. Inutile d'effacer le volume : l'application crée ses nouvelles tables au démarrage ; les tables de la version 1 restent mais ne servent plus. Pour repartir d'une base propre : `docker compose down -v`.

## Publier l'image sur Docker Hub

Le nom de l'image vient de `DOCKERHUB_USER` et `APP_VERSION` dans `.env`. Par défaut : `presir197/minibanque-web:latest`, c'est-à-dire la dernière version publiée. Le CD (GitHub Actions) la republie à chaque push sur `main`.

```bash
docker login                                   # le mot de passe (ou un jeton d'accès) se tape dans le terminal
docker compose build
docker images <compte-dockerhub>/minibanque-web   # vérifier le nom et la version
docker push <compte-dockerhub>/minibanque-web:latest
```

- **Dépôt public** : sur hub.docker.com, ouvrir le dépôt `minibanque-web`, Settings, visibilité « Public ». Sinon, le coéquipier doit faire `docker login` avec un compte autorisé.
- **Aucun secret dans l'image** : `.dockerignore` exclut `.env`, et les mots de passe sont injectés au démarrage (Secret Kubernetes ou `.env`). Ne jamais les copier dans l'image.
- **Version précise** : mettre par exemple `APP_VERSION=2.0` dans `.env`, relancer `docker compose build`, puis `docker push`, et passer `-Version 2.0` au script de déploiement. Sans cela, tout le monde reçoit `latest`.
- L'image construite avec `-Local` vit dans le Docker de Minikube : elle ne peut pas être poussée depuis le Docker du poste. Pousser celle de `docker compose build`.

### Vérifier chez un coéquipier (preuve de portabilité)

Avec Docker Compose : il récupère le dépôt, crée son `.env` (copie de `.env.example`), puis

```bash
docker compose up
```

Compose télécharge la dernière image (`pull_policy: always`), sans construction locale.

Avec Kubernetes (Minikube) : l'image est téléchargée depuis Docker Hub, sans construction locale.

```powershell
minikube start
minikube addons enable metrics-server
.\scripts\deployer.ps1
```

Par défaut, les scripts utilisent le compte `presir197` et la version `latest`. Les copies démarrent avec `imagePullPolicy: Always` : elles prennent donc toujours la dernière image. Relancer le script alors qu'une image `latest` est déjà en service provoque un redémarrage progressif des copies, sans coupure. Pour un autre compte ou une version précise : `-DockerHubUser <compte> -Version 2.0`.

### Supprimer et recréer les images locales

```powershell
docker compose down                                        # arrête les conteneurs (le volume MySQL est conservé ; -v l'effacerait)
docker rmi <compte-dockerhub>/minibanque-web:2.0           # image du poste
docker compose up -d --build                               # la recrée
minikube image rm minibanque/minibanque-web:2.0            # image dans Minikube
.\scripts\deployer.ps1 -Local                              # la recrée et redéploie
kubectl rollout restart deployment/minibanque-web -n minibanque   # si les pods gardent l'ancienne image
```

## CI/CD (GitHub Actions)

| Workflow | Quand | Ce qu'il fait |
|---|---|---|
| `.github/workflows/ci.yml` | pull request, lancement manuel, et appelé par le CD (sur `main`) | **tests** (pytest sur un MySQL 8), **manifestes** (kubeconform, shellcheck sur les scripts bash, aucun secret en clair dans `k8s/`), **image** (construction Docker sans publication), **parcours** (application complète dans Docker Compose, test de bout en bout dans Chromium : inscription, virements, Interac, Face ID, validation en deux étapes), **k8s-smoke** (déploiement complet dans un cluster `kind` éphémère, puis test de `/health`, `/ready`, `/connexion`) |
| `.github/workflows/cd.yml` | push sur `main`, étiquette `vX.Y.Z`, ou lancement manuel | exécute le CI, puis **publie l'image** sur Docker Hub ; en option, **met à jour le cluster** |

Étiquettes d'image : `main` donne `latest` et `sha-<commit>` ; l'étiquette Git `v2.1.0` donne aussi `2.1.0` et `2.1`.

### Configuration (une seule fois)

Dans GitHub, Settings, Secrets and variables, Actions :

| Nom | Type | Valeur |
|---|---|---|
| `DOCKERHUB_USERNAME` | secret | votre compte Docker Hub |
| `DOCKERHUB_TOKEN` | secret | jeton d'accès Docker Hub (Account settings, Personal access tokens, droit Read & Write), jamais le mot de passe |
| `DEPLOIEMENT_K8S` | variable | `true` pour activer le déploiement (facultatif) |
| `KUBE_CONFIG` | secret | kubeconfig du cluster **encodé en base64** (facultatif) |

Le déploiement automatique ne fonctionne que si le cluster est joignable depuis Internet : un Minikube local ne l'est pas, donc laissez `DEPLOIEMENT_K8S` vide pour la démonstration. Il s'exécute dans l'environnement `production` : dans Settings, Environments, vous pouvez exiger une approbation manuelle. Il met à jour l'image par `kubectl set image` (mise à jour progressive, sans interruption) et revient en arrière (`rollout undo`) en cas d'échec.

### Essayer le contrôle Kubernetes sans GitHub

```bash
PORT=18000 bash scripts/ci/smoke-k8s.sh minibanque/minibanque-web:2.0     # sur Minikube, avec une image déjà construite
```

### Limites

- Le CI calcule ses secrets de test au hasard : aucun vrai secret n'est nécessaire pour les tests.
- Les workflows ont été vérifiés par `actionlint`, `shellcheck` et `kubeconform`, et le script de contrôle a été exécuté sur Minikube. Ils tournent maintenant sur GitHub : les résultats sont visibles dans l'onglet Actions du dépôt.
- Dependabot (`.github/dependabot.yml`) propose chaque mois une pull request groupée pour les dépendances Python et une pour les actions, et une pour l'image de base. Chacune lance le CI : ne les fusionner que si le CI passe, et lire les changements de version majeure (ex. `webauthn` 2 → 3, `cryptography`) avant de fusionner.

## Rapport et preuves

`docs/rapport/Rapport_MiniBanque.docx` (rapport final au format Word), `docs/rapport/plan-presentation.md` (plan de la présentation) et `docs/rapport/MiniBanque_presentation.pptx` (diaporama de 22 diapositives), `docs/rapport/captures/` (graphique de l'autoscaling, captures de l'application) et `docs/rapport/preuves/` (sorties brutes des essais sur Minikube, dont `charge.csv`).

## Essayer l'application et rejouer la démonstration complète

N'importe qui peut tester le projet et observer la démonstration complète, sans configuration : le script crée lui-même le Secret Kubernetes, avec des mots de passe aléatoires, et télécharge la dernière image publiée sur Docker Hub (`presir197/minibanque-web:latest`).

**Prérequis :** Docker Desktop, Minikube, kubectl et un terminal bash (Git Bash sous Windows) ou PowerShell. Une dizaine de minutes pour le déploiement, environ 15 minutes pour le scénario complet.

```bash
minikube start
minikube addons enable metrics-server
bash scripts/demo.sh --auto        # PowerShell : .\scripts\demo.ps1 -Auto
```

Sans `--auto`, le script marque une pause entre chaque étape. Avec `--local`, l'image de départ est construite à partir du code du dépôt au lieu d'être téléchargée. Sous PowerShell, si les scripts sont bloqués : `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`.

| Étape | Ce que le script montre |
|---|---|
| 1 | Portabilité : explication seulement (l'image publiée tourne sur n'importe quel poste) |
| 2 | Déploiement sur Kubernetes (2 copies du frontend, MySQL avec volume persistant) |
| 3 | Suppression du pod MySQL : les comptes sont toujours là |
| 4 | Suppression d'un pod du frontend : le service reste disponible |
| 5 | Test de charge : l'autoscaling passe de 2 à 5 copies |
| 6 | Mise à jour progressive vers 2.1 (construite sur place dans Minikube), puis retour arrière |

Pour ouvrir l'application pendant l'essai, dans un second terminal : `bash scripts/acces.sh` (ou `.\scripts\acces.ps1`), puis http://localhost:8000. Le client de démonstration est `demo@minibanque.ca` / `Banque2026`. Pour suivre l'autoscaling : `kubectl get hpa -n minibanque -w`.

Après l'étape 5, l'autoscaling met environ 5 minutes à redescendre à 2 copies. Si vous rejouez l'étape, attendez ce retour. Pour tout effacer ensuite : `kubectl delete namespace minibanque` (ou `minikube delete`).

Une version plus simple, sans Kubernetes : `cp .env.example .env`, puis `docker compose up` et http://localhost:8000. Les preuves déjà mesurées sont dans `docs/rapport/Rapport_MiniBanque.docx` et `docs/rapport/preuves/`.

## Contrat avec les parties 2 et 3

| Élément | Valeur |
|---|---|
| Image | `<compte-dockerhub>/minibanque-web:<version>` (2.0 pour cette version) |
| Port | 8000 (Gunicorn) |
| Vivacité | `GET /health` → 200 si le processus répond (public, sans connexion) |
| Disponibilité | `GET /ready` → 200 si MySQL répond, 503 sinon (public, sans connexion) |
| Variables obligatoires | `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `SECRET_KEY`, `APP_VERSION`. **Sans `SECRET_KEY`, l'application refuse de démarrer** (seul `MINIBANQUE_DEV=1` permet une clé par défaut, pour un essai local) |
| Variables facultatives | `DEMO_COURRIEL`, `DEMO_MOT_DE_PASSE`, `BONUS_BIENVENUE`, `COOKIE_SECURISE`, `SESSION_INACTIVITE_MINUTES`, `WEBAUTHN_RP_ID`, `WEBAUTHN_ORIGIN`, `AFFICHER_CODE_COURRIEL`, `INSCRIPTIONS_PAR_HEURE`, `PROXIES_DE_CONFIANCE` (nombre de proxys devant l'application : 1 derrière un Ingress, pour lire la vraie adresse IP ; ne jamais le mettre plus haut que la réalité) |
| Tâches planifiées | `flask --app app traiter-taches` (paiements prévus, virements expirés, intérêts) : lancé chaque jour par `k8s/40-cronjob.yaml` |
| Sessions | Cookie signé par `SECRET_KEY` : **la même `SECRET_KEY` sur tous les pods**, sinon le client est déconnecté quand le Service l'envoie vers un autre pod |
| Utilisateur | UID 10001, non root |
| Schéma | `db/init.sql` (12 tables) ; l'application crée aussi les tables au démarrage si la base existait déjà |

Le nom du pod qui sert chaque page est affiché en bas de chaque page : pratique pour montrer la répartition de charge entre les réplicas.

## Déploiement Kubernetes (partie 2) : manifestes et scripts

| Fichier | Rôle |
|---|---|
| `k8s/00-namespace.yaml`, `01-configmap.yaml` | Namespace `minibanque`, réglages non secrets |
| `k8s/10-mysql.yaml` | MySQL 8.0 (1 pod, stratégie `Recreate`), volume persistant de 1 Gi, Service `mysql` |
| `k8s/20-web.yaml` | Frontend : 2 pods, mise à jour sans interruption, sondes `/health` et `/ready`, non root, Service NodePort 30080 |
| `k8s/30-hpa.yaml` | Autoscaling de 2 à 5 pods, cible 50 % du CPU (metrics-server requis) |
| `k8s/40-cronjob.yaml` | Tâches quotidiennes (`traiter-taches`) |
| `k8s/modeles/secret.example.yaml` | Modèle de Secret (jamais de vraies valeurs dans Git) |
| `scripts/deployer.ps1` / `.sh` | Crée le Secret (valeurs aléatoires), applique tout, attend que ce soit prêt |
| `scripts/acces.ps1` / `.sh` | `port-forward` vers http://localhost:8000 (Face ID exige localhost ou HTTPS) |
| `scripts/test-charge.ps1` / `.sh` | Génère de la charge dans le cluster et affiche le HPA qui passe de 2 à 5 pods |
| `scripts/demo-resilience.ps1` / `.sh` | Supprime un pod du frontend puis le pod MySQL : les données restent (`.sh` : argument `web`, `mysql` ou `tout`) |
| `scripts/mise-a-jour.ps1` / `.sh` | Mise à jour progressive vers une nouvelle version, avec une sonde qui interroge `/ready` chaque seconde pendant toute la mise à jour (aucune requête ne doit être perdue) |
| `scripts/demo.ps1` / `.sh` | Scénario de démonstration finale en 6 étapes (section 6 du cahier), avec une pause entre chaque étape |

```powershell
minikube start
minikube addons enable metrics-server
.\scripts\deployer.ps1     # dernière image publiée (presir197/minibanque-web:latest) ; ou : -Local pour la construire à partir du code
.\scripts\acces.ps1
```

**Linux, macOS ou Git Bash** : chaque script PowerShell a un équivalent `.sh` (mêmes étapes, mêmes résultats). Il faut `kubectl`, et `minikube` pour l'option `--local`.

```bash
minikube start
minikube addons enable metrics-server
bash scripts/deployer.sh     # dernière image publiée (presir197/minibanque-web:latest) ; ou : --local pour la construire
bash scripts/acces.sh                                                   # http://localhost:8000 (autre port : bash scripts/acces.sh 8080)
bash scripts/test-charge.sh 240                                         # autoscaling ; durée en secondes
bash scripts/demo-resilience.sh                                         # suppression d'un pod web puis du pod MySQL
bash scripts/mise-a-jour.sh --version 2.1 --local                       # mise à jour progressive sans coupure
bash scripts/demo.sh                                                    # scénario complet en 6 étapes (--etape N pour une seule)
```

`mise-a-jour` et `demo` existent aussi en PowerShell (`.\scripts\mise-a-jour.ps1 -Version 2.1 -Local`, `.\scripts\demo.ps1 -Local`). Le retour arrière se fait avec `kubectl rollout undo deployment/minibanque-web -n minibanque`.

Options de `deployer.sh` : `--docker-hub-user` (`-u`), `--version` (`-v`), `--local`, `--demo-courriel`, `--demo-mot-de-passe`, `--help`. On lance les scripts avec `bash scripts/...` : cela évite d'avoir à rendre les fichiers exécutables (sinon `chmod +x scripts/*.sh`).

| PowerShell (Windows) | Bash (Linux, macOS, Git Bash) |
|---|---|
| `.\scripts\deployer.ps1 -DockerHubUser x -Version 2.0` | `bash scripts/deployer.sh --docker-hub-user x --version 2.0` |
| `.\scripts\deployer.ps1 -Local` | `bash scripts/deployer.sh --local` |
| `.\scripts\acces.ps1` | `bash scripts/acces.sh` |
| `.\scripts\test-charge.ps1 -Secondes 240` | `bash scripts/test-charge.sh 240` |
| `.\scripts\demo-resilience.ps1` | `bash scripts/demo-resilience.sh` |

**Windows : autoriser les scripts.** Par défaut, PowerShell refuse de lancer des scripts (« l'exécution de scripts est désactivée sur ce système »). Dans la fenêtre PowerShell en cours seulement (le réglage disparaît à sa fermeture) :

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

**État des vérifications** (Minikube, décembre 2026) : déploiement complet, autoscaling de 2 à 5 pods sous charge, suppression d'un pod du frontend et du pod MySQL (données conservées), CronJob lancé à la main, mise à jour progressive 2.1 → 2.2 → 2.3 avec 0 requête perdue sur 55 sondes, retour arrière (`rollout undo`) et scénario `demo.sh` complet : tous réussis. Une première mise à jour, avant l'ajout du `preStop` dans `k8s/20-web.yaml`, avait perdu 1 requête sur 43 : un pod qui s'arrête reste un instant dans le Service. Non vérifié : le téléchargement de l'image depuis Docker Hub sur un autre poste.

Au démarrage, les pods consomment beaucoup de CPU pendant quelques secondes (démarrage de Python, hachage du client démo) : le HPA peut monter à 5 pods sans charge, puis redescend à 2 après environ 5 minutes. Attendre ce retour à 2 avant `test-charge.ps1`.

## À mettre en place pour les parties 2 et 3 (détails)

### 1. Publier l'image 2.0

```bash
# .env : APP_VERSION=2.0
docker compose build
docker push <compte-dockerhub>/minibanque-web:2.0
```

### 2. Secret Kubernetes

Seules `DB_PASSWORD`, `MYSQL_ROOT_PASSWORD` et `SECRET_KEY` sont obligatoires. `DEMO_COURRIEL` et `DEMO_MOT_DE_PASSE` sont pratiques pour la démo (client déjà rempli). Ne jamais versionner les vraies valeurs : seul un modèle va dans Git.

```yaml
apiVersion: v1
kind: Secret
metadata:
  name: minibanque-secret
  namespace: minibanque
type: Opaque
stringData:
  DB_PASSWORD: "a-remplacer"
  MYSQL_ROOT_PASSWORD: "a-remplacer"
  SECRET_KEY: "longue-valeur-aleatoire"        # python -c "import secrets; print(secrets.token_hex(32))"
  DEMO_COURRIEL: "demo@minibanque.ca"          # facultatif
  DEMO_MOT_DE_PASSE: "Banque2026"              # facultatif
```

Ou en ligne de commande :

```bash
kubectl create secret generic minibanque-secret -n minibanque \
  --from-literal=DB_PASSWORD=... --from-literal=MYSQL_ROOT_PASSWORD=... \
  --from-literal=SECRET_KEY=... \
  --from-literal=DEMO_COURRIEL=demo@minibanque.ca --from-literal=DEMO_MOT_DE_PASSE=Banque2026
```

### 3. Deployment du frontend

```yaml
        env:
          - name: SECRET_KEY
            valueFrom: { secretKeyRef: { name: minibanque-secret, key: SECRET_KEY } }
          - name: DEMO_COURRIEL
            valueFrom: { secretKeyRef: { name: minibanque-secret, key: DEMO_COURRIEL, optional: true } }
          - name: DEMO_MOT_DE_PASSE
            valueFrom: { secretKeyRef: { name: minibanque-secret, key: DEMO_MOT_DE_PASSE, optional: true } }
```

Points importants :

- **Même `SECRET_KEY` pour tous les pods** (voir le contrat). Elle chiffre aussi le secret de la validation en deux étapes : ne pas la changer une fois des clients inscrits.
- **Rien d'autre à changer** pour le HPA, les réplicas ou la répartition de charge : aucun état n'est gardé dans un pod (tout est en base ou dans le cookie), donc pas besoin de sessions « collantes ».
- **Sondes inchangées** : `/health` et `/ready` restent publiques.
- **ConfigMap `init.sql`** : reprendre le nouveau `db/init.sql`. Si le volume MySQL existe déjà, ce n'est pas obligatoire : l'application crée les tables au démarrage.
- **Taille des envois** : le dépôt de chèque envoie deux photos (25 Mo au plus). Avec un Ingress NGINX, ajouter l'annotation `nginx.ingress.kubernetes.io/proxy-body-size: "25m"`.

### 4. Accéder à l'application

| Accès | Mot de passe | Face ID / empreinte |
|---|---|---|
| NodePort Minikube (`http://192.168.49.2:3xxxx`) | Oui | Non (adresse IP, pas de HTTPS) |
| `kubectl port-forward -n minibanque svc/minibanque-web 8000:8000` puis http://localhost:8000 | Oui | Oui |
| Ingress + TLS avec un nom de domaine (perspective) | Oui | Oui, aussi sur téléphone ; mettre `COOKIE_SECURISE=1` |

Les navigateurs n'autorisent Face ID (WebAuthn) que sur une adresse **HTTPS** ou **localhost**, jamais sur une adresse IP. Ailleurs, la page le signale et la connexion par mot de passe reste disponible. Une clé Face ID est liée à l'adresse : une clé créée sur `localhost` ne marche pas sur une autre adresse.

### 5. Test de charge et démo (partie 3)

- **Test de charge** : sans connexion, les pages redirigent vers `/connexion` (302). Pour charger le CPU, viser la page de connexion, qui génère une vraie page HTML :
  ```bash
  hey -z 120s -c 50 http://<adresse>/connexion
  ```
  Ne pas cibler `POST /connexion` : 5 échecs bloquent l'accès d'un client 15 minutes.
- **Scénario de démo suggéré** :
  1. Ouvrir l'application : redirection vers la connexion.
  2. Devenir client : compte chèques ouvert, 1 000 $ de bienvenue.
  3. Ouvrir un compte d'épargne avec un dépôt d'ouverture, puis une carte de crédit.
  4. Virement Interac vers le client de démonstration ; dans une fenêtre privée, le client démo le dépose.
  5. Payer une facture Hydro-Québec, déposer un chèque, rechercher « Hydro ».
  6. Montrer le nom du pod en bas de page qui change, puis supprimer le pod MySQL : comptes et opérations restent.
- **Résilience** : clients, comptes, Interac et clés Face ID sont dans MySQL, sur le volume persistant. Pendant le redémarrage de MySQL, les pages affichent « Service momentanément indisponible » et `/ready` renvoie 503 ; la session du client reste valide.

### 6. Dépannage

| Problème | Solution |
|---|---|
| Le pod redémarre en boucle, « SECRET_KEY est obligatoire » | La variable `SECRET_KEY` manque dans le Secret |
| Client démo absent | `DEMO_COURRIEL` et `DEMO_MOT_DE_PASSE` absents du pod, ou mot de passe refusé (10 caractères, une lettre et un chiffre, pas trop courant, sans la partie avant le @) : voir les journaux du pod |
| Code de vérification du courriel introuvable | Il est écrit dans le journal (`kubectl logs deploy/minibanque-web -n minibanque \| findstr COURRIEL`) ; avec `AFFICHER_CODE_COURRIEL=1`, il s'affiche aussi à l'écran |
| Déconnexion à chaque rafraîchissement | `SECRET_KEY` différente selon les pods |
| Bouton Face ID absent ou en erreur | Adresse ni HTTPS ni localhost : utiliser `port-forward` |
| « La page a expiré pour votre sécurité » | Formulaire envoyé après la fin de la session : recommencer |
| Client bloqué, téléphone perdu ou mot de passe oublié | Commandes de soutien ci-dessous |
| Code de l'application toujours refusé | Mettre l'heure du téléphone en automatique |
| Dépôt de chèque : erreur 413 | Augmenter la taille permise par l'Ingress (25 Mo) |
| « L'exécution de scripts est désactivée sur ce système » | `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` dans la fenêtre PowerShell en cours |
| Pod en `ErrImagePull` / `ImagePullBackOff` | L'image n'existe pas là où le cluster la cherche : utiliser `-Local` (Minikube) ou vérifier `-DockerHubUser`, `-Version` et que le dépôt Docker Hub est public |
| La construction `-Local` échoue avec « no such file » | Le `Dockerfile` ne doit pas figurer dans `.dockerignore` |
| HPA à `<unknown>` | metrics-server pas encore prêt : attendre une minute, ou `minikube addons enable metrics-server` |

## Sécurité

- **Connexion par mot de passe** (un seul facteur, par défaut), haché avec scrypt. Courriel ou numéro de carte client comme identifiant.
- **Facultatif, dans Paramètres** :
  - **validation en deux étapes** : code d'une application d'authentification (Google Authenticator, Microsoft Authenticator…) après le mot de passe ;
  - **Face ID, Touch ID, empreinte ou Windows Hello** (clé d'accès WebAuthn) : permet de se connecter sans mot de passe. Le visage et l'empreinte ne quittent jamais l'appareil ; MiniBanque ne stocke qu'une clé publique.
- Blocage de l'accès 15 minutes après 5 échecs **depuis la même adresse IP** pour un même client (et après 20 échecs toutes adresses confondues) : un inconnu ne peut pas enfermer un client chez lui en tapant n'importe quoi. Déconnexion après 15 minutes d'inactivité, changement de mot de passe qui ferme les autres sessions.
- **Chaque opération d'argent ne s'exécute qu'une fois** : son jeton est consommé en base avant l'action (table `jetons_operation`), donc un double clic ou le rejeu du même cookie ne la répète pas.
- **Courriel vérifié** avant de recevoir de l'argent par Interac, mots de passe courants refusés, export CSV protégé contre l'injection de formules, `SECRET_KEY` obligatoire.
- Jeton anti-CSRF sur tous les formulaires, cookie `HttpOnly` et `SameSite=Lax`, en-têtes de sécurité (CSP, `X-Frame-Options`, `no-store`), requêtes SQL paramétrées, secret de la validation en deux étapes chiffré en base.
- Réponses Interac hachées en base, comme les mots de passe.

### Commandes de soutien

```bash
# Docker
docker compose exec web flask --app app changer-mot-de-passe client@exemple.ca
# Kubernetes
kubectl exec -it -n minibanque deploy/minibanque-web -- flask --app app changer-mot-de-passe client@exemple.ca
```

| Commande | Usage |
|---|---|
| `changer-mot-de-passe <courriel>` | Mot de passe oublié : en définit un nouveau (demandé à l'écran) et débloque l'accès |
| `reinitialiser-securite <courriel>` | Téléphone perdu : retire la validation en deux étapes et Face ID, et débloque l'accès |

## Tests

```powershell
# MySQL de test (jamais la vraie base : les tables de TEST_DB_NAME sont supprimées)
$env:TEST_DB_HOST="127.0.0.1"; $env:TEST_DB_PORT="3306"; $env:TEST_DB_USER="minibanque"; $env:TEST_DB_PASSWORD="test"; $env:TEST_DB_NAME="minibanque_test"
pip install -r app/requirements.txt pytest
pytest tests
```

`tests/test_metier.py` (16 tests) couvre : deux virements simultanés (un seul passe), virement tout ou rien, confirmation envoyée trois fois en même temps (une seule exécution), intérêts de l'épargne et de la carte, courriel non vérifié, blocage par adresse IP, limites d'inscription et de chèques, `SECRET_KEY` obligatoire, fermeture de compte. `tests/parcours_navigateur.py` est le parcours complet dans Chrome (Playwright, voir son en-tête) ; il n'a pas été relancé après les dernières modifications.

## Limites connues (prototype)

- Aucun vrai argent ni lien avec un vrai réseau : les virements Interac ne circulent qu'entre clients MiniBanque ; vers une autre adresse, ils restent en attente puis expirent après 30 jours.
- Aucun courriel n'est envoyé (avis Interac, code de vérification) : le code est écrit dans le journal de l'application, et affiché à l'écran si `AFFICHER_CODE_COURRIEL=1`. Quelqu'un peut réserver le courriel d'autrui à l'inscription (sans pouvoir recevoir d'Interac tant qu'il n'est pas vérifié) ; un vrai service libérerait les adresses non vérifiées.
- Intérêts simplifiés : pas de période de grâce sur la carte de crédit ; le paiement minimum et l'échéance sont indicatifs. Ils sont calculés quand un compte est touché ou consulté, et chaque jour par le CronJob.
- L'argent est fictif : 1 000 $ de bienvenue, et les chèques déposés ne sont pas vérifiés (photos contrôlées puis jetées, sans lecture du montant). Les limites (5 inscriptions par heure et par adresse, 5 000 $ de chèques par 24 h) freinent l'abus sans l'empêcher.
- L'affichage de certaines pages déclenche des écritures (paiements échus, virements expirés, intérêts) : acceptable sans planificateur, mais en production seul le CronJob devrait le faire.
- Le mot de passe de 10 caractères est un minimum pour un prototype ; une vraie banque exigerait aussi la vérification contre des fuites connues.
- Pas de récupération du mot de passe par courriel : voir les commandes de soutien.
- Interface conçue avec les skills UI/UX Pro Max et Frontend Design (voir `docs/design-system/MASTER.md`). Logo et couleurs originaux, aucun élément repris d'une vraie banque.
