# MiniBanque

Application bancaire à deux niveaux (frontend Flask + MySQL 8.0), conteneurisée avec Docker puis orchestrée avec Kubernetes.
Projet 8CLD876 : Loic Ngue Tchana, Kuedjeu Madeo Guy Landry, Fernand Dief Tatchum.

## Organisation du dépôt

```
minibanque/
├── app/                  # Partie 1 : code Flask, templates, CSS, requirements.txt
├── db/init.sql           # Partie 1 : schéma de la base
├── Dockerfile            # Partie 1 : image du frontend
├── docker-compose.yml    # Partie 1 : environnement local
├── .env.example          # Partie 1 : variables (sans vrais secrets)
├── k8s/                  # Partie 2 : manifestes Kubernetes
├── scripts/              # Partie 3 : déploiement, test de charge, démo
└── docs/                 # Partie 3 : rapport, captures
```

## Lancer en local (Docker)

Prérequis : Docker Desktop (ou Docker Engine + Compose v2). Rien d'autre à installer : ni Python ni MySQL.

1. Créer le fichier de configuration et remplir les mots de passe :

   ```bash
   cp .env.example .env
   ```

   Dans `.env`, remplir au minimum `DB_PASSWORD`, `MYSQL_ROOT_PASSWORD`, `SECRET_KEY` et **`ADMIN_MOT_DE_PASSE`** (premier agent ; 12 caractères au moins, avec trois sortes parmi minuscules, majuscules, chiffres et symboles). Sans `ADMIN_MOT_DE_PASSE`, `docker compose` refuse de démarrer.

2. Construire l'image et démarrer les deux conteneurs :

   ```bash
   docker compose up --build
   ```

3. Ouvrir http://localhost:8000 et se connecter avec `ADMIN_IDENTIFIANT` / `ADMIN_MOT_DE_PASSE` (voir « Connexion » plus bas).

Le premier démarrage prend environ 30 secondes : MySQL initialise la base avec `db/init.sql`, et le frontend attend que MySQL soit prêt.

Arrêter : `docker compose down`. Les données sont gardées dans le volume `mysql-data`.
Tout effacer, données comprises : `docker compose down -v`.

**Mettre à jour une installation qui tournait déjà sans connexion** (version 1.0) : `git pull`, ajouter `ADMIN_IDENTIFIANT` et `ADMIN_MOT_DE_PASSE` au `.env`, puis `docker compose up --build`. Inutile d'effacer le volume : l'application crée elle-même les nouvelles tables, et les comptes existants sont gardés.

## Publier l'image sur Docker Hub

```bash
docker login
docker compose build
docker push <compte-dockerhub>/minibanque-web:1.0
```

Pour la version suivante, passer `APP_VERSION=1.1` dans `.env`, puis reconstruire et pousser.

Vérifier chez un coéquipier (preuve « portable ») : il récupère le dépôt, crée son `.env`, puis

```bash
docker compose pull web
docker compose up
```

## Contrat avec les parties 2 et 3

| Élément | Valeur |
|---|---|
| Image | `<compte-dockerhub>/minibanque-web:<version>` |
| Port | 8000 (Gunicorn) |
| Vivacité | `GET /health` → 200 si le processus répond |
| Disponibilité | `GET /ready` → 200 si MySQL répond, 503 sinon |
| Variables | `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `SECRET_KEY`, `APP_VERSION`, `ADMIN_IDENTIFIANT`, `ADMIN_MOT_DE_PASSE` (dans le Secret, comme `DB_PASSWORD` et `SECRET_KEY`) ; facultatives : `COOKIE_SECURISE`, `SESSION_INACTIVITE_MINUTES`, `WEBAUTHN_RP_ID`, `WEBAUTHN_ORIGIN` |
| Sessions | Cookie signé par `SECRET_KEY` : **même `SECRET_KEY` sur tous les pods**, sinon un agent est déconnecté à chaque changement de pod |
| Utilisateur | UID 10001, non root |
| Schéma | `db/init.sql` (colonne `transactions.libelle`, tables `profil`, `utilisateurs`, `cles_acces`, `journal_securite` ; l'app crée ces tables elle-même si la base existait déjà) |
| Sondes | `/health` et `/ready` restent publiques : elles ne demandent pas de connexion |

Le nom du pod qui sert chaque page est affiché en bas de la barre latérale : pratique pour montrer la répartition de charge entre les réplicas.

## À mettre en place pour les parties 2 et 3 (version 1.1 avec connexion)

La version 1.1 ajoute la connexion des agents (voir « Connexion et double authentification »). Voici ce qui change pour Docker Hub, Kubernetes et la démo.

### 1. Publier l'image 1.1

```bash
# .env : APP_VERSION=1.1
docker compose build
docker push <compte-dockerhub>/minibanque-web:1.1
```

### 2. Secret Kubernetes : deux valeurs en plus

`ADMIN_IDENTIFIANT` et `ADMIN_MOT_DE_PASSE` créent le premier agent au démarrage, s'il n'en existe aucun. Ne jamais versionner les vraies valeurs : seul un modèle va dans Git.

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
  ADMIN_IDENTIFIANT: "admin"
  ADMIN_MOT_DE_PASSE: "a-remplacer-12-caracteres-min"
```

