#!/usr/bin/env bash
# Ouvre l'application sur http://localhost:8000 (port-forward). Face ID / empreinte ne marchent que sur localhost ou en HTTPS.
# Autre port local : ./scripts/acces.sh 8080
PORT="${1:-8000}"
echo "MiniBanque sur http://localhost:$PORT  (Ctrl+C pour arrêter)"
exec kubectl port-forward -n minibanque svc/minibanque-web "$PORT:8000"
