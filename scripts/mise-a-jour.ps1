<#
 Mise à jour progressive du frontend vers une nouvelle version de l'image, avec preuve d'absence d'interruption :
 un pod « sonde » interroge /ready chaque seconde, depuis le cluster, pendant toute la mise à jour.

   .\scripts\mise-a-jour.ps1 -Version 2.1 -Local                    # construit l'image 2.1 dans Minikube puis met à jour
   .\scripts\mise-a-jour.ps1 -Version 2.1 -DockerHubUser moncompte  # image déjà publiée sur Docker Hub
 Retour arrière : kubectl rollout undo deployment/minibanque-web -n minibanque
#>
param(
    [Parameter(Mandatory = $true)][string]$Version,
    [string]$DockerHubUser = "presir197",
    [switch]$Local
)
# Windows PowerShell 5.1 traite toute ligne écrite sur stderr par un programme natif (minikube, kubectl) comme une erreur fatale avec "Stop" ; on vérifie donc les résultats à la place.
$ErrorActionPreference = "Continue"
$racine = Split-Path -Parent $PSScriptRoot
$image = "$DockerHubUser/minibanque-web:$Version"
$ns = "minibanque"

if ($Local) {
    Write-Host "Construction de l'image $image dans Minikube..."
    minikube image build -t $image $racine 2>&1 | Out-Null
    if (-not (minikube image ls | Select-String -SimpleMatch $image)) { throw "La construction de l'image a échoué." }
}

$actuelle = kubectl get deploy minibanque-web -n $ns -o "jsonpath={.spec.template.spec.containers[0].image}"
Write-Host "Version actuelle : $actuelle"
kubectl delete pod sonde -n $ns --ignore-not-found 2>&1 | Out-Null
$sonde = @'
apiVersion: v1
kind: Pod
metadata:
  name: sonde
  namespace: minibanque
spec:
  restartPolicy: Never
  containers:
    - name: sonde
      image: busybox:1.36
      command: ["sh", "-c", "ok=0; ko=0; while true; do if wget -q -T 2 -O /dev/null http://minibanque-web:8000/ready; then ok=$((ok+1)); else ko=$((ko+1)); fi; echo \"ok=$ok ko=$ko\"; sleep 1; done"]
'@
$sonde | kubectl apply -f - | Out-Null
kubectl wait --for=condition=Ready pod/sonde -n $ns --timeout=60s 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) { throw "La sonde ne démarre pas." }
Start-Sleep -Seconds 3

Write-Host "Mise à jour vers $image (maxUnavailable: 0, maxSurge: 1)..."
if ($Local) {
    # Image construite dans Minikube, absente de Docker Hub : elle ne doit pas être téléchargée (IfNotPresent), en une seule mise à jour.
    $patch = '{"spec":{"template":{"spec":{"containers":[{"name":"web","image":"' + $image + '","imagePullPolicy":"IfNotPresent"}]}}}}'
    $patch | Out-File -Encoding ascii "$env:TEMP\minibanque-patch.json"
    kubectl patch deployment minibanque-web -n $ns --patch-file "$env:TEMP\minibanque-patch.json"
    Remove-Item "$env:TEMP\minibanque-patch.json" -ErrorAction SilentlyContinue
} else {
    kubectl set image deployment/minibanque-web web=$image -n $ns
}
kubectl rollout status deployment/minibanque-web -n $ns --timeout=300s
$statut = $LASTEXITCODE
Start-Sleep -Seconds 3
$resultat = (kubectl logs sonde -n $ns --tail=1) | Select-Object -First 1
kubectl delete pod sonde -n $ns --ignore-not-found 2>&1 | Out-Null

Write-Host ""
kubectl get pods -n $ns -l app=minibanque-web
$enService = kubectl get deploy minibanque-web -n $ns -o "jsonpath={.spec.template.spec.containers[0].image}"
Write-Host "Image en service : $enService"
Write-Host "Sonde pendant la mise à jour : $resultat   (ko=0 : aucune requête perdue)"
if ($statut -ne 0) { Write-Host "La mise à jour a échoué : kubectl rollout undo deployment/minibanque-web -n $ns"; exit 1 }
if ($resultat -notmatch "ko=0$") { Write-Host "Des requêtes ont échoué pendant la mise à jour."; exit 1 }
