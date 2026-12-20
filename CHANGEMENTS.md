# MiniBanque : version 2.1, corrections après analyse

Corrections de tous les points relevés dans l'analyse de la version 2.0, plus les manifestes Kubernetes.

### Mise à jour sans coupure, scénario de démonstration et cahier

- **`k8s/20-web.yaml`** : `preStop` (pause de 8 s) et `terminationGracePeriodSeconds: 30`. Sans cela, un pod en cours d'arrêt recevait encore une requête pendant la mise à jour progressive (1 perdue sur 43 mesurées). Après correction : 0 perdue sur 55 (deux mises à jour), et 0 sur 48 avec 5 pods.
- **`scripts/mise-a-jour.sh`** (nouveau) : mise à jour progressive avec une sonde qui mesure les requêtes perdues. **`scripts/demo.sh`** (nouveau) : scénario de démonstration en 6 étapes. **`scripts/demo-resilience.sh`** accepte `web`, `mysql` ou `tout`.
- **`scripts/mise-a-jour.ps1`, `scripts/demo.ps1`** (nouveaux) : équivalents PowerShell ; `demo-resilience.ps1` accepte `-Quoi web|mysql|tout`. Testés sur Minikube.
- **CI** : nouveau job « parcours » (application complète dans Docker Compose, parcours navigateur Playwright : Face ID, deux étapes, Interac…). Étapes rejouées en local avec une base neuve : réussi.
- **`docs/rapport/`** (nouveau) : rapport final, plan de présentation avec liste de contrôle, graphique de l'autoscaling et sorties brutes des essais (`preuves/`).
- **Cahier des charges** (version 2.1) : noms de scripts et de manifestes alignés sur le dépôt, arborescence complète (k8s/, .github/, README à la racine), versions d'image 2.0 / 2.1, critères F1 à F7, outil de charge réel, CI/CD retiré du « hors périmètre », CronJob et variables facultatives ajoutés.

## Corrigé dans l'application

