# MINJ Stack MVP Implementation Plan

## Runtime architecture

The VM now runs a lab version of the Edge-first path:

```text
Node-RED simulator / future PLC drivers
              ↓ MQTT topic QoS 1
        Mosquitto broker
              ↓ MQTT subscription
        FastAPI ingestion
          ├── PostgreSQL: relational telemetry history
          ├── VictoriaMetrics: time-series metrics
          └── WebSocket: live React dashboard
```

React is the operator-facing read-only dashboard. Grafana remains an optional engineering profile, not the commercial UI. InfluxDB is not used because VictoriaMetrics is the selected lighter-weight time-series store for this Edge/VM footprint.

## Current implementation

- `backend/`: FastAPI validation, PostgreSQL persistence, MQTT consumer, VictoriaMetrics import, summary/OEE estimate, and WebSocket updates.
- `frontend/`: React + Vite Arabic operations dashboard.
- `deploy/nodered/flows.json`: lab-only five-machine telemetry simulator publishing the canonical topic shape.
- `deploy/mosquitto.conf`: lab broker configuration; anonymous access is intentionally temporary and must not be used on a plant network.
- `docker-compose.yml`: all services and internal service discovery.

## Safety boundary

The stack accepts read-only telemetry only. There is no PLC write/control path. The Node-RED flow is a simulator and does not connect to real industrial devices.

## Next gates

First prove MQTT-to-FastAPI-to-PostgreSQL/VictoriaMetrics flow for 48 hours. Then replace anonymous MQTT with TLS/users/ACLs, add durable migrations and store-and-forward, and only after that connect a read-only Modbus/S7 source.
