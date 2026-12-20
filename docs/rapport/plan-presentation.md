# Plan de présentation (environ 17 minutes)

Fichier : `docs/rapport/MiniBanque_presentation.pptx` (22 diapositives, notes de l'orateur dans chacune). Le propos reste volontairement peu technique : « copies » pour les pods, « boîtes » pour les conteneurs.

## Diapositives

| # | Titre | Contenu | Durée |
|---|---|---|---|
| 1 | MiniBanque | Titre du projet (conteneuriser et orchestrer une application bancaire avec Docker et Kubernetes), équipe, cours 8CLD876 | 0,5 min |
| 2 | MiniBanque en une minute | Le défi, la solution, le résultat | 1 min |
| 3 | Le défi : une banque ne peut pas s'arrêter | Disponibilité, jour de paie, panne, mise à jour ; la question centrale | 1 min |
| 4 | Exemple concret : un jour de paie | Jour normal, pic de demande, problème sans renforts | 0,5 min |
| 5 | L'application | Deux captures (tableau de bord, virement Interac) ; l'application n'est que le support | 1 min |
| 6 | Les opérations du quotidien | Trois captures (carte de crédit, factures, chèque) ; plafonds et opérations en trois étapes | 0,5 min |
| 7 | La version téléphone | Quatre captures (accueil, Interac, menu Plus, carte) ; navigation en bas, Face ID | 0,5 min |
| 8 | Ce que MiniBanque sait faire | Tableau : comptes, virements, factures, chèques, sécurité, tâches de nuit, avec ce qui les rend fiables | 0,5 min |
| 9 | Sécurité | Trois captures (connexion, deux étapes, virement en trois étapes) ; jamais d'exécution en double | 1 min |
| 10 | Notre solution : trois idées simples | La boîte (Docker), le chef d'orchestre (Kubernetes), les renforts (autoscaling) | 1 min |
| 11 | Comment tout est organisé | Schéma : clients, porte d'entrée, 2 à 5 copies, base de données, disque séparé, tâche de nuit, Kubernetes | 1 min |
| 12 | Sous le capot : Docker et Kubernetes | Image non root sans secret, ConfigMap et Secret, MySQL et disque persistant, sondes et pause de 8 s, HPA, CronJob | 1,5 min |
| 13 | L'automatisation | Six étapes : tests, image, manifestes, cluster d'essai, parcours navigateur, Docker Hub | 1 min |
| 14 | Preuve 1 : l'application s'adapte à la charge | Graphique CPU et nombre de copies (capture du test) : 2 → 5 en moins de 2 min, retour à 2 environ 3,5 min après | 1,5 min |
| 15 | Preuve 2 : une panne ne fait pas tomber la banque | Copie supprimée, base supprimée, données intactes | 1 min |
| 16 | Preuve 3 : mettre à jour sans interrompre le service | 1 demande perdue sur 43, puis 0 sur 165 après la pause avant arrêt | 1 min |
| 17 | Les résultats en un coup d'œil | Trois cartes : autoscaling, pannes, mises à jour | 0,5 min |
| 18 | Ce que les problèmes nous ont appris | Requête perdue (preStop), pyotp et CI au vert, `.dockerignore` et Minikube, Dependabot | 1 min |
| 19 | Ce que le projet ne fait pas (encore) | Local, services simulés, pistes (cluster hébergé, HTTPS, vrai courriel) | 0,5 min |
| 20 | Conclusion | Portable, résistante, souple ; questions | 0,5 min |
| 21 | Ressources | Dépôt GitHub, image Docker Hub, rapport, cahier, preuves, README | 0,5 min |
| 22 | Merci | Fin | , |

Total : environ 17 minutes. Si le temps imparti est plus court, les diapositives 6, 7, 8 et 21 peuvent être sautées sans perdre le fil.

Les diapositives 12 et 18 résument les détails techniques (sondes `/health` et `/ready`, Secret aléatoire, `preStop`, `.dockerignore`, Dependabot, `pyotp`). Le détail complet est dans le rapport (`Rapport_MiniBanque.docx`) et sert de réserve pour les questions.

Pas de démonstration en direct : la présentation porte uniquement sur le projet. N'importe qui peut ensuite rejouer l'essai complet avec `scripts/demo.sh --auto` ou `scripts/demo.ps1 -Auto` (README, section « Essayer l'application et rejouer la démonstration complète »). Les preuves déjà mesurées sont dans le rapport et dans `docs/rapport/preuves/`.