| Problème relevé | Correction |
|---|---|
| Le courriel n'était jamais vérifié alors qu'il sert à recevoir de l'argent Interac | Vérification par code à 6 chiffres (`/parametres/courriel`). Un courriel non vérifié ne reçoit pas de virement, ne voit pas ceux en attente et ne peut pas activer le dépôt automatique. Le code est écrit dans le journal de l'application (courriel simulé), et affiché à l'écran si `AFFICHER_CODE_COURRIEL=1` |
| Un double clic sur « Confirmer » pouvait exécuter l'opération deux fois | Le jeton de l'opération est consommé en base (table `jetons_operation`) avant l'action. Un test lance trois confirmations simultanées : une seule passe |
| Argent fictif sans limite | 5 inscriptions par heure et par adresse IP, plafond de 5 000 $ de chèques par 24 h. Les limites restent documentées comme limites du prototype |
| Intérêts annoncés (1,25 % et 20,99 %) mais non calculés | Calcul réel : comptés chaque jour, versés le 1er du mois avec une ligne « Intérêts » au relevé ; pris en charge à l'affichage et par le CronJob |
| `SECRET_KEY` avait une valeur par défaut | L'application refuse de démarrer sans `SECRET_KEY` (sauf `MINIBANQUE_DEV=1`, pour un essai local) |
| Adresses IP fausses derrière un Ingress | `PROXIES_DE_CONFIANCE` (0 par défaut : un en-tête `X-Forwarded-For` n'est cru que si on le demande) |
| Mot de passe faible (8 caractères) | 10 caractères, une lettre et un chiffre, liste de mots de passe courants refusés |
| Un inconnu pouvait bloquer le compte d'un client en échouant 5 fois | Blocage par client **et** par adresse IP (table `tentatives_connexion`) ; blocage général seulement après 20 échecs |
| Export CSV : injection de formule Excel | Les cellules qui commencent par `=`, `+`, `-` ou `@` sont neutralisées |
| Écritures à chaque affichage (virements expirés) | Au plus une fois par minute et par pod ; tâches complètes dans `flask --app app traiter-taches` (CronJob) |
| `debug=True` en dur | Seulement avec `MINIBANQUE_DEV=1` |

## Ajouté

- **`k8s/`** : namespace, ConfigMap, MySQL + volume persistant, frontend (2 pods, sondes, non root), HPA 2 à 5 pods, CronJob. Essayés sur Minikube : déploiement, autoscaling, résilience, mise à jour progressive et retour arrière réussis.
- **`scripts/`** : `deployer`, `acces`, `test-charge`, `demo-resilience` (en PowerShell `.ps1` et en bash `.sh`), `mise-a-jour.sh`, `demo.sh`, `ci/smoke-k8s.sh`.
- **`.github/`** : CI (tests, manifestes, image, déploiement de contrôle dans kind) et CD (publication sur Docker Hub), Dependabot. Pas encore exécutés sur GitHub.
- **`tests/test_metier.py`** : 16 tests pytest sur MySQL (concurrence, doubles envois, intérêts, courriel, blocage par IP, limites). Le parcours Playwright devient `tests/parcours_navigateur.py` ; il a été adapté (vérification du courriel) mais pas relancé.
- Nouvelles variables : `AFFICHER_CODE_COURRIEL`, `INSCRIPTIONS_PAR_HEURE`, `PROXIES_DE_CONFIANCE`, `MINIBANQUE_DEV`.
- Base : 2 tables (`tentatives_connexion`, `jetons_operation`) et 6 colonnes (`clients.courriel_verifie`, `code_courriel*`, `comptes_bancaires.interets_courus`, `maj_interets`). Une base 2.0 existante est mise à niveau au démarrage, sans perte de données (vérifié).

## Pas corrigé (limites assumées, voir le README)

- Un courriel peut être réservé à l'inscription par quelqu'un d'autre (il ne peut pas recevoir d'Interac sans le vérifier).
- Les photos de chèque ne sont pas conservées ni lues.
- Pas de période de grâce sur la carte de crédit.

# MiniBanque : version 2.0, banque en ligne pour les clients

## Ce qui change

- **L'application devient une banque en ligne pour les clients**, sur le modèle des applications de BMO ou RBC (fonctionnement et règles, sans reprendre leur nom ni leur logo). Elle remplace la console d'agent des versions 1.x.
- **Inscription en ligne** : le client reçoit une carte client et un compte chèques (avec un dépôt de bienvenue fictif).
- **Connexion par mot de passe seul** (un facteur). La validation en deux étapes et Face ID deviennent **facultatives**, dans Paramètres. Face ID permet aussi de se connecter sans mot de passe.
- **Produits** : compte chèques, compte d'épargne, carte de crédit (limite, solde dû, paiement minimum, verrouillage).
- **Opérations** : virement entre ses comptes et paiement de la carte, virement Interac (destinataires, question de sécurité, annulation, dépôt, refus, dépôt automatique, historique, expiration), paiement de factures (immédiat ou prévu, annulation), dépôt mobile de chèque, recherche dans toutes les opérations, export CSV, fermeture de compte.
- **Trois étapes** pour chaque opération d'argent : saisie, vérification, confirmation avec numéro.
- **Nouveaux fichiers** : `app/banque.py` (règles métier), nouveaux gabarits dans `app/templates/`.
- **Base de données** : 10 nouvelles tables (voir `db/init.sql`), créées aussi par l'application au démarrage. Les tables de la version 1 ne servent plus.
- **Variables** : `ADMIN_IDENTIFIANT` et `ADMIN_MOT_DE_PASSE` sont retirées ; nouvelles variables facultatives `DEMO_COURRIEL`, `DEMO_MOT_DE_PASSE` (client de démonstration) et `BONUS_BIENVENUE`.
- **Tests** : 48 vérifications de bout en bout dans Chrome (inscription, comptes, virements, Interac entre deux clients, factures, chèques, carte, recherche, Face ID, validation en deux étapes).