Ou en ligne de commande :

```bash
kubectl create secret generic minibanque-secret -n minibanque \
  --from-literal=DB_PASSWORD=... --from-literal=MYSQL_ROOT_PASSWORD=... \
  --from-literal=SECRET_KEY=... --from-literal=ADMIN_IDENTIFIANT=admin \
  --from-literal=ADMIN_MOT_DE_PASSE=...
```

### 3. Deployment du frontend

Injecter les nouvelles variables, en plus de celles qui existent déjà :

```yaml
        env:
          - name: ADMIN_IDENTIFIANT
            valueFrom: { secretKeyRef: { name: minibanque-secret, key: ADMIN_IDENTIFIANT } }
          - name: ADMIN_MOT_DE_PASSE
            valueFrom: { secretKeyRef: { name: minibanque-secret, key: ADMIN_MOT_DE_PASSE } }
          - name: SECRET_KEY
            valueFrom: { secretKeyRef: { name: minibanque-secret, key: SECRET_KEY } }
```

Points importants :

- **Même `SECRET_KEY` pour tous les pods.** La session est un cookie signé par cette clé. Avec des clés différentes, l'agent serait déconnecté dès que le Service l'envoie vers un autre pod. Elle chiffre aussi les secrets de l'application d'authentification : ne pas la changer une fois des agents inscrits.
- **Rien d'autre à changer** pour le HPA, les réplicas ou la répartition de charge : aucun état n'est gardé dans un pod (tout est en base ou dans le cookie), donc pas besoin de sessions « collantes ».
- **Sondes inchangées** : `/health` et `/ready` restent publiques et ne demandent pas de connexion.
- **ConfigMap `init.sql`** : reprendre le nouveau `db/init.sql` (3 tables ajoutées). Si le volume MySQL existe déjà, ce n'est pas obligatoire : l'application crée les tables au démarrage.

### 4. Accéder à l'application

| Accès | Mot de passe + code d'application | Face ID / empreinte |
|---|---|---|
| NodePort Minikube (`http://192.168.49.2:3xxxx`) | Oui | Non (adresse IP, pas de HTTPS) |
| `kubectl port-forward -n minibanque svc/minibanque-web 8000:8000` puis http://localhost:8000 | Oui | Oui |
| Ingress + TLS avec un nom de domaine (perspective) | Oui | Oui, aussi sur téléphone ; mettre `COOKIE_SECURISE=1` |

Une clé Face ID est liée à l'adresse : une clé créée sur `localhost` ne marche pas sur une autre adresse. Le code de l'application, lui, marche partout.

### 5. Créer les comptes de l'équipe

```bash
kubectl exec -it -n minibanque deploy/minibanque-web -- flask --app app creer-agent fernand
kubectl exec -it -n minibanque deploy/minibanque-web -- flask --app app creer-agent loic
```

Chaque agent active son application d'authentification à sa première connexion (code QR).

### 6. Test de charge et démo (partie 3)

- **Test de charge** : les pages de l'application redirigent maintenant vers `/connexion` (code 302) tant qu'on n'est pas connecté. Pour charger le CPU sans compte, viser la page de connexion, qui génère une vraie page HTML :
  ```bash
  hey -z 120s -c 50 http://<adresse>/connexion
  ```
  Ne pas cibler `POST /connexion` : 5 échecs bloquent le compte 15 minutes.
- **Scénario de démo** à ajouter : ouvrir l'application, montrer la redirection vers la connexion, se connecter (mot de passe puis Face ID ou code), montrer la page Sécurité et le journal, se déconnecter.
- **Résilience** : après la suppression du pod MySQL, les agents, leurs clés Face ID et les comptes sont toujours là (même volume persistant). Les agents connectés retrouvent leur session dès que MySQL répond.

### 7. Dépannage

| Problème | Solution |
|---|---|
| `docker compose` : « Renseignez ADMIN_MOT_DE_PASSE » | Ajouter `ADMIN_MOT_DE_PASSE` au `.env` |
| Page de connexion : « Aucun compte agent n'existe » | Variable `ADMIN_MOT_DE_PASSE` absente du pod, ou utiliser `creer-agent` |
| Déconnexion à chaque rafraîchissement | `SECRET_KEY` différente selon les pods |
| Bouton Face ID absent | Adresse ni HTTPS ni localhost : utiliser `port-forward` |
| « La page a expiré pour votre sécurité » | Formulaire envoyé après la fin de la session : recommencer |
| Agent bloqué, téléphone perdu ou mot de passe oublié | `reinitialiser-2fa` ou `changer-mot-de-passe` (voir « Gestion des agents ») |
| Code toujours refusé | Mettre l'heure du téléphone en automatique (le code dépend de l'heure) |

