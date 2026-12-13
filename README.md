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

2. Construire l'image et démarrer les deux conteneurs :

   ```bash
   docker compose up --build
   ```

3. Ouvrir http://localhost:8000

Le premier démarrage prend environ 30 secondes : MySQL initialise la base avec `db/init.sql`, et le frontend attend que MySQL soit prêt.

Arrêter : `docker compose down`. Les données sont gardées dans le volume `mysql-data`.
Tout effacer, données comprises : `docker compose down -v`.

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
| Variables | `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `SECRET_KEY`, `APP_VERSION` |
| Utilisateur | UID 10001, non root |
| Schéma | `db/init.sql` (colonne `transactions.libelle` et table `profil` ajoutées ; l'app crée `profil` elle-même si la base existait déjà) |

Le nom du pod qui sert chaque page est affiché en bas de la barre latérale : pratique pour montrer la répartition de charge entre les réplicas.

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
| Sondes | `/health`, `/ready` |
Chaque opération sur un solde est atomique (transaction SQL + `SELECT … FOR UPDATE`) et un solde ne peut jamais devenir négatif.

## Limites connues

- Pas de protection CSRF sur les formulaires ni d'authentification des utilisateurs (prévu dans les perspectives).
- Interface « banque en ligne » blanc et rouge conçue avec les skills UI/UX Pro Max et Frontend Design (voir `docs/design-system/MASTER.md`). Logo et couleurs originaux, aucun élément repris d'une vraie banque. Sur téléphone (moins de 768 px), une barre d'onglets apparaît en bas de l'écran.
