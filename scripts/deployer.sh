#!/usr/bin/env bash
# Déploie MiniBanque sur le cluster Kubernetes courant (Minikube par défaut) : namespace, Secret, MySQL, frontend, HPA, CronJob.
# Équivalent Linux / macOS / Git Bash de deployer.ps1.
#
#   ./scripts/deployer.sh                                               # dernière image publiée : presir197/minibanque-web:latest
#   ./scripts/deployer.sh --docker-hub-user moncompte --version 2.0     # autre compte ou autre version
#   ./scripts/deployer.sh --local                                       # image construite sur place à partir du code (Minikube)
#
# Le Secret est créé une seule fois, avec des valeurs aléatoires (jamais écrites dans Git). Pour le refaire :
#   kubectl delete secret minibanque-secret -n minibanque
set -euo pipefail

USER_HUB="presir197"; VERSION="latest"; LOCAL=0
DEMO_COURRIEL="demo@minibanque.ca"; DEMO_MDP="Banque2026"

usage() { sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }
while [ $# -gt 0 ]; do
  case "$1" in
    -u|--docker-hub-user) USER_HUB="${2:?valeur manquante}"; shift 2 ;;
    -v|--version)         VERSION="${2:?valeur manquante}"; shift 2 ;;
    --local)              LOCAL=1; shift ;;
    --demo-courriel)      DEMO_COURRIEL="${2:?valeur manquante}"; shift 2 ;;
    --demo-mot-de-passe)  DEMO_MDP="${2:?valeur manquante}"; shift 2 ;;
    -h|--help)            usage 0 ;;
    *) echo "Option inconnue : $1" >&2; usage 1 ;;
  esac
done

RACINE="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE="$USER_HUB/minibanque-web:$VERSION"

command -v kubectl >/dev/null || { echo "kubectl est introuvable." >&2; exit 1; }

secret_aleatoire() {   # $1 = nombre d'octets (24 par défaut), rendu en hexadécimal
  local n="${1:-24}"
  if command -v openssl >/dev/null; then openssl rand -hex "$n"
  else head -c "$n" /dev/urandom | od -An -tx1 | tr -d ' \n'; fi
}

echo "Cluster : $(kubectl config current-context)"
if [ "$LOCAL" = 1 ]; then
  command -v minikube >/dev/null || { echo "minikube est introuvable (option --local)." >&2; exit 1; }
  echo "Construction de l'image $IMAGE dans Minikube..."
  minikube image build -t "$IMAGE" "$RACINE" || true
  # minikube renvoie parfois 0 malgré une erreur : on vérifie que l'image existe réellement.
  images="$(minikube image ls)"
  grep -qF "$IMAGE" <<<"$images" || { echo "La construction de l'image a échoué (voir les messages ci-dessus)." >&2; exit 1; }
fi

kubectl apply -f "$RACINE/k8s/00-namespace.yaml"

# Secret : créé seulement s'il n'existe pas (changer SECRET_KEY déconnecterait tout le monde).
if ! kubectl get secret minibanque-secret -n minibanque >/dev/null 2>&1; then
  echo "Création du Secret (valeurs aléatoires)..."
  kubectl create secret generic minibanque-secret -n minibanque \
    --from-literal=DB_PASSWORD="$(secret_aleatoire 24)" \
    --from-literal=MYSQL_ROOT_PASSWORD="$(secret_aleatoire 24)" \
    --from-literal=SECRET_KEY="$(secret_aleatoire 32)" \
    --from-literal=DEMO_COURRIEL="$DEMO_COURRIEL" --from-literal=DEMO_MOT_DE_PASSE="$DEMO_MDP"
else
  echo "Secret déjà présent : conservé."
fi

# Schéma initial (facultatif : l'application crée aussi ses tables).
kubectl create configmap mysql-init -n minibanque --from-file=init.sql="$RACINE/db/init.sql" --dry-run=client -o yaml | kubectl apply -f -

kubectl apply -f "$RACINE/k8s/01-configmap.yaml"
kubectl apply -f "$RACINE/k8s/10-mysql.yaml"
kubectl rollout status deployment/mysql -n minibanque --timeout=180s \
  || { echo "MySQL ne démarre pas (kubectl describe pod -n minibanque)." >&2; exit 1; }

# Les manifestes portent IMAGE_A_REMPLACER : on le remplace à la volée.
# Image téléchargée : "Always" va chercher la dernière version à chaque démarrage de copie. Image construite sur place : "IfNotPresent".
avant="$(kubectl get deploy minibanque-web -n minibanque -o jsonpath='{.spec.template.spec.containers[0].image}' 2>/dev/null || true)"
POLITIQUE="Always"
if [ "$LOCAL" = 1 ]; then POLITIQUE="IfNotPresent"; fi
for f in 20-web.yaml 40-cronjob.yaml; do
  sed -e "s#IMAGE_A_REMPLACER#$IMAGE#g" -e "s#imagePullPolicy: IfNotPresent#imagePullPolicy: $POLITIQUE#" "$RACINE/k8s/$f" | kubectl apply -f -
done
kubectl apply -f "$RACINE/k8s/30-hpa.yaml"
# Même nom d'image qu'avant (latest, ou image reconstruite) : sans cela, Kubernetes ne relancerait pas les copies.
if [ -n "$avant" ] && [ "$avant" = "$IMAGE" ] && { [ "$LOCAL" = 1 ] || [ "$VERSION" = latest ]; }; then
  echo "Image déjà en service sous le même nom : redémarrage progressif pour prendre la dernière version..."
  kubectl rollout restart deployment/minibanque-web -n minibanque
fi
kubectl rollout status deployment/minibanque-web -n minibanque --timeout=180s \
  || { echo "Le frontend ne démarre pas (kubectl describe pod -n minibanque)." >&2; exit 1; }

echo
kubectl get pods,svc,hpa -n minibanque
echo
echo "Accès : ./scripts/acces.sh   (Face ID exige localhost ; sinon minikube service minibanque-web -n minibanque --url)"
echo "Client de démonstration : $DEMO_COURRIEL / $DEMO_MDP"
