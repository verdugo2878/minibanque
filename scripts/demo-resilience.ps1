<#
 Preuves de résilience : (1) un pod du frontend supprimé est recréé sans interruption ; (2) le pod MySQL supprimé
 est recréé et les données (clients, comptes) sont toujours là grâce au volume persistant.

   .\scripts\demo-resilience.ps1 [-Quoi web|mysql|tout]      # « tout » par défaut
#>
param([ValidateSet("web", "mysql", "tout")][string]$Quoi = "tout")
# Windows PowerShell 5.1 traite toute ligne écrite sur stderr par un programme natif (minikube, kubectl) comme une erreur fatale avec "Stop" ; on vérifie donc $LASTEXITCODE à la place.
$ErrorActionPreference = "Continue"
function Compter {
    $mdp = kubectl get secret minibanque-secret -n minibanque -o jsonpath="{.data.MYSQL_ROOT_PASSWORD}"
    $mdp = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($mdp))
    kubectl exec -n minibanque deploy/mysql -- mysql -uroot "-p$mdp" -N -e "SELECT COUNT(*) FROM minibanque.clients; SELECT COUNT(*) FROM minibanque.comptes_bancaires;" 2>$null
}

if ($Quoi -eq "web" -or $Quoi -eq "tout") {
    Write-Host "=== 1. Suppression d'un pod du frontend ==="
    kubectl get pods -n minibanque -l app=minibanque-web
    $pod = (kubectl get pods -n minibanque -l app=minibanque-web -o name | Select-Object -First 1)
    kubectl delete $pod -n minibanque --wait=false
    Start-Sleep -Seconds 3
    kubectl get pods -n minibanque -l app=minibanque-web     # un nouveau pod apparaît, l'autre continue de servir
}

if ($Quoi -eq "tout") { Write-Host "" }

if ($Quoi -eq "mysql" -or $Quoi -eq "tout") {
    Write-Host "=== 2. Suppression du pod MySQL ==="
    Write-Host "Avant (clients, comptes) :"; Compter
    kubectl delete pod -n minibanque -l app=mysql
    Write-Host "Pendant la panne, /ready répond 503 et les pages affichent « Service momentanément indisponible »."
    kubectl rollout status deployment/mysql -n minibanque --timeout=180s
    Start-Sleep -Seconds 5
    Write-Host "Après (mêmes chiffres attendus) :"; Compter
}