## Fonctionnalités

Créer, consulter et supprimer un compte ; déposer et retirer de l'argent ; virement entre comptes et historique (bonus).

| Page | Adresse |
|---|---|
| Vue d'ensemble | `/` |
| Liste et recherche des comptes | `/comptes?q=…&tri=recent\|solde\|nom` |
| Détail d'un compte, dépôt, retrait, virement | `/comptes/<id>?op=depot\|retrait\|virement` |
| Nouveau compte | `/comptes/nouveau` |
| Toutes les opérations, filtrables | `/operations?type=tout\|depots\|retraits\|virements` |
| Profil de l'agent (nom, contact, guichet, couleur d'avatar) | `/profil` |
| Connexion (étape 1 : mot de passe ; étape 2 : Face ID ou code) | `/connexion`, `/connexion/verification` |
| Sécurité : Face ID, mot de passe, activité récente | `/securite` |
| Sondes | `/health`, `/ready` |
Chaque opération sur un solde est atomique (transaction SQL + `SELECT … FOR UPDATE`) et un solde ne peut jamais devenir négatif.

## Connexion et double authentification

Toutes les pages demandent une connexion en deux étapes, sauf `/health` et `/ready`.

1. **Mot de passe** : identifiant + mot de passe (haché avec scrypt).
2. **Deuxième facteur**, au choix :
   - **Face ID, Touch ID, empreinte ou Windows Hello**, par une clé d'accès (passkey, norme WebAuthn). Le visage et l'empreinte ne quittent jamais l'appareil : MiniBanque ne stocke qu'une clé publique.
   - **Code à 6 chiffres** d'une application d'authentification (Google Authenticator, Microsoft Authenticator, Authy). Obligatoire à la première connexion : c'est le facteur de secours qui marche partout.

**Première connexion** : l'agent scanne un code QR avec son application, saisit le code, puis ajoute Face ID ou l'empreinte de son appareil depuis la page **Sécurité** (accessible depuis **Mon profil**).

**Protections** : blocage du compte 15 minutes après 5 échecs (mot de passe ou code), un code d'application ne sert qu'une fois, déconnexion automatique après 15 minutes d'inactivité, changement de mot de passe qui ferme les autres sessions, jeton anti-CSRF sur tous les formulaires, cookie `HttpOnly` et `SameSite=Lax`, en-têtes de sécurité (CSP, `X-Frame-Options`, `no-store`), journal des connexions sur la page Sécurité.

### Face ID : HTTPS ou localhost obligatoire

Les navigateurs n'autorisent Face ID (WebAuthn) que sur une adresse **HTTPS** ou sur **localhost**, et jamais sur une adresse IP. Sur une autre adresse, la page le signale et propose le code de l'application.

- Docker : http://localhost:8000 convient.
- Minikube : l'adresse `http://192.168.49.2:3xxxx` du NodePort ne convient pas pour Face ID. Utiliser
  `kubectl port-forward -n minibanque svc/minibanque-web 8000:8000` puis ouvrir http://localhost:8000.
- Sur un téléphone : il faut un nom de domaine en HTTPS (Ingress + TLS, ou un tunnel HTTPS).
  Derrière HTTPS, mettre `COOKIE_SECURISE=1`.
- Une clé d'accès est liée au nom de domaine : une clé créée sur `localhost` ne marche pas sur un autre domaine.

### Gestion des agents (commandes)

Le premier agent est créé au démarrage à partir de `ADMIN_IDENTIFIANT` et `ADMIN_MOT_DE_PASSE`, seulement si aucun agent n'existe. Ensuite :

```bash
# Docker
docker compose exec web flask --app app creer-agent fernand
# Kubernetes
kubectl exec -it -n minibanque deploy/minibanque-web -- flask --app app creer-agent fernand
```

| Commande | Usage |
|---|---|
| `creer-agent <identifiant>` | Nouvel agent (mot de passe demandé, jamais passé en argument) |
| `reinitialiser-2fa <identifiant>` | Téléphone perdu : efface le code d'application et les clés d'accès, et débloque le compte |
| `changer-mot-de-passe <identifiant>` | Mot de passe oublié : en définit un nouveau et débloque le compte |

## Limites connues

- Pas de récupération de mot de passe par courriel : un administrateur utilise `changer-mot-de-passe`.
- Le profil affiché dans l'en-tête (`/profil`) est commun à tous les agents.
- Interface « banque en ligne » blanc et rouge conçue avec les skills UI/UX Pro Max et Frontend Design (voir `docs/design-system/MASTER.md`). Logo et couleurs originaux, aucun élément repris d'une vraie banque. Sur téléphone (moins de 768 px), une barre d'onglets apparaît en bas de l'écran.
