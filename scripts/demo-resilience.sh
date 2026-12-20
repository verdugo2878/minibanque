#!/usr/bin/env bash
# Preuves de résilience : (1) un pod du frontend supprimé est recréé sans interruption ; (2) le pod MySQL supprimé
# est recréé et les données (clients, comptes) sont toujours là grâce au volume persistant.
#
#   ./scripts/demo-resilience.sh [web|mysql|tout]      # « tout » par défaut
set -uo pipefail

QUOI="${1:-tout}"
case "$QUOI" in web|mysql|tout) ;; *) echo "Usage : demo-resilience.sh [web|mysql|tout]" >&2; exit 1 ;; esac

compter() {
  local mdp
  mdp="$(kubectl get secret minibanque-secret -n minibanque -o jsonpath='{.data.MYSQL_ROOT_PASSWORD}' | base64 -d)"
  kubectl exec -n minibanque deploy/mysql -- mysql -uroot "-p$mdp" -N \
    -e "SELECT COUNT(*) FROM minibanque.clients; SELECT COUNT(*) FROM minibanque.comptes_bancaires;" 2>/dev/null
}

resilience_web() {
  echo "=== 1. Suppression d'un pod du frontend ==="
  kubectl get pods -n minibanque -l app=minibanque-web
  pod="$(kubectl get pods -n minibanque -l app=minibanque-web -o name | head -n 1)"
  kubectl delete "$pod" -n minibanque --wait=false
  sleep 3
  kubectl get pods -n minibanque -l app=minibanque-web     # un nouveau pod apparaît, les autres continuent de servir
}

resilience_mysql() {
  echo "=== 2. Suppression du pod MySQL ==="
  echo "Avant (clients, comptes) :"; compter
  kubectl delete pod -n minibanque -l app=mysql
  echo "Pendant la panne, /ready répond 503 et les pages affichent « Service momentanément indisponible »."
  kubectl rollout status deployment/mysql -n minibanque --timeout=180s
  sleep 5
  echo "Après (mêmes chiffres attendus) :"; compter
}

[ "$QUOI" = web ] || [ "$QUOI" = tout ] && resilience_web
[ "$QUOI" = tout ] && echo
[ "$QUOI" = mysql ] || [ "$QUOI" = tout ] && resilience_mysql
exit 0
