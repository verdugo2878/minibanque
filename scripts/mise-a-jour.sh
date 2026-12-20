#!/usr/bin/env bash
# Mise à jour progressive du frontend vers une nouvelle version de l'image, avec preuve d'absence d'interruption :
# un pod « sonde » interroge /ready chaque seconde, depuis le cluster, pendant toute la mise à jour.
#
#   ./scripts/mise-a-jour.sh --version 2.1 --local                 # construit l'image 2.1 dans Minikube puis met à jour
#   ./scripts/mise-a-jour.sh --version 2.1 --docker-hub-user moi   # image déjà publiée sur Docker Hub
# Pour revenir en arrière : kubectl rollout undo deployment/minibanque-web -n minibanque
set -uo pipefail

USER_HUB="presir197"; VERSION=""; LOCAL=0
usage() { sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }
while [ $# -gt 0 ]; do
  case "$1" in
    -u|--docker-hub-user) USER_HUB="${2:?valeur manquante}"; shift 2 ;;
    -v|--version)         VERSION="${2:?valeur manquante}"; shift 2 ;;
    --local)              LOCAL=1; shift ;;
    -h|--help)            usage 0 ;;
    *) echo "Option inconnue : $1" >&2; usage 1 ;;
  esac
done
[ -n "$VERSION" ] || { echo "Indiquez la nouvelle version : --version 2.1" >&2; usage 1; }

RACINE="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE="$USER_HUB/minibanque-web:$VERSION"
NS=minibanque

if [ "$LOCAL" = 1 ]; then
  echo "Construction de l'image $IMAGE dans Minikube..."
  minikube image build -t "$IMAGE" "$RACINE" >/dev/null 2>&1 || true
  images="$(minikube image ls)"
  grep -qF "$IMAGE" <<<"$images" || { echo "La construction de l'image a échoué." >&2; exit 1; }
fi

echo "Version actuelle : $(kubectl get deploy minibanque-web -n $NS -o jsonpath='{.spec.template.spec.containers[0].image}')"
kubectl delete pod sonde -n $NS --ignore-not-found >/dev/null
kubectl run sonde -n $NS --image=busybox:1.36 --restart=Never --command -- sh -c \
  'ok=0; ko=0; while true; do if wget -q -T 2 -O /dev/null http://minibanque-web:8000/ready; then ok=$((ok+1)); else ko=$((ko+1)); fi; echo "ok=$ok ko=$ko"; sleep 1; done' >/dev/null
kubectl wait --for=condition=Ready pod/sonde -n $NS --timeout=60s >/dev/null || { echo "La sonde ne démarre pas." >&2; exit 1; }
sleep 3

echo "Mise à jour vers $IMAGE (maxUnavailable: 0, maxSurge: 1)..."
if [ "$LOCAL" = 1 ]; then
  # Image construite dans Minikube, absente de Docker Hub : elle ne doit pas être téléchargée (IfNotPresent), en une seule mise à jour.
  kubectl patch deployment minibanque-web -n $NS -p \
    "{\"spec\":{\"template\":{\"spec\":{\"containers\":[{\"name\":\"web\",\"image\":\"$IMAGE\",\"imagePullPolicy\":\"IfNotPresent\"}]}}}}"
else
  kubectl set image deployment/minibanque-web web="$IMAGE" -n $NS
fi
kubectl rollout status deployment/minibanque-web -n $NS --timeout=300s
STATUT=$?
sleep 3
RESULTAT="$(kubectl logs sonde -n $NS --tail=1)"
kubectl delete pod sonde -n $NS --ignore-not-found >/dev/null

echo
kubectl get pods -n $NS -l app=minibanque-web
echo "Image en service : $(kubectl get deploy minibanque-web -n $NS -o jsonpath='{.spec.template.spec.containers[0].image}')"
echo "Sonde pendant la mise à jour : $RESULTAT   (ko=0 : aucune requête perdue)"
[ "$STATUT" = 0 ] || { echo "La mise à jour a échoué : kubectl rollout undo deployment/minibanque-web -n $NS" >&2; exit 1; }
case "$RESULTAT" in *"ko=0") exit 0 ;; *) echo "Des requêtes ont échoué pendant la mise à jour." >&2; exit 1 ;; esac
