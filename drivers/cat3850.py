"""Driver per Cisco Catalyst WS-C3850-48P-S (sw01).

Publica system + env + PSU + PoE aggregati + stato per ognuna delle 54
interfacce (48 Gi + 4 Te + 2 Po). Tutto solo via SSH (SNMP non abilitato).

Topic prefix: `cisco/sw01/` (gestito dal bridge).
"""
from __future__ import annotations
import re

from .base import CiscoDriver, first


def _sanitize_ifname(name: str) -> str:
    """Gi1/0/1 -> Gi1_0_1, Te1/1/1 -> Te1_1_1, Po1 -> Po1."""
    return name.replace("/", "_")


class Cat3850Driver(CiscoDriver):

    COMMANDS = [
        "show version | include uptime|Cisco IOS|System image|cisco WS-C",
        "show inventory | begin Switch 1",
        "show env all",
        "show interfaces status",
        "show power inline",
    ]

    # --- system ---
    _RE_UPTIME    = re.compile(r"^(\S+) uptime is (.+?)\s*$", re.MULTILINE)
    _RE_VERSION   = re.compile(r"Cisco IOS Software.*?Version\s+(\S+)")
    _RE_SW_VER    = re.compile(r'System image file is "(\S+)"')
    _RE_MODEL     = re.compile(r"cisco (WS-C\S+)")
    _RE_SN        = re.compile(r'PID:\s*(WS-C\S+)\s*,\s*VID:\s*\S+\s*,\s*SN:\s*(\S+)')

    # --- env ---
    _RE_FAN       = re.compile(r"^Switch \d+ FAN (\d+) is (\S+)", re.MULTILINE)
    _RE_FAN_PS    = re.compile(r"^FAN PS-(\d+) is (\S+)", re.MULTILINE)
    _RE_TEMP_INL  = re.compile(r"^Inlet Temperature Value:\s*(\d+)", re.MULTILINE)
    _RE_TEMP_HOT  = re.compile(r"^Hotspot Temperature Value:\s*(\d+)", re.MULTILINE)
    # PSU row: "1A  PWR-C1-715WAC       LIT21253953  OK              Good    Good     715"
    _RE_PSU       = re.compile(r"^\s*1([AB])\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\d+)", re.MULTILINE)

    # --- interfaces status — colonne fisse, parsing per slice posizionale ---
    # Header esempio:
    # "Port      Name               Status       Vlan       Duplex  Speed Type"
    # "Gi1/0/23  Switch Quadro Elet connected   113        a-full  a-100 10/100/1000BaseTX"

    # --- power inline (PoE) ---
    # "Gi1/0/21  auto   on         15.4    MikroTik            4     30.0"
    _RE_POE_LINE  = re.compile(
        r"^(Gi\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(.{1,20}?)\s+(\S+)\s+(\S+)\s*$",
        re.MULTILINE,
    )

    def parse(self, out: str) -> dict[str, str]:
        d: dict[str, str] = {}

        # --- system ---
        m = self._RE_UPTIME.search(out)
        if m:
            d["sys/sysname"] = m.group(1).strip()
            d["sys/uptime"]  = m.group(2).strip()
        if (v := first(self._RE_VERSION, out)): d["sys/version"]    = v
        if (v := first(self._RE_SW_VER, out)):  d["sys/sw_image"]   = v
        if (v := first(self._RE_MODEL, out)):   d["sys/model"]      = v
        m = self._RE_SN.search(out)
        if m:
            d["sys/serial"] = m.group(2)

        # --- env: fan ---
        for m in self._RE_FAN.finditer(out):
            d[f"env/fan_{m.group(1)}"] = m.group(2)
        for m in self._RE_FAN_PS.finditer(out):
            d[f"env/fan_ps{m.group(1)}"] = m.group(2)
        # --- env: temp ---
        if (v := first(self._RE_TEMP_INL, out)): d["env/temp_inlet"]   = v
        if (v := first(self._RE_TEMP_HOT, out)): d["env/temp_hotspot"] = v
        # --- env: PSU ---
        for m in self._RE_PSU.finditer(out):
            slot = "1" if m.group(1) == "A" else "2"
            d[f"psu/{slot}/pid"]       = m.group(2)
            d[f"psu/{slot}/serial"]    = m.group(3)
            d[f"psu/{slot}/status"]    = m.group(4)
            d[f"psu/{slot}/sys_power"] = m.group(5)
            d[f"psu/{slot}/poe_power"] = m.group(6)
            d[f"psu/{slot}/watts"]     = m.group(7)

        # --- interfaces status: parsing posizionale ---
        ports = self._parse_iface_status(out)
        for p in ports:
            sn = _sanitize_ifname(p["name"])
            d[f"port/{sn}/description"] = p["desc"]
            d[f"port/{sn}/status"]      = p["status"]
            d[f"port/{sn}/vlan"]        = p["vlan"]
            d[f"port/{sn}/duplex"]      = p["duplex"]
            d[f"port/{sn}/speed"]       = p["speed"]
        up = sum(1 for p in ports if p["status"] == "connected")
        d["ports/up_count"]   = str(up)
        d["ports/down_count"] = str(len(ports) - up)

        # --- power inline ---
        poe = self._parse_poe(out)
        for ifname, vals in poe.items():
            sn = _sanitize_ifname(ifname)
            d[f"port/{sn}/poe_admin"] = vals["admin"]
            d[f"port/{sn}/poe_oper"]  = vals["oper"]
            d[f"port/{sn}/poe_w"]     = vals["watts"]
            d[f"port/{sn}/poe_device"] = vals["device"]
        # aggregati PoE da header "Module  Available  Used  Remaining"
        agg = re.search(r"^\s*\d+\s+(\d+\.\d+)\s+(\d+\.\d+)\s+(\d+\.\d+)", out, re.MULTILINE)
        if agg:
            d["poe/available_w"] = agg.group(1)
            d["poe/used_w"]      = agg.group(2)
            d["poe/remaining_w"] = agg.group(3)
        d["poe/devices_count"] = str(sum(1 for v in poe.values() if v["oper"] == "on"))

        return d

    # Set di valori validi per lo stato (per ancorare il regex e riconoscere
    # la fine della description, che è l'unico campo che può contenere spazi)
    _STATUS_VALUES = ("connected", "notconnect", "disabled", "monitoring",
                      "err-disabled", "suspended", "inactive", "dormant",
                      "down", "faulty", "linkFlapBlocked")

    @classmethod
    def _parse_iface_status(cls, out: str) -> list[dict]:
        """Parse `show interfaces status` riga per riga, usando il valore di
        Status come ancora (è bounded a un set fisso, descrizione contiene
        spazi → unsafe slicing posizionale)."""
        status_alt = "|".join(re.escape(s) for s in cls._STATUS_VALUES)
        line_re = re.compile(
            rf"^(?P<port>(?:Gi|Te|Fa|Po|Twe|Hu)\S*)\s+"
            rf"(?P<desc>.*?)\s+"
            rf"(?P<status>{status_alt})\s+"
            rf"(?P<vlan>\S+)\s+"
            rf"(?P<duplex>\S+)\s+"
            rf"(?P<speed>\S+)\s+"
            rf"(?P<type>\S.*?)\s*$"
        )
        ports = []
        for line in out.splitlines():
            m = line_re.match(line)
            if not m:
                continue
            ports.append({
                "name":   m.group("port"),
                "desc":   m.group("desc").strip(),
                "status": m.group("status"),
                "vlan":   m.group("vlan"),
                "duplex": m.group("duplex"),
                "speed":  m.group("speed"),
            })
        return ports

    @classmethod
    def _parse_poe(cls, out: str) -> dict[str, dict]:
        """Parse `show power inline` per-port lines. Solo Gi (le Te/Po non hanno PoE)."""
        poe: dict[str, dict] = {}
        for m in cls._RE_POE_LINE.finditer(out):
            ifname = m.group(1)
            poe[ifname] = {
                "admin":  m.group(2),
                "oper":   m.group(3),
                "watts":  m.group(4),
                "device": m.group(5).strip(),
                "class":  m.group(6),
                "max":    m.group(7),
            }
        return poe
