# MSME ERP System

Enterprise-grade, dual-deployment (**Cloud SaaS** + **On-Premise / Self-Hosted**) modular monolith ERP built for MSMEs.

## Branch Strategy
- **`main`**: Intentionally empty per repository policy.
- **`erp-core`**: Platform foundation (Parts 1, 2, 3, 4, 5, 6, and 14 — Dual-Deployment Platform, Core Engine, Contracts, Finance, Inventory/WMS, Procurement/SCM, Sales/CRM/Offline-POS, BI/Analytics/AI, Control Plane, Web SPA, and Deployment Kit).
- **`erp-modules`**: Extended operational modules (Parts 7–13 — Manufacturing/MRP, QMS, HRMS/Payroll, Projects/PSA, Support/CMMS, Fleet, DMS/Portals). See [`MODULE_GUIDE.md`](./MODULE_GUIDE.md).

## Zero-Dependency Quick Start (On-Premise Mode)
Requires only Python 3.9+ (no Node, Docker, or external DB needed for local evaluation):

```bash
# Seed demo company, chart of accounts, items, vendors, customers, invoices & orders
python3 erp_cli.py seed-demo --db ./data/erp.db

# Start API + Web SPA server
python3 erp_cli.py serve --db ./data/erp.db --port 8080 --mode onprem
```

Open `http://localhost:8080` in your browser.
- Default admin credentials (demo): `admin@msme-erp.local` / `Admin@1234`

### Opening it from phones and other computers
Other devices get in over HTTPS only. Add `--https-port 8443` and the program prints the addresses to open. It makes its own
certificate, next to the database, which each device must trust once. With a certificate for your own domain, add `--cert` and `--key`.
Behind a proxy that handles HTTPS, let the proxy send `X-Forwarded-Proto: https`.

### Signing in with Google
Settings > Sign-in shows the steps. Google lets in people you have already added, by their verified email. It works on `localhost` and on
your own domain. Google doesn't accept network addresses such as `192.168.1.5`.

## Cloud SaaS Mode
```bash
DEPLOYMENT_MODE=saas DB_BACKEND=postgres DATABASE_URL=postgresql://... STORAGE_BACKEND=s3 \
  python3 erp_cli.py serve --host 0.0.0.0 --port 8080
```
Or use `deploy/docker-compose.saas.yml`, `deploy/docker-compose.onprem.yml`, or `deploy/helm/erp-system/`.

## On Vercel
`vercel.json` and `api/index.py` run the whole app there. Pages come from `apps/web`, with the modules' own scripts copied
in by `deploy/vercel_build.sh`, and everything under `/api` runs in Python.
Files go in the database, because Vercel has no disk that lasts. The only setting it needs is `DATABASE_URL` (or `TARASAI_DATABASE_URL`), a
PostgreSQL database, best in Singapore next to the app (`regions` in `vercel.json`). Another app may use the same database: TarasAI stays in
a schema of its own, `tarasai`, and previews use `tarasai_preview`. It makes its own secrets at the first start and keeps them in that schema.

It also makes a first company, "My company" in Maharashtra, and its owner `admin@tarasai.in`. The first password is random. Open the site, then
look for "TarasAI first sign-in" on Vercel's Logs page; it is shown until the owner has signed in. Change the company's details under Settings.

Differences from a normal installation: one upload can be about 3 MB, backups are made on the database provider's page, and waiting messages
and new mail are handled while somebody uses the app, and once a day otherwise.

## Running Tests
```bash
python3 -m pytest tests  # set TEST_POSTGRES_URL to include the ones that need a PostgreSQL server
```
