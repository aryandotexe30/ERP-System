#!/usr/bin/env bash
set -euo pipefail

echo "=== MSME ERP On-Premise Installer (macOS / Linux) ==="
INSTALL_DIR="${1:-./msme-erp-data}"
mkdir -p "$INSTALL_DIR/storage" "$INSTALL_DIR/backups"

if command -v docker >/dev/null 2>&1; then
  echo "Docker detected. Starting On-Premise container..."
  docker compose -f deploy/docker-compose.onprem.yml up -d --build
  echo "MSME ERP is live at http://localhost:8080"
else
  echo "Starting standalone Python On-Premise instance..."
  python3 erp_cli.py seed-demo --db "$INSTALL_DIR/erp.db"
  exec python3 erp_cli.py serve --db "$INSTALL_DIR/erp.db" --port 8080 --https-port 8443 --mode onprem
fi
