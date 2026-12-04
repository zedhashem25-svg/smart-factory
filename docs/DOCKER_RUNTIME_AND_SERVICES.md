# Smart Factory – Docker Runtime & Services Documentation

**Repository:** `https://github.com/zedhashem25-svg/smart-factory`  
**Branch:** `main`  
**Described Code / Runtime Baseline Commit:** `f7e33fd525869e4b0808e6a808bfd5d1deacce02` (Phase 3C.1.2.1 — deployed & verified on `smart-factor-lab-01`)  
**Initial Documentation Commit:** `cae084b79810be18ba74eec4eceb568cd4fb775f` *(updated by this corrective documentation review)*  
**Verified Host:** Live Ubuntu VM `smart-factor-lab-01` (`/opt/smart-factor`, running on **VirtualBox NAT** with **no physical OT/plant network attached**)

> This document strictly separates **Docker Compose configuration** (`docker-compose.yml`) from **verified operational runtime state** observed via `docker ps`, `docker network ls`, and `docker volume ls` on `smart-factor-lab-01`.

---

## 1. Containers, Images, Ports, Healthchecks & Verified Status

| Service (`docker-compose.yml`) | Container Name | Image / Build | Host Port Mapping | Restart Policy | Healthcheck Command | Startup Dependencies (`depends_on`) | Verified Live State (`smart-factor-lab-01`) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `mosquitto` | `sf-mosquitto` | `eclipse-mosquitto:2` | `0.0.0.0:8883->8883/tcp` *(note: image exposes `1883/tcp` internally, NOT mapped and NOT configured in `mosquitto.conf`)* | `unless-stopped` | `pidof mosquitto >/dev/null && nc -z 127.0.0.1 8883` (15s/5s/5r) | None | **Running (`healthy`)** |
| `postgres` | `sf-postgres` | `postgres:16` | Internal only (`5432/tcp` on `sf-internal`) | `unless-stopped` | `pg_isready -U $POSTGRES_USER -d $POSTGRES_DB` (10s/5s/6r) | None | **Running (`healthy`)** |
| `victoriametrics` | `sf-victoriametrics` | `victoriametrics/victoria-metrics:latest` (`-retentionPeriod=30d`) | Internal only (`8428/tcp` on `sf-internal`) | `unless-stopped` | `wget -qO- http://127.0.0.1:8428/health` (15s/5s/5r) | None | **Running (`healthy`)** |
| `nodered` | `sf-nodered` | `nodered/node-red:latest` | `127.0.0.1:1880->1880/tcp` *(loopback-only!)* | `unless-stopped` | Node HTTP GET `http://127.0.0.1:1880/auth/login` (`200` or `401`) (15s/5s/5r, 20s start) | `mosquitto` (`service_healthy`) | **Running (`healthy`)** |
| `backend` | `sf-backend` | Built from `./backend/Dockerfile` (`python:3.12-slim`) | `0.0.0.0:8000->8000/tcp` | `unless-stopped` | Python GET `http://127.0.0.1:8000/ready` (`200`) (15s/5s/5r, 15s start) | `postgres`, `mosquitto`, `victoriametrics` (`service_healthy`) | **Running (`healthy`)** |
| `frontend` | `sf-frontend` | Built from `./frontend/Dockerfile` (`node:22-alpine` → `nginx:1.27-alpine`) | `0.0.0.0:3000->80/tcp`, `0.0.0.0:3443->443/tcp` | `unless-stopped` | `wget -qO- http://127.0.0.1:80/` (15s/5s/5r, 10s start) | `backend` (`service_healthy`) | **Running (`healthy`)** |
| `grafana` *(optional)* | `sf-grafana` | `grafana/grafana-oss:latest` | `0.0.0.0:3001->3000/tcp` | `unless-stopped` | None configured in Compose | `victoriametrics`, `postgres` (`service_healthy`) | **NOT Running** (`profiles: ["engineering"]` — opt-in only) |

### Startup Order & Boot Behavior

