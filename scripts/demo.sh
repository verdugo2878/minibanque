#!/usr/bin/env bash
# Scénario de démonstration finale (section 6 du cahier des charges), pas à pas : une pause entre chaque étape.
#
#   ./scripts/demo.sh                               # déploie la dernière image publiée (presir197/minibanque-web:latest)
#   ./scripts/demo.sh --local                       # construit aussi l'image de départ à partir du code (Minikube)
#   ./scripts/demo.sh --docker-hub-user moncompte   # image d'un autre compte Docker Hub
#   ./scripts/demo.sh --etape 3                     # une seule étape
# Options : --version-maj 2.1 (version de l'étape 6), --charge 180 (secondes de l'étape 5), --auto (sans pauses).
# L'étape 6 construit toujours la nouvelle version dans Minikube : aucune publication préalable n'est nécessaire.
set -uo pipefail

RACINE="$(cd "$(dirname "$0")/.." && pwd)"
USER_HUB="presir197"; MAJ="2.1"; CHARGE=180; LOCAL=0; AUTO=0; ETAPE=0
usage() { sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }
while [ $# -gt 0 ]; do
  case "$1" in
    -u|--docker-hub-user) USER_HUB="${2:?valeur manquante}"; shift 2 ;;
    --version-maj)        MAJ="${2:?valeur manquante}"; shift 2 ;;
    --charge)             CHARGE="${2:?valeur manquante}"; shift 2 ;;
    --etape)              ETAPE="${2:?valeur manquante}"; shift 2 ;;
    --local)              LOCAL=1; shift ;;
    --auto)               AUTO=1; shift ;;
    -h|--help)            usage 0 ;;
    *) echo "Option inconnue : $1" >&2; usage 1 ;;
  esac
done

attendre() { [ "$AUTO" = 1 ] || read -r -p "  -> Entrée pour continuer... " _; }
titre()    { echo; echo "================ ÉTAPE $1 : $2 ================"; echo "Preuve : $3"; }
etape()    { [ "$ETAPE" = 0 ] || [ "$ETAPE" = "$1" ]; }

if etape 1; then
  titre 1 "Portabilité : l'image publiée tourne sur n'importe quel poste" "Plus flexible (portabilité)"
  echo "Sur un autre poste, avec le dépôt cloné et un .env (copie de .env.example) :"
  echo "    docker pull $USER_HUB/minibanque-web:latest"
  echo "    docker compose up"
  echo "puis ouvrir http://localhost:8000 (le dépôt Docker Hub est public)."
  attendre
fi

if etape 2; then
  titre 2 "Déploiement sur Kubernetes et fonctionnalités F1 à F7" "Fonctionnalités F1–F7"
  args=(--docker-hub-user "$USER_HUB"); [ "$LOCAL" = 1 ] && args+=(--local)
  bash "$RACINE/scripts/deployer.sh" "${args[@]}"
  echo
  echo "Ouvrez http://localhost:8000 dans un second terminal : bash scripts/acces.sh"
  echo "Créez un compte, déposez, retirez, faites un virement (client démo : voir le README)."
  attendre
fi

if etape 3; then
  titre 3 "Suppression du pod MySQL : les comptes sont toujours là" "Plus résiliente (données)"
  bash "$RACINE/scripts/demo-resilience.sh" mysql
  attendre
fi

if etape 4; then
  titre 4 "Suppression d'un pod frontend : le service reste accessible" "Plus résiliente (service)"
  bash "$RACINE/scripts/demo-resilience.sh" web
  attendre
fi

if etape 5; then
  titre 5 "Test de charge : le HPA passe de 2 à 5 pods" "Plus flexible (charge)"
  echo "Dans un autre terminal, pour suivre en direct : kubectl get hpa -n minibanque -w"
  echo "Si le HPA est encore à plus de 2 pods, attendre son retour à 2 (environ 5 minutes) avant de commencer."
  attendre
  bash "$RACINE/scripts/test-charge.sh" "$CHARGE"
  attendre
fi

if etape 6; then
  titre 6 "Mise à jour progressive vers $MAJ, puis retour arrière" "Plus maintenable"
  args=(--version "$MAJ" --docker-hub-user "$USER_HUB" --local)
  bash "$RACINE/scripts/mise-a-jour.sh" "${args[@]}"
  echo
  echo "Retour arrière (kubectl rollout undo) :"
  kubectl rollout undo deployment/minibanque-web -n minibanque
  kubectl rollout status deployment/minibanque-web -n minibanque --timeout=180s
  kubectl get deploy minibanque-web -n minibanque -o jsonpath='Image en service : {.spec.template.spec.containers[0].image}{"\n"}'
fi
echo; echo "Scénario terminé."
