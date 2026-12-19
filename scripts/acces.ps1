<# Ouvre l'application sur http://localhost:8000 (port-forward). Face ID / empreinte ne marchent que sur localhost ou en HTTPS. #>
Write-Host "MiniBanque sur http://localhost:8000  (Ctrl+C pour arrêter)"
kubectl port-forward -n minibanque svc/minibanque-web 8000:8000
