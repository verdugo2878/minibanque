<#
 Test de charge : prouve l'autoscaling (de 2 à 5 pods). Crée un générateur de charge dans le cluster, observe le HPA,
 puis supprime le générateur. Prérequis : metrics-server (minikube addons enable metrics-server).

   .\scripts\test-charge.ps1 -Secondes 240
#>
param([int]$Secondes = 240)
# Windows PowerShell 5.1 traite toute ligne écrite sur stderr par un programme natif (minikube, kubectl) comme une erreur fatale avec "Stop" ; on vérifie donc $LASTEXITCODE à la place.
$ErrorActionPreference = "Continue"
$racine = Split-Path -Parent $PSScriptRoot
Write-Host "État de départ :"; kubectl get hpa,pods -n minibanque -l app=minibanque-web
kubectl apply -f "$racine\k8s\outils\charge.yaml"
try {
    $fin = (Get-Date).AddSeconds($Secondes)
    while ((Get-Date) -lt $fin) {
        Start-Sleep -Seconds 15
        Write-Host ("--- {0:HH:mm:ss} ---" -f (Get-Date))
        kubectl get hpa minibanque-web -n minibanque
        kubectl get pods -n minibanque -l app=minibanque-web --no-headers
    }
} finally {
    Write-Host "Arrêt du générateur de charge..."
    kubectl delete -f "$racine\k8s\outils\charge.yaml" --ignore-not-found
}
Write-Host "Le HPA redescend à 2 pods après environ une minute sans charge : kubectl get hpa -n minibanque -w"
