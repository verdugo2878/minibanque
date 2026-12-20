<#
 Déploie MiniBanque sur le cluster Kubernetes courant (Minikube par défaut) : namespace, Secret, MySQL, frontend, HPA, CronJob.

 Exemples :
   .\scripts\deployer.ps1                                              # dernière image publiée : presir197/minibanque-web:latest
   .\scripts\deployer.ps1 -DockerHubUser moncompte -Version 2.0        # autre compte ou autre version
   .\scripts\deployer.ps1 -Local                                        # image construite sur place à partir du code (Minikube)

 Le Secret est créé une seule fois, avec des valeurs aléatoires (jamais écrites dans Git). Pour le refaire :
   kubectl delete secret minibanque-secret -n minibanque
#>
param(
    [string]$DockerHubUser = "presir197",
    [string]$Version = "latest",
    [switch]$Local,                 # construit l'image dans le Docker de Minikube au lieu de la télécharger
    [string]$DemoCourriel = "demo@minibanque.ca",
    [string]$DemoMotDePasse = "Banque2026"
)
# Windows PowerShell 5.1 traite toute ligne écrite sur stderr par un programme natif (minikube, kubectl) comme une erreur fatale avec "Stop" ; on vérifie donc $LASTEXITCODE à la place.
$ErrorActionPreference = "Continue"
$racine = Split-Path -Parent $PSScriptRoot
$image = "$DockerHubUser/minibanque-web:$Version"

function Nouveau-Secret([int]$octets = 24) {
    $b = New-Object byte[] $octets
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
    return ([BitConverter]::ToString($b) -replace "-", "").ToLower()
}

Write-Host "Cluster : $(kubectl config current-context)"
if ($Local) {
    Write-Host "Construction de l'image $image dans Minikube..."
    & minikube image build -t $image $racine
    # minikube renvoie parfois 0 malgré une erreur : on vérifie que l'image existe réellement.
    if (-not (minikube image ls | Select-String -SimpleMatch $image)) { throw "La construction de l'image a échoué (voir les messages ci-dessus)." }
}

kubectl apply -f "$racine\k8s\00-namespace.yaml"

# Secret : créé seulement s'il n'existe pas (changer SECRET_KEY déconnecterait tout le monde).
kubectl get secret minibanque-secret -n minibanque 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Création du Secret (valeurs aléatoires)..."
    kubectl create secret generic minibanque-secret -n minibanque `
        --from-literal=DB_PASSWORD=$(Nouveau-Secret) --from-literal=MYSQL_ROOT_PASSWORD=$(Nouveau-Secret) `
        --from-literal=SECRET_KEY=$(Nouveau-Secret 32) `
        --from-literal=DEMO_COURRIEL=$DemoCourriel --from-literal=DEMO_MOT_DE_PASSE=$DemoMotDePasse
} else { Write-Host "Secret déjà présent : conservé." }

# Schéma initial (facultatif : l'application crée aussi ses tables).
kubectl create configmap mysql-init -n minibanque --from-file=init.sql="$racine\db\init.sql" --dry-run=client -o yaml | kubectl apply -f -

kubectl apply -f "$racine\k8s\01-configmap.yaml"
kubectl apply -f "$racine\k8s\10-mysql.yaml"
kubectl rollout status deployment/mysql -n minibanque --timeout=180s
if ($LASTEXITCODE -ne 0) { throw "MySQL ne démarre pas (kubectl describe pod -n minibanque)." }

# Les manifestes portent IMAGE_A_REMPLACER : on le remplace à la volée.
# Image téléchargée : "Always" va chercher la dernière version à chaque démarrage de copie. Image construite sur place : "IfNotPresent".
$avant = kubectl get deploy minibanque-web -n minibanque -o "jsonpath={.spec.template.spec.containers[0].image}" 2>$null
$politique = if ($Local) { "IfNotPresent" } else { "Always" }
foreach ($f in "20-web.yaml", "40-cronjob.yaml") {
    (Get-Content "$racine\k8s\$f" -Raw -Encoding UTF8) -replace "IMAGE_A_REMPLACER", $image -replace "imagePullPolicy: IfNotPresent", "imagePullPolicy: $politique" | kubectl apply -f -
}
kubectl apply -f "$racine\k8s\30-hpa.yaml"
# Même nom d'image qu'avant (latest, ou image reconstruite) : sans cela, Kubernetes ne relancerait pas les copies.
if ($avant -and ($avant -eq $image) -and ($Local -or $Version -eq "latest")) {
    Write-Host "Image déjà en service sous le même nom : redémarrage progressif pour prendre la dernière version..."
    kubectl rollout restart deployment/minibanque-web -n minibanque
}
kubectl rollout status deployment/minibanque-web -n minibanque --timeout=180s
if ($LASTEXITCODE -ne 0) { throw "Le frontend ne démarre pas (kubectl describe pod -n minibanque)." }

Write-Host ""
kubectl get pods,svc,hpa -n minibanque
Write-Host ""
Write-Host "Accès : .\scripts\acces.ps1   (Face ID exige localhost ; sinon minikube service minibanque-web -n minibanque --url)"
Write-Host "Client de démonstration : $DemoCourriel / $DemoMotDePasse"