```mermaid
flowchart TD
    PG["sf-postgres\n(healthy)"] --> BE["sf-backend\n1. alembic upgrade head\n2. uvicorn app.main:app\n(/ready healthy)"]
    MQ["sf-mosquitto\n(healthy)"] --> BE
    MQ --> NR["sf-nodered\n(healthy)"]
    VM["sf-victoriametrics\n(healthy)"] --> BE
    BE --> FE["sf-frontend\nNginx :80/:443\n(healthy)"]
    VM -. "profile: engineering" .-> GR["sf-grafana\n(Optional)"]
    PG -. "profile: engineering" .-> GR
```

*Note: `backend/Dockerfile` executes `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000` on every container start, ensuring schema migrations are applied before serving traffic.*

---

## 2. Networks & Persistent Volumes

### Docker Networks
- **`sf-internal` (`driver: bridge`, realized on VM as `smart-factor_sf-internal`):** Private internal bridge network connecting all 6 active containers (and optional `grafana`). Internal DNS resolves `postgres`, `mosquitto`, `victoriametrics`, `nodered`, and `backend` by service name.

### Named Volumes & Bind Mounts

| Volume / Bind Mount | Container Target | Mode | Purpose | Verified on VM |
| --- | --- | --- | --- | --- |
| `postgres-data` (`smart-factor_postgres-data`) | `sf-postgres:/var/lib/postgresql/data` | `rw` | PostgreSQL 16 database files | Present |
| `vm-data` (`smart-factor_vm-data`) | `sf-victoriametrics:/victoria-metrics-data` | `rw` | VictoriaMetrics 30-day TSDB data | Present |
| `mosquitto-data` (`smart-factor_mosquitto-data`) | `sf-mosquitto:/mosquitto/data` | `rw` | Mosquitto QoS 1 persistent sessions & queued messages | Present |
| `mosquitto-log` (`smart-factor_mosquitto-log`) | `sf-mosquitto:/mosquitto/log` | `rw` | Mosquitto logs | Present |
| `backend-spool` (`smart-factor_backend-spool`) | `sf-backend:/var/lib/smartfactor` | `rw` | SQLite WAL Store-and-Forward spool (`spool.db`) | Present |
| `grafana-data` (`grafana-data`) | `sf-grafana:/var/lib/grafana` | `rw` | Grafana dashboards (only when engineering profile enabled) | Not created unless profile started |
| `./deploy/mosquitto.conf` | `sf-mosquitto:/mosquitto/config/mosquitto.conf` | `ro` | Broker listener/TLS/persistence config | Present |
| `./deploy/mosquitto/{passwd,acl,certs}` | `sf-mosquitto:/mosquitto/config/{passwd,acl,certs}` | `ro` | Local credentials, branch ACL, TLS cert/key/CA (gitignored) | Present |
| `./deploy/mosquitto/certs/ca.crt` | `sf-backend:/run/mqtt-certs/ca.crt` & `sf-nodered:/data/certs/ca.crt` | `ro` | Local CA certificate for TLS verification | Present |
| `./deploy/nodered` | `sf-nodered:/data` | `rw` | `settings.js`, `flows.json`, `flows_cred.json`, `package.json`, `node_modules` | Present |
| `./deploy/nginx.conf` | `sf-frontend:/etc/nginx/conf.d/default.conf` | `ro` | Reverse proxy + SPA routing + TLS config | Present |

---

## 3. Environment Variables Reference

All secrets live exclusively in the local `.env` file on the branch server (never committed to Git). See `.env.example` for the template.

