# MiniBanque

Banque en ligne à deux niveaux (frontend Flask + MySQL 8.0), conteneurisée avec Docker puis orchestrée avec Kubernetes.
Projet 8CLD876 : Loic Ngue Tchana, Kuedjeu Madeo Guy Landry, Fernand Dief Tatchum.

**Version 2.0** : application client inspirée des applications des grandes banques canadiennes (BMO, RBC) : inscription en ligne, comptes chèques et épargne, carte de crédit, virements, virements Interac, paiement de factures, dépôt mobile de chèque, recherche, Face ID. MiniBanque garde son propre nom et son propre logo : aucun élément d'une vraie banque n'est copié.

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
├── k8s/                  # Partie 2 : manifestes Kubernetes
├── scripts/              # Partie 3 : déploiement, test de charge, démo
├── tests/                # Test de bout en bout (Playwright) : 48 vérifications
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
| Dépôt de chèque | 2 500 $ au plus ; ni postdaté ni de plus de 6 mois ; le même chèque (émetteur + numéro) ne peut être déposé deux fois ; photos JPEG, PNG, HEIC ou WEBP de 10 Mo au plus |
| Fermeture d'un compte | Solde à 0 $, aucun Interac en attente ni paiement prévu dessus ; on garde au moins un produit ; le compte chèques ne se ferme pas tant qu'une carte de crédit est ouverte |
| Retrait au guichet (démonstration) | Multiples de 20 $, 1 000 $ au plus, refusé si la carte client est verrouillée |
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

2. Construire l'image et démarrer les deux conteneurs :

   ```bash
   docker compose up --build
   ```

3. Ouvrir http://localhost:8000, puis :
   - **Devenir client** pour créer un accès (courriel, mot de passe, 18 ans ou plus) ;
   - ou se connecter avec le client de démonstration : `demo@minibanque.ca` / `Banque2026` (valeurs de `.env.example`).

Pour essayer Interac entre deux personnes : créez un deuxième client dans une fenêtre de navigation privée, ajoutez son courriel comme destinataire, envoyez-lui un virement, puis déposez-le de son côté avec la réponse.

Le premier démarrage prend environ 30 secondes : MySQL initialise la base avec `db/init.sql`, et le frontend attend que MySQL soit prêt.

Arrêter : `docker compose down`. Les données sont gardées dans le volume `mysql-data`.
Tout effacer, données comprises : `docker compose down -v`.

**Passer de la version 1.x à la 2.0** : `git pull`, ajouter les nouvelles variables facultatives au `.env` (voir `.env.example`), puis `docker compose up --build`. Inutile d'effacer le volume : l'application crée ses nouvelles tables au démarrage ; les tables de la version 1 restent mais ne servent plus. Pour repartir d'une base propre : `docker compose down -v`.

## Publier l'image sur Docker Hub

```bash
docker login
docker compose build
docker push <compte-dockerhub>/minibanque-web:2.0
```

Pour la version suivante, changer `APP_VERSION` dans `.env`, puis reconstruire et pousser.

Vérifier chez un coéquipier (preuve « portable ») : il récupère le dépôt, crée son `.env`, puis

```bash
docker compose pull web
docker compose up
```

## Contrat avec les parties 2 et 3

| Élément | Valeur |
|---|---|
| Image | `<compte-dockerhub>/minibanque-web:<version>` (2.0 pour cette version) |
| Port | 8000 (Gunicorn) |
| Vivacité | `GET /health` → 200 si le processus répond (public, sans connexion) |
| Disponibilité | `GET /ready` → 200 si MySQL répond, 503 sinon (public, sans connexion) |
| Variables obligatoires | `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `SECRET_KEY`, `APP_VERSION` |
| Variables facultatives | `DEMO_COURRIEL`, `DEMO_MOT_DE_PASSE`, `BONUS_BIENVENUE`, `COOKIE_SECURISE`, `SESSION_INACTIVITE_MINUTES`, `WEBAUTHN_RP_ID`, `WEBAUTHN_ORIGIN` |
| Sessions | Cookie signé par `SECRET_KEY` : **la même `SECRET_KEY` sur tous les pods**, sinon le client est déconnecté quand le Service l'envoie vers un autre pod |
| Utilisateur | UID 10001, non root |
| Schéma | `db/init.sql` (10 tables) ; l'application crée aussi les tables au démarrage si la base existait déjà |

Le nom du pod qui sert chaque page est affiché en bas de chaque page : pratique pour montrer la répartition de charge entre les réplicas.

## À mettre en place pour les parties 2 et 3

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
| Client démo absent | `DEMO_COURRIEL` et `DEMO_MOT_DE_PASSE` absents du pod, ou mot de passe refusé (8 caractères, une lettre et un chiffre, sans la partie avant le @) : voir les journaux du pod |
| Déconnexion à chaque rafraîchissement | `SECRET_KEY` différente selon les pods |
| Bouton Face ID absent ou en erreur | Adresse ni HTTPS ni localhost : utiliser `port-forward` |
| « La page a expiré pour votre sécurité » | Formulaire envoyé après la fin de la session : recommencer |
| Client bloqué, téléphone perdu ou mot de passe oublié | Commandes de soutien ci-dessous |
| Code de l'application toujours refusé | Mettre l'heure du téléphone en automatique |
| Dépôt de chèque : erreur 413 | Augmenter la taille permise par l'Ingress (25 Mo) |

## Sécurité

- **Connexion par mot de passe** (un seul facteur, par défaut), haché avec scrypt. Courriel ou numéro de carte client comme identifiant.
- **Facultatif, dans Paramètres** :
  - **validation en deux étapes** : code d'une application d'authentification (Google Authenticator, Microsoft Authenticator…) après le mot de passe ;
  - **Face ID, Touch ID, empreinte ou Windows Hello** (clé d'accès WebAuthn) : permet de se connecter sans mot de passe. Le visage et l'empreinte ne quittent jamais l'appareil ; MiniBanque ne stocke qu'une clé publique.
- Blocage de l'accès 15 minutes après 5 échecs, déconnexion après 15 minutes d'inactivité, changement de mot de passe qui ferme les autres sessions.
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

## Limites connues (prototype)

- Aucun vrai argent ni lien avec un vrai réseau : les virements Interac ne circulent qu'entre clients MiniBanque ; vers une autre adresse, ils restent en attente puis expirent après 30 jours.
- Aucun courriel n'est envoyé (avis Interac, confirmation) : tout se voit dans l'application.
- Les intérêts de l'épargne et de la carte de crédit ne sont pas calculés ; le paiement minimum et l'échéance sont indicatifs.
- Les photos de chèque sont vérifiées (format, taille) puis jetées, sans lecture automatique du montant.
- Pas de récupération du mot de passe par courriel : voir les commandes de soutien.
- Interface conçue avec les skills UI/UX Pro Max et Frontend Design (voir `docs/design-system/MASTER.md`). Logo et couleurs originaux, aucun élément repris d'une vraie banque.
