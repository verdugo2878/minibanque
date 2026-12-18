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