## Image Docker Hub par défaut

- Les scripts (`deployer`, `mise-a-jour`, `demo`) et `docker-compose.yml` utilisent par défaut `presir197/minibanque-web:latest` (avant : compte `minibanque` et version 2.0, qui n'existent pas sur Docker Hub).
- Dans Kubernetes, une image téléchargée est démarrée avec `imagePullPolicy: Always` ; une image construite sur place (`-Local`) garde `IfNotPresent`. Relancer le déploiement sur la même image (`latest` ou reconstruite) redémarre les copies une par une, sans coupure.
- Docker Compose : `docker compose up` télécharge la dernière image (`pull_policy: always`) ; `docker compose up --build` construit à partir du code.
- L'étape 6 de la démonstration construit toujours la nouvelle version dans Minikube (`mise-a-jour -Local`, qui passe alors la politique à `IfNotPresent`) : aucune publication préalable n'est nécessaire.

## À faire pour les parties 2 et 3

Voir la section « À mettre en place pour les parties 2 et 3 » du README : image 2.0, Secret (`DEMO_*` facultatives, plus besoin de `ADMIN_*`), même `SECRET_KEY` sur tous les pods, `port-forward` pour Face ID, test de charge sur `/connexion`.

# MiniBanque : connexion sécurisée (version 1.1)

## Ce qui change

- **Connexion obligatoire en deux étapes** sur toutes les pages, sauf `/health` et `/ready` (sondes Kubernetes inchangées).
  - Étape 1 : identifiant + mot de passe, haché avec scrypt.
  - Étape 2 : **Face ID, Touch ID, empreinte ou Windows Hello** (clé d'accès WebAuthn), ou **code à 6 chiffres** d'une application d'authentification (TOTP). Le code est activé à la première connexion par code QR.
- **Nouvelles pages**, dessinées avec la skill UI/UX Pro Max dans le style existant (`docs/design-system/MASTER.md`) : connexion, vérification, activation, Sécurité (`/securite`, accessible depuis Mon profil). Bouton **Se déconnecter** dans l'en-tête.
- **Protections** : blocage 15 min après 5 échecs, anti-rejeu des codes, déconnexion après 15 min d'inactivité, jeton anti-CSRF (Flask-WTF) sur tous les formulaires, en-têtes de sécurité (CSP, X-Frame-Options, no-store), secret TOTP chiffré en base, journal de sécurité.
- **Nouveaux fichiers** : `app/auth.py`, `app/templates/auth/`, `app/static/js/auth.js`, `app/static/favicon.svg`.
- **Base de données** : tables `utilisateurs`, `cles_acces`, `journal_securite` (dans `db/init.sql` ; l'application les crée aussi sur une base existante, sans perte de données).
- **Dépendances ajoutées** : Flask-WTF, pyotp, qrcode, webauthn ; `cryptography` passe en 46.0.3 (exigée par webauthn).

## À faire pour les parties 2 et 3

- Ajouter `ADMIN_MOT_DE_PASSE` au **Secret** Kubernetes (et `ADMIN_IDENTIFIANT` au Secret ou à la ConfigMap), puis l'injecter dans le Deployment du frontend.
- Garder la **même `SECRET_KEY`** pour tous les pods (déjà le cas si elle vient du Secret).
- Pour la démo Face ID : `kubectl port-forward -n minibanque svc/minibanque-web 8000:8000`, puis http://localhost:8000 (voir le README).
- Script de test de charge : il doit maintenant se connecter, ou viser `/health`.

# MiniBanque : changements de la partie 1 (interface v3)

## Ce qui change

- **Nouvelle interface, conçue avec les skills UI/UX Pro Max et Frontend Design.** Le système de design est décrit dans `docs/design-system/MASTER.md`.
  - Style « Minimalism & Swiss », recommandé par UI/UX Pro Max pour une banque traditionnelle.
  - Police IBM Plex Sans, servie par l'application (`app/static/fonts/`, licence OFL) : aucun appel à Google Fonts. La page s'affiche aussi dans le cluster sans Internet.
  - Blanc et rouge : un bandeau rouge porte le titre de chaque page et son chiffre clé. Le reste de la page est blanc et présenté comme un relevé bancaire, avec des chiffres alignés en colonne.
  - Sur téléphone (moins de 768 px) : barre de 5 onglets en bas de l'écran, avec les zones de sécurité respectées.
- **Les erreurs s'affichent sous le champ en cause**, en plus du message en haut de la page (champ marqué `aria-invalid`, message relié par `aria-describedby`).
  - Pour cela, `ErreurMetier` (dans `app/db.py`) reçoit un 2e argument facultatif, `champ`.
  - Une nouvelle fonction `signaler()` dans `app/app.py` remplace `flash(str(e), "erreur")`.
- **Accessibilité :**
  - contrastes vérifiés (texte au moins 4,5:1, bordure des champs 4,8:1) ;
  - focus clavier visible et lien « Aller au contenu » ;
  - le graphique ne dépend plus de la couleur seule (débits hachurés, tableau caché pour les lecteurs d'écran) ;
  - les animations sont coupées si l'utilisateur a activé « réduire les animations ».
- **Correction d'un bug :** un virement vers un identifiant de compte invalide renvoyait une erreur 500. Il affiche maintenant « Compte destinataire invalide. »
- **Couleurs d'avatar du profil :** `rouge`, `bordeaux`, `gris`, `vert` (défaut : `rouge`). Une base qui contient encore une ancienne couleur fonctionne quand même.
- **Nouveaux filtres d'affichage** dans `app/app.py` : `jour_mois` (« 13 déc. ») et `heure`.
- **Aperçus** dans `docs/apercu/` : 7 pages, sur ordinateur et sur téléphone, dont une page en erreur.

## Ce qui ne change pas (contrat avec les parties 2 et 3)

| Élément | Valeur |
|---|---|
| Image | `<compte-dockerhub>/minibanque-web:<version>` |
| Port | 8000 (Gunicorn) |
| Sondes | `GET /health` (vivacité), `GET /ready` (disponibilité : 503 si MySQL ne répond pas) |
| Variables | `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `SECRET_KEY`, `APP_VERSION` |
| Schéma | `db/init.sql` : tables `comptes`, `transactions`, `profil` (seul le défaut de `profil.couleur` passe à `rouge`) |
| Routes | `/`, `/comptes`, `/comptes/nouveau`, `/comptes/<id>`, `/comptes/<id>/operation`, `/comptes/<id>/supprimer`, `/operations`, `/profil` |
| Dockerfile, docker-compose.yml, .env.example | Inchangés (les polices sont dans `app/`, donc copiées dans l'image par `COPY app/ .`) |

Le nom du pod reste affiché au bas de chaque page et dans « État du service » sur l'accueil : c'est ce qui montre la répartition de charge entre les réplicas pendant la démo.

## Tests effectués

L'application a été lancée sur une base MySQL réelle (MariaDB 10.11). Les 21 vérifications fonctionnelles passent :
- sondes ;
- création de compte, avec refus si le titulaire est vide ;
- dépôt ;
- retrait supérieur au solde refusé ;
- montant négatif refusé ;
- virement, et virement vers un identifiant invalide ;
- les 10 pages, le profil, la suppression et la page 404.

Les 5 vérifications des erreurs sous les champs passent aussi :
- retrait trop élevé ;
- titulaire vide ;
- solde initial invalide ;
- courriel invalide ;
- aucune erreur affichée après une opération réussie.
