# AGENTS

## Home Assistant operations

- Live Home Assistant is authoritative: `http://100.92.64.94:8123` (HA OS VM on `ghost`). Do not trust stale copied config in this repo when it conflicts with live state.
- Long-lived API work uses the token file at `/home/nic/.local/share/devin/homeassistant-mcp-token`. It is a deliberately created long-lived token, local-only, mode `0600`, and must never be committed or printed.
- Devin MCP access is configured in `.devin/mcp_config.json` through `mcp-remote` stdio because Devin's direct legacy-SSE client fails against this HA version. The Authorization header lives in `/home/nic/.local/share/devin/homeassistant-mcp-headers`, also local-only.
- HA currently exposes only the small Assist MCP toolset. Use direct REST/WebSocket API for inventory, dashboards, automations, and registry work.
- Lovelace writes are reversible through websocket command `lovelace/config/save`; camera dashboard uses `url_path: dashboard-cameras`.
- Automation writes use `POST /api/config/automation/config/{id}`. Existing IDs and configs are backed up under `backups/homeassistant/`.

## 2026-11-27 HA rebuild facts

- Zigbee is ZHA, not Zigbee2MQTT. No `zigbee2mqtt/` MQTT topics were present.
- Frigate is old (`0.14.1`) but working; live MQTT is enabled. Camera alerting uses the SgtBatten Frigate blueprint.
- Front-door alerts were split: person alerts are critical/high signal; vehicle alerts are non-critical, once per event, longer cooldown.
- Zigbee confidence uses batteries plus freshness of real telemetry. State-only switches are not valid freshness signals because unchanged states do not prove a device is reporting.
- `https://homeassistant.paynepride.com` is fixed and verified: root returns the HA UI, authenticated `/api/` returns 200, and `/api/websocket` completes `auth_ok`.
- HA reverse-proxy trust is deliberately narrow: `/config/configuration.yaml` has `http.use_x_forwarded_for: true` and trusts only `192.168.1.9` (`ghost` LAN / Traefik host-network source). HA config backup before the edit: `/config/configuration.yaml.backup-2026-11-27` inside the HA VM.
- Traefik routes `homeassistant.paynepride.com` to `http://192.168.1.70:8123` (HA LAN IP), not the tailnet IP, so the proxy source IP is deterministic. Live file backup on `ghost`: `/tank/encrypted/docker/traefik/config.yml.backup-2026-11-27`.
- Token-file gotcha: `homeassistant-mcp-token` must contain the bare JWT only. `homeassistant-mcp-headers` must contain exactly one `Bearer ` prefix in the Authorization line.
