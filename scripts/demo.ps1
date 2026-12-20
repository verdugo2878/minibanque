<#
 Scénario de démonstration finale (section 6 du cahier des charges), pas à pas : une pause entre chaque étape.

   .\scripts\demo.ps1                                  # déploie la dernière image publiée (presir197/minibanque-web:latest)
   .\scripts\demo.ps1 -Local                           # construit aussi l'image de départ à partir du code (Minikube)
   .\scripts\demo.ps1 -DockerHubUser moncompte         # image d'un autre compte Docker Hub
   .\scripts\demo.ps1 -Etape 3                         # une seule étape
 Options : -VersionMaj 2.1 (version de l'étape 6), -Charge 180 (secondes de l'étape 5), -Auto (sans pauses).
 L'étape 6 construit toujours la nouvelle version dans Minikube : aucune publication préalable n'est nécessaire.
#>
param(
    [string]$DockerHubUser = "presir197",
    [string]$VersionMaj = "2.1",
    [int]$Charge = 180,
    [int]$Etape = 0,
    [switch]$Local,
    [switch]$Auto
)
$ErrorActionPreference = "Continue"
$s = $PSScriptRoot

function Attendre { if (-not $Auto) { Read-Host "  -> Entrée pour continuer" | Out-Null } }
function Titre($n, $texte, $preuve) { Write-Host ""; Write-Host "================ ÉTAPE $n : $texte ================"; Write-Host "Preuve : $preuve" }
function Jouer($n) { return ($Etape -eq 0 -or $Etape -eq $n) }

if (Jouer 1) {
    Titre 1 "Portabilité : l'image publiée tourne sur n'importe quel poste" "Plus flexible (portabilité)"
    Write-Host "Sur un autre poste, avec le dépôt cloné et un .env (copie de .env.example) :"
    Write-Host "    docker pull $DockerHubUser/minibanque-web:latest"
    Write-Host "    docker compose up"
    Write-Host "puis ouvrir http://localhost:8000 (le dépôt Docker Hub est public)."
    Attendre
}
if (Jouer 2) {
    Titre 2 "Déploiement sur Kubernetes et fonctionnalités F1 à F7" "Fonctionnalités F1–F7"
    if ($Local) { & "$s\deployer.ps1" -DockerHubUser $DockerHubUser -Local } else { & "$s\deployer.ps1" -DockerHubUser $DockerHubUser }
    Write-Host ""
    Write-Host "Ouvrez http://localhost:8000 dans un second terminal : .\scripts\acces.ps1"
    Write-Host "Créez un compte, déposez, retirez, faites un virement (client démo : voir le README)."
    Attendre
}
if (Jouer 3) {
    Titre 3 "Suppression du pod MySQL : les comptes sont toujours là" "Plus résiliente (données)"
    & "$s\demo-resilience.ps1" -Quoi mysql
    Attendre
}
if (Jouer 4) {
    Titre 4 "Suppression d'un pod frontend : le service reste accessible" "Plus résiliente (service)"
    & "$s\demo-resilience.ps1" -Quoi web
    Attendre
}
if (Jouer 5) {
    Titre 5 "Test de charge : le HPA passe de 2 à 5 pods" "Plus flexible (charge)"
    Write-Host "Dans un autre terminal, pour suivre en direct : kubectl get hpa -n minibanque -w"
    Write-Host "Si le HPA est encore à plus de 2 pods, attendre son retour à 2 (environ 5 minutes) avant de commencer."
    Attendre
    & "$s\test-charge.ps1" -Secondes $Charge
    Attendre
}
if (Jouer 6) {
    Titre 6 "Mise à jour progressive vers $VersionMaj, puis retour arrière" "Plus maintenable"
    & "$s\mise-a-jour.ps1" -Version $VersionMaj -DockerHubUser $DockerHubUser -Local
    Write-Host ""
    Write-Host "Retour arrière (kubectl rollout undo) :"
    kubectl rollout undo deployment/minibanque-web -n minibanque
    kubectl rollout status deployment/minibanque-web -n minibanque --timeout=180s
    $img = kubectl get deploy minibanque-web -n minibanque -o "jsonpath={.spec.template.spec.containers[0].image}"
    Write-Host "Image en service : $img"
}
Write-Host ""; Write-Host "Scénario terminé."
