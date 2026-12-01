# MQTT Lab Security

The VM deployment generates these files at runtime and keeps them out of source control:

- `deploy/mosquitto/passwd`: Mosquitto password hashes.
- `deploy/mosquitto/acl`: per-client topic permissions.
- `deploy/mosquitto/certs/`: private CA and broker certificate/key.
- `.env`: backend MQTT password used by Compose.
- `deploy/nodered/flows_cred.json`: Node-RED broker credentials.

The lab policy uses TLS on port 8883, disables anonymous access, and gives `sf-backend` read access while `sf-nodered` can publish only to `factory/f1/line/l1/machine/+/telemetry`. This is a lab CA; replace it with an enterprise CA or a plant-approved PKI before production.