| Variable | Required? | Default | Used By | Purpose |
| --- | --- | --- | --- | --- |
| `POSTGRES_PASSWORD` | **Required** | — | `postgres`, `backend`, `grafana` | PostgreSQL password (`:?` fails compose if unset) |
| `MQTT_BACKEND_PASSWORD` | **Required** | — | `backend` | Password for read-only MQTT user `sf-backend` |
| `POSTGRES_DB` | Optional | `smartfactor` | `postgres`, `backend` | Database name |
| `POSTGRES_USER` | Optional | `smartfactor` | `postgres`, `backend`, `grafana` | Database user |
| `LOCAL_BRANCH_ID` | Optional | `f1` | `backend` | Autonomous branch identifier enforced across DB, API, MQTT |
| `TELEMETRY_INGEST_KEY` | Recommended | `""` | `backend` | Optional `X-API-Key` for HTTP `POST /api/v1/telemetry` gateways |
| `COOKIE_SECURE` | Optional | `false` | `backend` | Set `true` in production HTTPS deployments (`:3443`) |
| `CORS_ORIGINS` | Optional | `http://localhost:3000,...` | `backend` | Allowed browser origins |
| `DB_POOL_MIN_SIZE` / `MAX_SIZE` / `TIMEOUT_SEC` | Optional | `2` / `16` / `5.0` | `backend` | `psycopg_pool` sizing |
| `SPOOL_MAX_ROWS` | Optional | `50000` | `backend` | Max rows in SQLite WAL spool before `PRESERVE_UNSENT_REJECT_NEW` backpressure |
| `NODERED_ADMIN_USER` | Optional | `sf-edge-admin` | `nodered` | Node-RED Editor / Admin API username |
| `NODERED_ADMIN_PASS_HASH` | **Required for Admin Login** | *(locked fail-closed hash)* | `nodered` | Bcrypt hash for Node-RED `adminAuth` (escape `$` as `$$` in `.env` to avoid Compose interpolation warnings) |
| `NODERED_CREDENTIAL_SECRET` | **Required for Flow Creds** | `false` | `nodered` | Secret key encrypting `flows_cred.json` |
| `NODERED_LOG_LEVEL` | Optional | `info` | `nodered` | Node-RED console log verbosity |
| `GRAFANA_ADMIN_USER` / `GRAFANA_ADMIN_PASSWORD` | Profile-only | `admin` / — | `grafana` | Required only when starting `--profile engineering` |

---

## 4. Node-RED Placement & OT / PLC Network Connectivity

1. **Co-located on the Same VM:** `sf-nodered` runs on the **same Linux VM (`smart-factor-lab-01`)** as `sf-backend`, `sf-mosquitto`, `sf-postgres`, `sf-victoriametrics`, and `sf-frontend`.
2. **How Node-RED Connects to Mosquitto & Backend:**
   - Connects directly to `mosquitto:8883` over the internal Docker bridge (`sf-internal`) using **TLS** (verifying `/data/certs/ca.crt`), `clientid: "node-red-lab"`, `cleansession: false`, QoS 1, and `sf-nodered` credentials stored encrypted in `/data/flows_cred.json`.
   - Node-RED does **not** call the Backend HTTP API directly; all telemetry flows through Mosquitto MQTTS (`8883`).
   - Backend polls Node-RED's `/auth/login` endpoint internally (`http://nodered:1880/auth/login`) for runtime health visibility (`GET /api/v1/system/runtime`), expecting `200` or `401`.
   - Node-RED's HTTP Editor (`1880`) is bound strictly to `127.0.0.1:1880` (not exposed on LAN) and protected by fail-closed `adminAuth`; `httpNodeRoot` is disabled (`false`) by default.
3. **Can Node-RED Reach Real PLCs & Energy Meters on the Factory LAN?**
   - **Installed Drivers:** Both `node-red-contrib-s7@^3.1.0` (Siemens S7 ISO-on-TCP, Port `102`) and `node-red-contrib-modbus@^5.43.0` (Modbus TCP, Port `502`, FC03) are **already installed** inside `/data/package.json` on `sf-nodered`.
   - **Important Template vs. Real Device Caveats:**
     - The disabled `tab-real-plc` flows in `flows.json` (`DB100` for S7 and 12 holding registers for `M-MB-01` Modbus TCP) are **initial example templates only** — **NOT** universal register maps valid for arbitrary PLCs or meters.
     - Both example conversion functions currently **omit `data_source: "plc"`** and **do not extract cumulative `energy_kwh`**.
     - The Modbus template is a **machine-telemetry example**, distinct from a **standalone industrial energy meter integration** (which requires vendor-specific IEEE-754 float / cumulative `kWh` register mapping in a separate flow that is not yet implemented).
   - **Container Networking Capability (Theoretical — Not Yet Field-Tested):** Because `sf-nodered` is on a standard Docker bridge network (`sf-internal`) with outbound NAT/masquerade through the host VM's routing table, `sf-nodered` can in principle initiate outbound TCP connections to IPs reachable by the host OS (e.g., TCP `102` / `502`) without `network_mode: host`. **This has NOT been verified against a real OT network yet.**
   - **Current Lab Limitation (VirtualBox NAT — Zero OT Connectivity):** The test VM `smart-factor-lab-01` currently uses **VirtualBox NAT (`nic1="nat"`, `nic2..nic8="none"`)** and has **no live connection to any physical or routed OT/factory LAN**, and `tab-real-plc` is `disabled: true`. Field testing on a routed OT subnet/VLAN with actual PLCs and standalone energy meters is mandatory before factory deployment (see `docs/17_FIELD_PLC_COMMISSIONING_GUIDE.md`).

