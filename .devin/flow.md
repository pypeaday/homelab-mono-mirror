**Goal:** Make Home Assistant genuinely useful: better dashboards, meaningful camera alerts, and trustworthy Zigbee sensor monitoring.
**Now:** Changes are implemented and verified in the live UI; final documentation/commit is in progress.
**Done:**
- Connected HA MCP through a local `mcp-remote` stdio bridge; direct Devin legacy-SSE failed, HA itself was healthy.
- Replaced the temporary browser-derived HA token with a deliberately created long-lived token and verified REST API access.
- Inventoried live HA: ZHA (not Zigbee2MQTT), 4 Frigate cameras, existing Frigate blueprint notifications, 13 automations.
- Rebuilt the main Lovelace dashboard into Overview, Sensor health, Cameras, Weather, and System views.
- Rebuilt the Cameras dashboard into Live, Events, and Zones views.
- Split front-door person vs vehicle alerts, made vehicle alerts non-critical/once-per-event, and reduced girls-night-motion repetition.
- Added camera-offline, low-battery, and daily Zigbee-confidence automations.
- Verified dashboards render with no Lovelace error cards and rendered the digest template successfully.
**Parked:**
- Sync stale repo Frigate config with live truth.
- Fix `homeassistant.paynepride.com` reverse-proxy 400 if public access matters.
**Decisions:**
- Treat live HA/Frigate state as authoritative; use the repo for backups, access notes, and durable operational facts.
- Do not use state-only switches as freshness evidence; use real telemetry such as power/environment measurements.
