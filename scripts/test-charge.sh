#!/usr/bin/env bash
# Test de charge : prouve l'autoscaling (de 2 à 5 pods). Crée un générateur de charge dans le cluster, observe le HPA,
# puis supprime le générateur. Prérequis : metrics-server (minikube addons enable metrics-server).
#
#   ./scripts/test-charge.sh [secondes]      # 240 par défaut
set -uo pipefail

SECONDES="${1:-240}"
RACINE="$(cd "$(dirname "$0")/.." && pwd)"

arreter() {
  echo "Arrêt du générateur de charge..."
  kubectl delete -f "$RACINE/k8s/outils/charge.yaml" --ignore-not-found
}
trap arreter EXIT   # nettoie aussi si on interrompt avec Ctrl+C

echo "État de départ :"; kubectl get hpa,pods -n minibanque -l app=minibanque-web
kubectl apply -f "$RACINE/k8s/outils/charge.yaml"

fin=$(( $(date +%s) + SECONDES ))
while [ "$(date +%s)" -lt "$fin" ]; do
  sleep 15
  echo "--- $(date +%H:%M:%S) ---"
  kubectl get hpa minibanque-web -n minibanque
  kubectl get pods -n minibanque -l app=minibanque-web --no-headers
done
trap - EXIT; arreter
echo "Le HPA redescend à 2 pods après environ 5 minutes sans charge : kubectl get hpa -n minibanque -w"