---

## 5. Observed Discrepancies Between `docker-compose.yml` and Live VM (`smart-factor-lab-01`)

To maintain strict accuracy between declarative configuration and actual VM runtime state:

| Item | `docker-compose.yml` Declaration | Live VM (`smart-factor-lab-01`) Reality | Impact / Action |
| --- | --- | --- | --- |
| **`sf-grafana` & `grafana-data`** | Defined under `profiles: ["engineering"]` | Container is **not running**; `grafana-data` volume not created | Expected (opt-in diagnostic profile). |
| **`smart-factor_nodered-data` volume** | Not referenced (`nodered` uses host bind mount `./deploy/nodered:/data`) | Volume exists in `docker volume ls` (leftover from earlier setup) | Unused; live Node-RED data lives in `/opt/smart-factor/deploy/nodered`. |
| **`smart-factor_default` network** | Only `sf-internal` is declared | Both `smart-factor_sf-internal` and leftover `smart-factor_default` exist | Active containers communicate over `smart-factor_sf-internal`. |
| **`sf-mosquitto` port `1883/tcp`** | Only `8883:8883` is mapped; `mosquitto.conf` opens `listener 8883` only | `docker ps` displays `1883/tcp` (from base image `EXPOSE`) alongside `0.0.0.0:8883->8883/tcp` | Plaintext `1883` is **inactive** and unmapped; only MQTTS `8883` is active. |
| **VirtualBox NAT port forwards** | Compose maps `3000`, `3443`, `8000`, `8883`, `127.0.0.1:1880` on VM | VirtualBox forwards host `127.0.0.1` ports `2222`, `3000`, `8000`, `1880`, `1883`, `8428` (`3443` and `8883` are not forwarded to Windows host) | Lab-only host forwarding detail; inside VM all Compose ports work as declared. |
| **VM `.env` `NODERED_ADMIN_PASS_HASH`** | Expects bcrypt hash | Unescaped `$` in VM `.env` triggers a cosmetic Compose interpolation warning | Node-RED still enforces fail-closed `adminAuth` (`401`); escape `$` as `$$` in production `.env`. |
| **Git `HEAD` inside `/opt/smart-factor`** | — | VM `.git` `HEAD` is at older commit `0fb23db8` with modified/untracked files because updates were deployed via SFTP + `docker compose build` | Active backend/test file SHA-256 hashes match `f7e33fd`; `docs/` reports were not synced to VM. |

---

## 6. Standard Operations Commands

Run all commands from `/opt/smart-factor` on the branch server:

```bash
# Start full default stack (6 services: mosquitto, postgres, victoriametrics, nodered, backend, frontend)
docker compose up -d

# Rebuild and restart backend (runs alembic upgrade head automatically)
docker compose build backend && docker compose up -d backend

# Rebuild and restart frontend
docker compose build frontend && docker compose up -d frontend

# Start with optional engineering Grafana (port 3001)
docker compose --profile engineering up -d

# Check container status & healthchecks
docker ps --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"

# Inspect structured JSON backend logs
docker logs -f --tail 100 sf-backend

# Stop stack cleanly (preserves all named volumes)
docker compose down

# Restart a single service
docker compose restart backend
```
