# MINJ Stack MVP TODO

## Delivered

- [x] FastAPI health, telemetry, machines, summary, and WebSocket endpoints.
- [x] PostgreSQL persistence with latest machine state in memory.
- [x] React Arabic operations dashboard with live connection indicator.
- [x] Dockerfiles and Compose services for backend and frontend.
- [x] MQTT consumer in FastAPI subscribed to the canonical telemetry topic.
- [x] VictoriaMetrics write path for power, status, temperature, and counters.
- [x] Node-RED lab flow simulating five machines through Mosquitto.
- [x] MQTT hardening verified: TLS on 8883, anonymous access rejected, sf-backend read-only, and sf-nodered publish-only ACL.

## Next hardening and product work

- [x] Replace anonymous MQTT Lab access with users, ACLs, and TLS on port 8883.
- [x] Add Alembic migrations and persistent DB state recovery on backend startup.
- [x] Add store-and-forward buffering and retry queues (SQLite spool volume).
- [x] Add Modbus/S7 read-only simulator and OEE (Availability × Performance × Quality) reconciliation tests (`pytest`).
- [x] Add RBAC (5 industrial roles) and persistent PostgreSQL audit logging (`audit_logs`).
- [x] Add reverse proxy HTTPS (`3443`/`3000`) and internal-only service exposure (`sf-internal` network, loopback bindings).
- [x] Add Grafana as an optional engineering-only profile (`--profile engineering` with VictoriaMetrics and PostgreSQL provisioning).
- [x] Install production `node-red-contrib-s7` & `node-red-contrib-modbus` drivers, configure MQTT LWT + 15s PLC timeout watchdog, and add disabled-by-default Real PLC templates in Node-RED.
