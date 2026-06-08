# cisco2mqtt

A bridge from **Cisco IOS-XE** devices to **MQTT**: it polls one or more devices
over SSH (`show ...`, read-only), normalizes the output and publishes the metrics
to MQTT with retain. Meant to integrate Cisco routers and switches into home/building
automation systems (Home Assistant, openHAB, Node-RED, …) or monitoring dashboards.

- **Read-only**: uses `show` commands with a minimum-privilege account. No changes are made to the device configuration.
- **Multi-device**: one thread per device, configurable poll interval.
- **Per-model drivers**: CLI parsing is encapsulated in a dedicated driver per device type.
- **Health**: availability topics for the bridge and for each device, with optional self-heal.

## Included drivers

| Driver    | Device                              | Metrics                                                              |
|-----------|-------------------------------------|---------------------------------------------------------------------|
| `c1117`   | Cisco C1117 (edge VDSL2/LTE/BGP)    | system, interfaces, BGP, routing, VDSL, cellular                     |
| `cat3850` | Cisco Catalyst 3850 (PoE switch)    | system, environment (fans/temperatures), PSU, PoE, per-port status   |

## MQTT topics

Configurable prefix (`MQTT_TOPIC_PREFIX`, default `cisco`):

```
cisco/_bridge/online              online | offline   (process LWT)
cisco/<device>/online             online | offline   (per-device, after OFFLINE_THRESHOLD failed polls)
cisco/<device>/sys/...            sysname, uptime, version, model, cpu_*, mem_*
cisco/<device>/iface/<if>/...     status, rx_bps, tx_bps                (c1117)
cisco/<device>/vdsl/...           sync/attainable/snr/attenuation/...   (c1117)
cisco/<device>/cellular/...       sim / net / radio                     (c1117)
cisco/<device>/bgp/...            peer_state, prefixes_rcvd, local_as   (c1117)
cisco/<device>/env/...            fan_*, temp_inlet, temp_hotspot       (cat3850)
cisco/<device>/psu/<n>/...        pid, serial, status, watts            (cat3850)
cisco/<device>/poe/...            available_w, used_w, remaining_w      (cat3850)
cisco/<device>/port/<port>/...    status, vlan, duplex, speed, poe_*    (cat3850)
```

Values are published in their final units (kbps, dBm, status strings), ready to use
without further transformation on the consumer side.

## Setup

1. **Read-only account on the devices** — create a minimum-privilege user
   (`show` commands only). IOS-XE example:
   ```
   username readonly_user privilege 1 secret <password>
   write memory
   ```

2. **Configure the devices** — copy the template and add your devices:
   ```bash
   cp devices.json.example devices.json
   ```
   Fields: `name` (used in the topic), `driver`, `host`, `user`, `password`,
   `poll_interval` (s), `label`.

3. **Configure the broker** — copy and fill in the environment variables:
   ```bash
   cp .env.example .env
   ```

4. **Run**:
   ```bash
   docker compose up -d --build
   docker compose logs -f
   ```

> **Networking**: the example `docker-compose.yml` uses
> `network_mode: container:<...>`, useful when only another container has the
> route/NAT to the devices. In a standard setup replace it with a normal
> bridge/host network that can reach both the MQTT broker and the Cisco devices.

## Adding a new device

If a driver for that model already exists, just add an entry to `devices.json`
and restart. For a new model:

1. create `drivers/<name>.py` with a class that inherits from `CiscoDriver`
   (override `COMMANDS` and the `parse(output) -> dict[topic_suffix, value]` method);
2. register it in `DRIVERS` inside `bridge.py`;
3. add the device to `devices.json` with the new `driver`.

## Configuration (env)

| Variable            | Default | Description                                                            |
|---------------------|---------|------------------------------------------------------------------------|
| `MQTT_HOST`         | —       | MQTT broker host (required)                                            |
| `MQTT_PORT`         | `1883`  | broker port                                                            |
| `MQTT_USER`         | —       | MQTT user (required)                                                   |
| `MQTT_PASS`         | —       | MQTT password (required)                                               |
| `MQTT_TOPIC_PREFIX` | `cisco` | topic prefix                                                           |
| `OFFLINE_THRESHOLD` | `3`     | failed polls before marking a device `offline`                        |
| `SELF_HEAL_FAILS`   | `10`    | if ALL devices fail for N polls, the process exits (restart). `0` = off |

## License

MIT — see [LICENSE](LICENSE).
