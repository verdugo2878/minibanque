#!/usr/bin/env bash
# Déploie MiniBanque sur le cluster courant avec une image déjà présente (kind, Minikube) et vérifie qu'elle répond.
# Usage : bash scripts/ci/smoke-k8s.sh minibanque-web:ci
# Les secrets sont générés au hasard pour ce test : rien n'est lu ni écrit ailleurs.
set -euo pipefail

IMAGE="${1:?Usage : smoke-k8s.sh <image>}"
RACINE="$(cd "$(dirname "$0")/../.." && pwd)"
NS=minibanque
PORT="${PORT:-8000}"        # autre port local si 8000 est occupé : PORT=18000 bash scripts/ci/smoke-k8s.sh ...

echo "== Cluster : $(kubectl config current-context) | image : $IMAGE"
kubectl apply -f "$RACINE/k8s/00-namespace.yaml"

if ! kubectl get secret minibanque-secret -n "$NS" >/dev/null 2>&1; then
  kubectl create secret generic minibanque-secret -n "$NS" \
    --from-literal=DB_PASSWORD="$(openssl rand -hex 16)" \
    --from-literal=MYSQL_ROOT_PASSWORD="$(openssl rand -hex 16)" \
    --from-literal=SECRET_KEY="$(openssl rand -hex 32)" \
    --from-literal=DEMO_COURRIEL=demo@minibanque.ca \
    --from-literal=DEMO_MOT_DE_PASSE=Banque2026
fi

kubectl create configmap mysql-init -n "$NS" --from-file=init.sql="$RACINE/db/init.sql" --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f "$RACINE/k8s/01-configmap.yaml"
kubectl apply -f "$RACINE/k8s/10-mysql.yaml"
kubectl rollout status deployment/mysql -n "$NS" --timeout=240s

for f in 20-web.yaml 40-cronjob.yaml; do
  sed "s#IMAGE_A_REMPLACER#$IMAGE#g" "$RACINE/k8s/$f" | kubectl apply -f -
done
kubectl apply -f "$RACINE/k8s/30-hpa.yaml"
kubectl rollout status deployment/minibanque-web -n "$NS" --timeout=240s

echo "== Vérification HTTP"
kubectl port-forward -n "$NS" svc/minibanque-web "$PORT:8000" >/dev/null 2>&1 &
PF=$!
trap 'kill $PF 2>/dev/null || true' EXIT
for _ in $(seq 1 30); do curl -fs "http://localhost:$PORT/health" >/dev/null 2>&1 && break; sleep 2; done

code() { curl -s -o /dev/null -w '%{http_code}' "$1"; }
[ "$(code "http://localhost:$PORT/health")" = 200 ]    || { echo "/health ne répond pas 200"; exit 1; }
[ "$(code "http://localhost:$PORT/ready")" = 200 ]     || { echo "/ready ne répond pas 200 (MySQL injoignable ?)"; exit 1; }
[ "$(code "http://localhost:$PORT/connexion")" = 200 ] || { echo "/connexion ne répond pas 200"; exit 1; }
echo "== OK : $(kubectl get pods -n "$NS" --no-headers | wc -l) pods, application joignable"
