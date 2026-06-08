# cisco2mqtt

Bridge da apparati **Cisco IOS-XE** a **MQTT**: interroga uno o più device via SSH
(`show ...`, sola lettura), normalizza l'output e pubblica le metriche su MQTT con
retain. Pensato per integrare router e switch Cisco in sistemi di home/building
automation (Home Assistant, openHAB, Node-RED, …) o in dashboard di monitoraggio.

- **Sola lettura**: usa comandi `show` con un account a privilegio minimo. Nessuna modifica alla configurazione degli apparati.
- **Multi-device**: un thread per device, intervallo di poll configurabile.
- **Driver per modello**: il parsing CLI è incapsulato in un driver dedicato per tipo di apparato.
- **Stato di salute**: topic di availability per il bridge e per ogni device, con self-heal opzionale.

## Driver inclusi

| Driver    | Apparato                          | Metriche                                                                 |
|-----------|-----------------------------------|-------------------------------------------------------------------------|
| `c1117`   | Cisco C1117 (edge VDSL2/LTE/BGP)  | system, interfacce, BGP, routing, VDSL, cellular                         |
| `cat3850` | Cisco Catalyst 3850 (switch PoE)  | system, ambiente (ventole/temperature), PSU, PoE, stato per-porta        |

## Topic MQTT

Prefisso configurabile (`MQTT_TOPIC_PREFIX`, default `cisco`):

```
cisco/_bridge/online              online | offline   (LWT del processo)
cisco/<device>/online             online | offline   (per-device, dopo OFFLINE_THRESHOLD poll falliti)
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

I valori sono pubblicati nelle unità finali (kbps, dBm, stringhe di stato), pronti
all'uso senza ulteriori trasformazioni lato consumer.

## Setup

1. **Account di sola lettura sugli apparati** — crea un utente a privilegio minimo
   (solo comandi `show`). Esempio IOS-XE:
   ```
   username readonly_user privilege 1 secret <password>
   write memory
   ```

2. **Configura i device** — copia il template e inserisci i tuoi apparati:
   ```bash
   cp devices.json.example devices.json
   ```
   Campi: `name` (usato nel topic), `driver`, `host`, `user`, `password`,
   `poll_interval` (s), `label`.

3. **Configura il broker** — copia e compila le variabili d'ambiente:
   ```bash
   cp .env.example .env
   ```

4. **Avvia**:
   ```bash
   docker compose up -d --build
   docker compose logs -f
   ```

> **Rete**: il `docker-compose.yml` di esempio usa `network_mode: container:<...>`,
> utile quando solo un altro container ha la rotta/NAT verso gli apparati.
> In un setup standard sostituiscilo con una normale rete bridge/host che
> raggiunga sia il broker MQTT sia i device Cisco.

## Aggiungere un nuovo apparato

Se esiste già un driver per quel modello, basta aggiungere una voce in `devices.json`
e riavviare. Per un nuovo modello:

1. crea `drivers/<nome>.py` con una classe che eredita da `CiscoDriver`
   (override di `COMMANDS` e del metodo `parse(output) -> dict[topic_suffix, value]`);
2. registrala in `DRIVERS` dentro `bridge.py`;
3. aggiungi il device in `devices.json` col nuovo `driver`.

## Configurazione (env)

| Variabile           | Default | Descrizione                                                        |
|---------------------|---------|--------------------------------------------------------------------|
| `MQTT_HOST`         | —       | host del broker MQTT (obbligatorio)                                |
| `MQTT_PORT`         | `1883`  | porta del broker                                                   |
| `MQTT_USER`         | —       | utente MQTT (obbligatorio)                                         |
| `MQTT_PASS`         | —       | password MQTT (obbligatorio)                                       |
| `MQTT_TOPIC_PREFIX` | `cisco` | prefisso dei topic                                                 |
| `OFFLINE_THRESHOLD` | `3`     | poll falliti prima di marcare un device `offline`                  |
| `SELF_HEAL_FAILS`   | `10`    | se TUTTI i device falliscono per N poll, il processo esce (restart). `0` = off |

## Licenza

MIT — vedi [LICENSE](LICENSE).
