"""cisco2mqtt — bridge SSH→MQTT multi-device per apparati Cisco IOS-XE.

Per ogni device dichiarato in devices.json apre una thread che:
  - apre SSH ogni POLL_INTERVAL
  - chiama driver.poll() per ottenere dict {topic_suffix: value}
  - publica su `cisco/<name>/<topic_suffix>` retain=True
  - aggiorna `cisco/<name>/online` (online/offline) in base all'esito

LWT bridge: `cisco/_bridge/online` (online/offline).

Pattern analogo a /opt/docker/hikvision2mqtt/bridge.py.
"""
from __future__ import annotations
import json
import logging
import os
import signal
import threading
import time

import paho.mqtt.client as mqtt

from drivers.c1117 import C1117Driver
from drivers.cat3850 import Cat3850Driver


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("cisco2mqtt")

DEVICES_CONFIG = os.environ.get("DEVICES_CONFIG", "/app/devices.json")
MQTT_HOST = os.environ["MQTT_HOST"]
MQTT_PORT = int(os.environ.get("MQTT_PORT", 1883))
MQTT_USER = os.environ["MQTT_USER"]
MQTT_PASS = os.environ["MQTT_PASS"]
MQTT_PREFIX = os.environ.get("MQTT_TOPIC_PREFIX", "cisco")
OFFLINE_THRESHOLD = int(os.environ.get("OFFLINE_THRESHOLD", 3))
# Self-heal: se TUTTI i device falliscono per >= questo numero di poll
# consecutivi, la netns condivisa con openhab_main è probabilmente orfana
# (openhab_main riavviato) → esci per farsi riavviare da `restart: always`,
# che riaggancia la netns corrente. 0 = disabilitato. Default ~5 min @30s.
SELF_HEAL_FAILS = int(os.environ.get("SELF_HEAL_FAILS", 10))

DRIVERS = {
    "c1117": C1117Driver,
    "cat3850": Cat3850Driver,
}

stop_event = threading.Event()


class Device:
    def __init__(self, cfg: dict, mqttc: mqtt.Client):
        self.name = cfg["name"]
        driver_cls = DRIVERS[cfg["driver"]]
        self.driver = driver_cls(cfg["host"], cfg["user"], cfg["password"])
        self.poll_interval = int(cfg.get("poll_interval", 30))
        self.prefix = f"{MQTT_PREFIX}/{self.name}"
        self.mqttc = mqttc
        self.log = logging.getLogger(f"dev.{self.name}")
        self._fail_count = 0
        self._last_online: str | None = None

    def publish(self, suffix: str, value: str, retain: bool = True) -> None:
        self.mqttc.publish(f"{self.prefix}/{suffix}", value, retain=retain, qos=1)

    def set_online(self, online: bool) -> None:
        state = "online" if online else "offline"
        if state != self._last_online:
            self.publish("online", state)
            self._last_online = state

    def loop(self) -> None:
        # Stagger startup leggermente
        time.sleep(1)
        self.log.info("starting, interval=%ds, host=%s",
                      self.poll_interval, self.driver.host)
        while not stop_event.is_set():
            try:
                items = self.driver.poll()
                for k, v in items.items():
                    self.publish(k, str(v))
                self.log.info("pushed %d items", len(items))
                self._fail_count = 0
                self.set_online(True)
            except Exception as ex:
                self._fail_count += 1
                self.log.warning("poll failed (#%d): %s", self._fail_count, ex)
                if self._fail_count >= OFFLINE_THRESHOLD:
                    self.set_online(False)
            stop_event.wait(self.poll_interval)


def load_devices(mqttc: mqtt.Client) -> list[Device]:
    with open(DEVICES_CONFIG) as f:
        cfg = json.load(f)
    out = []
    for d in cfg.get("devices", []):
        for req in ("name", "host", "user", "password", "driver"):
            if req not in d:
                log.warning("skipping invalid device: missing %s in %s", req, d)
                break
        else:
            if d["driver"] not in DRIVERS:
                log.warning("unknown driver %r for %s", d["driver"], d["name"])
                continue
            out.append(Device(d, mqttc))
    return out


def on_connect(c, _userdata, _flags, rc):
    log.info("MQTT connected rc=%s", rc)
    c.publish(f"{MQTT_PREFIX}/_bridge/online", "online", retain=True, qos=1)


def shutdown(_signo, _frame):
    log.info("shutdown")
    stop_event.set()
    try:
        mqttc.publish(f"{MQTT_PREFIX}/_bridge/online", "offline", retain=True, qos=1)
        mqttc.loop_stop()
        mqttc.disconnect()
    except Exception:
        pass


mqttc = mqtt.Client(client_id="cisco2mqtt", clean_session=False)
mqttc.username_pw_set(MQTT_USER, MQTT_PASS)
mqttc.will_set(f"{MQTT_PREFIX}/_bridge/online", "offline", retain=True, qos=1)
mqttc.on_connect = on_connect

signal.signal(signal.SIGTERM, shutdown)
signal.signal(signal.SIGINT, shutdown)


def main():
    mqttc.connect(MQTT_HOST, MQTT_PORT, keepalive=60)
    mqttc.loop_start()
    devices = load_devices(mqttc)
    log.info("loaded %d device(s): %s", len(devices), [d.name for d in devices])
    for dev in devices:
        threading.Thread(target=dev.loop, daemon=True, name=f"{dev.name}-loop").start()
    while not stop_event.is_set():
        stop_event.wait(60)
        # Self-heal netns orfana: esci (→ restart) solo se TUTTI i device
        # falliscono da troppo tempo. Un singolo device down non basta.
        if (SELF_HEAL_FAILS and devices
                and all(d._fail_count >= SELF_HEAL_FAILS for d in devices)):
            log.error("tutti i %d device falliti >=%d poll: netns probabilmente "
                      "orfana, esco per restart", len(devices), SELF_HEAL_FAILS)
            try:
                mqttc.publish(f"{MQTT_PREFIX}/_bridge/online", "offline",
                              retain=True, qos=1)
            except Exception:
                pass
            os._exit(1)
    log.info("bye")


if __name__ == "__main__":
    main()
