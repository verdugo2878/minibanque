# MiniBanque : système de design (référence)

Ce système de design a été établi avec la skill **UI/UX Pro Max**. Le profil produit retenu est « Banking / Traditional Finance », avec le style **Minimalism & Swiss Style + Accessible & Ethical** et la police **IBM Plex Sans**. La direction visuelle a ensuite été affinée avec la skill **Frontend Design**.

La base de données de la skill proposait une palette marine et or. Elle a été **remplacée par le blanc et rouge demandé** : le rouge sert à la marque et aux actions, l'encre ardoise au texte. Cette palette ne vient donc pas de la base de la skill. Les contrastes ont été vérifiés à la main (voir plus bas).

## Couleurs

| Rôle | Jeton CSS | Valeur | Contraste sur blanc |
|---|---|---|---|
| Marque, action principale, bandeau | `--rouge` | `#C8102E` | 5,9:1 |
| Survol, suppression | `--rouge-fonce` | `#8F0A1F` | 9,4:1 |
| Fond d'alerte | `--rouge-voile` | `#FBEAED` | sans objet |
| Texte | `--encre` | `#0F172A` | 17,9:1 |
| Texte secondaire | `--ardoise` | `#475569` | 7,6:1 |
| Crédits (toujours avec le signe +) | `--vert` | `#15803D` | 5,0:1 |
| Bordure des champs | sans jeton | `#64748B` | 4,8:1 (3:1 requis) |
| Filets | `--trait`, `--trait-fort` | `#E2E8F0`, `#CBD5E1` | décoratifs |
| Focus clavier | `--focus` | `#1D4ED8` | 6,7:1 |

Le rouge n'est **jamais** la seule façon de transmettre une information :
- les montants portent le signe + ou − ;
- un texte caché précise « Crédit » ou « Débit » pour les lecteurs d'écran ;
- dans le graphique, les débits sont hachurés et un tableau caché donne les mêmes valeurs.

## Typographie

- **IBM Plex Sans** en 400, 500, 600 et 700, servie par l'application (`app/static/fonts/`, licence OFL). La page n'appelle aucun service externe.
- **Chiffres tabulaires** sur toute la page (`font-feature-settings: "tnum"`), pour que les montants s'alignent en colonne.
- **Échelle :** 13, 14, 16 (texte de base), 20, 24, 36 px.
- **Aucune majuscule** dans les libellés : les titres et libellés suivent la casse de la phrase.

## Mise en page

- **En-tête blanc** collant : logo, menu, recherche, profil.
- **Bandeau rouge pleine largeur** : c'est le seul élément fort de l'interface. Il porte le titre de la page et le chiffre clé (avoirs totaux, solde du compte).
- **Grille de 12 colonnes**, largeur maximale de 1 120 px. Les blocs larges occupent 7 colonnes, les blocs étroits 5.
- **Blocs sans boîte ni ombre :** un filet d'encre de 2 px au-dessus du titre, puis le contenu présenté comme un relevé bancaire (date, description, montant, solde).
- **Espacements** sur une grille de 4 px : 4, 8, 12, 16, 24, 32, 48.
- **Téléphone (moins de 768 px)** :
  - le menu du haut est remplacé par une barre de 5 onglets en bas de l'écran, qui respecte les zones de sécurité (`env(safe-area-inset-bottom)`) ;
  - les colonnes passent l'une sous l'autre.

## Interaction et accessibilité

- **Cibles tactiles :** 48 px de haut pour les champs et les boutons, 44 px au minimum sur téléphone.
- **Transitions :** 180 ms sur les couleurs seulement, aucune animation qui déplace la mise en page. Elles sont coupées si l'utilisateur a activé « réduire les animations ».
- **Focus clavier :** bien visible (contour bleu de 3 px) ; un lien d'évitement mène directement au contenu.
- **Erreurs :** le message s'affiche en haut de la page et **sous le champ en cause**. Le champ porte `aria-invalid` et `aria-describedby` (attribut `champ` de `ErreurMetier` dans `db.py`).
- **Suppression d'un compte :** toujours précédée d'un dialogue de confirmation (`role="alertdialog"`) qui rappelle le solde et le nombre d'opérations.

## À éviter (anti-modèles relevés par les skills)

- Dégradés violets ou roses, cartes identiques avec la même ombre, libellés en majuscules, chaînes de métadonnées séparées par des points médians.
- Copier le logo, le nom ou la charte d'une vraie banque : l'identité MiniBanque est originale.
