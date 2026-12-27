from __future__ import annotations

import argparse
import json
import sys

from apps.api.app import ERPApplication
from apps.api.server import create_server
from packages.core.config import AppConfig


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="MSME ERP System CLI (Dual-Deployment SaaS & On-Premise)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_serve = sub.add_parser("serve", help="Start ERP HTTP API + Web SPA server")
    p_serve.add_argument("--db", default=None)
    p_serve.add_argument("--host", default=None)
    p_serve.add_argument("--port", type=int, default=None)
    p_serve.add_argument("--mode", choices=["onprem", "saas"], default=None)
    p_serve.add_argument("--seed", action="store_true", help="Seed demo data if empty")

    p_seed = sub.add_parser("seed-demo", help="Initialize schema and seed demo MSME dataset")
    p_seed.add_argument("--db", default="./data/erp.db")

    p_mig = sub.add_parser("migrate", help="Run core and all discovered module migrations")
    p_mig.add_argument("--db", default="./data/erp.db")

    p_lic = sub.add_parser("license-issue", help="Generate a signed offline/online license token")
    p_lic.add_argument("--db", default="./data/erp.db")
    p_lic.add_argument("--tenant", default="default")
    p_lic.add_argument("--modules", default="*")
    p_lic.add_argument("--users", type=int, default=100)
    p_lic.add_argument("--days", type=int, default=365)
    p_lic.add_argument("--mode", choices=["onprem", "saas"], default="onprem")

    p_ver = sub.add_parser("license-verify", help="Verify an offline license token")
    p_ver.add_argument("token")

    p_exp = sub.add_parser("export-tenant", help="Export portable tenant ZIP bundle (Cloud <-> On-Prem)")
    p_exp.add_argument("--db", default="./data/erp.db")
    p_exp.add_argument("--tenant", default="default")
    p_exp.add_argument("--out", default="./backups")

    p_imp = sub.add_parser("import-tenant", help="Import portable tenant ZIP bundle")
    p_imp.add_argument("--db", default="./data/erp.db")
    p_imp.add_argument("--bundle", required=True)
    p_imp.add_argument("--target-tenant", default="")

    p_bak = sub.add_parser("backup", help="Create database backup")
    p_bak.add_argument("--db", default="./data/erp.db")
    p_bak.add_argument("--out", default="./backups")

    args = parser.parse_args(argv)

    if args.command == "serve":
        cfg = AppConfig.from_env(db_path=args.db, host=args.host, port=args.port, deployment_mode=args.mode)
        app = ERPApplication(cfg)
        if args.seed:
            app.seed_demo_data()
        srv = create_server(app)
        print(f"MSME ERP running at http://{cfg.host}:{cfg.port} [mode={cfg.deployment_mode}, db={cfg.db_backend}]")
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            print("\nShutting down...")
        finally:
            srv.server_close()
            app.db.close()
        return 0

    if args.command == "seed-demo":
        app = ERPApplication(AppConfig.from_env(db_path=args.db))
        res = app.seed_demo_data()
        diag = app.control_plane.diagnostics()
        print(json.dumps({"seed": res, "diagnostics": diag}, indent=2))
        app.db.close()
        return 0

    if args.command == "migrate":
        app = ERPApplication(AppConfig.from_env(db_path=args.db))
        print(json.dumps({"status": "migrated", "modules": app.registry.load_order, "tables": len(app.db.list_tables())}, indent=2))
        app.db.close()
        return 0

    if args.command == "license-issue":
        app = ERPApplication(AppConfig.from_env(db_path=args.db))
        mods = [m.strip() for m in args.modules.split(",") if m.strip()]
        res = app.licensing.issue_license(args.tenant, mods, max_users=args.users, days_valid=args.days, deployment_mode=args.mode)
        print(json.dumps(res, indent=2))
        app.db.close()
        return 0

    if args.command == "license-verify":
        app = ERPApplication(AppConfig.from_env(db_path=":memory:"))
        print(json.dumps(app.licensing.verify_license(args.token), indent=2))
        app.db.close()
        return 0

    if args.command == "export-tenant":
        app = ERPApplication(AppConfig.from_env(db_path=args.db))
        print(json.dumps(app.control_plane.export_tenant(args.tenant, args.out), indent=2))
        app.db.close()
        return 0

    if args.command == "import-tenant":
        app = ERPApplication(AppConfig.from_env(db_path=args.db))
        print(json.dumps(app.control_plane.import_tenant(args.bundle, args.target_tenant), indent=2))
        app.db.close()
        return 0

    if args.command == "backup":
        app = ERPApplication(AppConfig.from_env(db_path=args.db))
        print(json.dumps(app.control_plane.backup_database(args.out), indent=2))
        app.db.close()
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
