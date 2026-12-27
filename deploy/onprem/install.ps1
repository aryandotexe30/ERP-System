param([string]$InstallDir = ".\msme-erp-data")
Write-Host "=== MSME ERP On-Premise Installer (Windows) ==="
New-Item -ItemType Directory -Force -Path "$InstallDir\storage", "$InstallDir\backups" | Out-Null

if (Get-Command docker -ErrorAction SilentlyContinue) {
    docker compose -f deploy\docker-compose.onprem.yml up -d --build
    Write-Host "MSME ERP is live at http://localhost:8080"
} else {
    python erp_cli.py seed-demo --db "$InstallDir\erp.db"
    python erp_cli.py serve --db "$InstallDir\erp.db" --host 0.0.0.0 --port 8080 --mode onprem
}
