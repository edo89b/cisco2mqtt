"""Driver per Cisco C1117-4PLTEEA (ro01 — edge VDSL2 + LTE backup + BGP).

Sostituisce sia il vecchio ro01_vdsl_poller (PUT REST OH) sia i Thing
snmp:target:ro01_*: tutto via SSH `show ...` + publish MQTT.

Topic prefix: `cisco/ro01/` (gestito dal bridge).
"""
from __future__ import annotations
import re

from .base import CiscoDriver, first, first_int


# ifname Cisco -> nome sanitizzato per topic/item OH (no '/')
_IFACE_MAP = {
    "Et0/3/0.100": "Et030_100",
    "Vl1":         "Vl1",
    "Ce0/2/0":     "Ce020",
}


class C1117Driver(CiscoDriver):

    COMMANDS = [
        # system
        "show version | include uptime|IOS|Version|Compiled|cisco C1117",
        "show processes cpu | include CPU utilization",
        "show processes memory | include Processor",
        # iface (3) — only those that have IPs
        "show interfaces Ethernet0/3/0.100",
        "show interfaces Vlan1",
        "show interfaces Cellular0/2/0",
        # routing/BGP
        "show ip route summary | include Total",
        "show ip bgp summary",
        # VDSL line + cellular
        "show controllers vdsl 0/3/0",
        "show cellular 0/2/0 hardware",
        "show cellular 0/2/0 network",
        "show cellular 0/2/0 radio",
        "show cellular 0/2/0 security",
        "show cellular 0/2/0 profile",
    ]

    # ---- regex pre-compilate ----

    _RE_UPTIME       = re.compile(r"^(\S+) uptime is (.+?)\s*$", re.MULTILINE)
    _RE_VERSION      = re.compile(r"Cisco IOS-XE Software,?.*?Version\s+(\S+)")
    _RE_MODEL        = re.compile(r"cisco (C1117\S+)")
    _RE_CPU          = re.compile(r"CPU utilization for five seconds:\s+(\d+)%\S*\s+one minute:\s+(\d+)%\S*\s+five minutes:\s+(\d+)%")
    _RE_MEM          = re.compile(r"^Processor\s+\S+\s+(\d+)\s+(\d+)\s+(\d+)", re.MULTILINE)
    _RE_ROUTES_TOTAL = re.compile(r"^Total\s+\S+\s+(\d+)", re.MULTILINE)

    # iface (per interface block parsed con regex separate)
    _RE_IFACE_HEADER = re.compile(r"^(\S+) is (\S+), line protocol is (\S+)", re.MULTILINE)
    _RE_IFACE_IN_BPS = re.compile(r"5 minute input rate (\d+) bits/sec")
    _RE_IFACE_OUT_BPS= re.compile(r"5 minute output rate (\d+) bits/sec")

    # BGP summary
    _RE_BGP_LOCAL_AS = re.compile(r"local AS number (\d+)")
    _RE_BGP_LINE     = re.compile(r"^(\d+\.\d+\.\d+\.\d+)\s+\d+\s+(\d+)\s+\d+\s+\d+\s+\d+\s+\d+\s+\d+\s+\S+\s+(\S+)", re.MULTILINE)
    # ^^ neighbor V AS MsgRcvd MsgSent TblVer InQ OutQ Up/Down State/PfxRcd

    # VDSL
    _RE_VDSL_STATUS  = re.compile(r"^Modem Status:\s+(.+?)\s*$", re.MULTILINE)
    _RE_VDSL_MODE    = re.compile(r"^Trained Mode:\s+(.+?)\s*$", re.MULTILINE)
    _RE_VDSL_LA      = re.compile(r"^Line Attenuation:\s+(-?\d+\.?\d*)\s+dB\s+(-?\d+\.?\d*)\s+dB", re.MULTILINE)
    _RE_VDSL_SA      = re.compile(r"^Signal Attenuation:\s+(-?\d+\.?\d*)\s+dB\s+(-?\d+\.?\d*)\s+dB", re.MULTILINE)
    _RE_VDSL_NM      = re.compile(r"^Noise Margin:\s+(-?\d+\.?\d*)\s+dB\s+(-?\d+\.?\d*)\s+dB", re.MULTILINE)
    _RE_VDSL_ATT     = re.compile(r"^Attainable Rate:\s+(\d+) kbits/s\s+(\d+) kbits/s", re.MULTILINE)
    _RE_VDSL_PWR     = re.compile(r"^Actual Power:\s+(-?\d+\.?\d*) dBm\s+(-?\d+\.?\d*) dBm", re.MULTILINE)
    _RE_VDSL_SPEED   = re.compile(r"^Speed \(kbps\):\s+NA\s+(\d+)\s+NA\s+(\d+)", re.MULTILINE)
    _RE_VDSL_CRC     = re.compile(r"^CRC Errors:\s+\S+\s+(\d+)\s+\S+\s+(\d+)", re.MULTILINE)

    # Cellular SIM
    _RE_CEL_IMSI     = re.compile(r"International Mobile Subscriber Identity \(IMSI\)\s*=\s*(\S+)")
    _RE_CEL_ICCID    = re.compile(r"Integrated Circuit Card ID \(ICCID\)\s*=\s*(\S+)")
    _RE_CEL_IMEI     = re.compile(r"International Mobile Equipment Identity \(IMEI\)\s*=\s*(\S+)")
    _RE_CEL_MSISDN   = re.compile(r"Digital Network-Number \(MSISDN\)\s*=[ \t]*(\S*)", re.MULTILINE)
    _RE_CEL_SIMST    = re.compile(r"^SIM Status\s*=\s*(.+?)\s*$", re.MULTILINE)
    _RE_CEL_ACTIVE   = re.compile(r"^Active SIM\s*=\s*(\d+)", re.MULTILINE)
    _RE_CEL_APN      = re.compile(r"^Access Point Name \(APN\)\s*=\s*(\S+)", re.MULTILINE)
    # Cellular Network
    _RE_CEL_OPER     = re.compile(r"^Network\s*=\s*(.+?)\s*$", re.MULTILINE)
    _RE_CEL_MCC      = re.compile(r"Mobile Country Code \(MCC\)\s*=\s*(\d+)")
    _RE_CEL_MNC      = re.compile(r"Mobile Network Code \(MNC\)\s*=\s*(\d+)")
    _RE_CEL_ROAM     = re.compile(r"Current Roaming Status\s*=\s*(.+?)\s*$", re.MULTILINE)
    _RE_CEL_SVCST    = re.compile(r"Current Service Status\s*=\s*(.+?)\s*$", re.MULTILINE)
    _RE_CEL_MODE     = re.compile(r"^System Mode\s*=\s*(.+?)\s*$", re.MULTILINE)
    _RE_CEL_CELLID   = re.compile(r"^Cell ID\s*=\s*(\d+)", re.MULTILINE)
    _RE_CEL_TAC      = re.compile(r"Tracking Area Code \(TAC\)\s*=\s*(\d+)")
    # Cellular Radio
    _RE_CEL_BAND     = re.compile(r"^LTE Band\s*=\s*(\S+)", re.MULTILINE)
    _RE_CEL_BW       = re.compile(r"^LTE Bandwidth\s*=\s*(\d+\s*MHz)", re.MULTILINE)
    _RE_CEL_RSSI     = re.compile(r"Current RSSI\s*=\s*(-?\d+)\s*dBm")
    _RE_CEL_RSRP     = re.compile(r"Current RSRP\s*=\s*(-?\d+)\s*dBm")
    _RE_CEL_RSRQ     = re.compile(r"Current RSRQ\s*=\s*(-?\d+)\s*dB")
    _RE_CEL_SNR      = re.compile(r"Current SNR\s*=\s*(-?\d+\.?\d*)\s*dB")
    _RE_CEL_TEMP     = re.compile(r"Current Modem Temperature\s*=\s*(\d+)\s*deg C")

    # BGP peer state map (numeric -> string per uniformare con OH)
    _BGP_STATE_MAP = {"1": "Idle", "2": "Connect", "3": "Active",
                      "4": "OpenSent", "5": "OpenConfirm", "6": "Established"}

    def parse(self, out: str) -> dict[str, str]:
        d: dict[str, str] = {}

        # --- system ---
        m = self._RE_UPTIME.search(out)
        if m:
            d["sys/uptime"] = m.group(2).strip()
            d["sys/sysname"] = m.group(1).strip()
        if (v := first(self._RE_VERSION, out)):  d["sys/version"]  = v
        if (v := first(self._RE_MODEL, out)):     d["sys/model"]    = v
        m = self._RE_CPU.search(out)
        if m:
            d["sys/cpu_5sec"] = m.group(1)
            d["sys/cpu_1min"] = m.group(2)
            d["sys/cpu_5min"] = m.group(3)
        m = self._RE_MEM.search(out)
        if m:
            # Processor   <pool>  Total     Used     Free
            d["sys/mem_used"] = m.group(2)
            d["sys/mem_free"] = m.group(3)

        # --- iface (3) ---
        # Per ognuna ricerco il blocco e parso status + bps
        for ifname, oh_name in _IFACE_MAP.items():
            # Sicurezza: cerco un blocco specifico per quel ifname
            block_re = re.compile(
                rf"^{re.escape(ifname)} is (\S+), line protocol is (\S+).*?"
                r"5 minute input rate (\d+) bits/sec.*?"
                r"5 minute output rate (\d+) bits/sec",
                re.DOTALL | re.MULTILINE,
            )
            bm = block_re.search(out)
            if bm:
                adm, lp = bm.group(1), bm.group(2)
                status = "up" if (adm.lower() == "up" and lp.lower() == "up") else \
                         "admin-down" if "admin" in adm.lower() else \
                         "down"
                d[f"iface/{oh_name}/status"] = status
                d[f"iface/{oh_name}/rx_bps"] = bm.group(3)
                d[f"iface/{oh_name}/tx_bps"] = bm.group(4)

        # --- routing ---
        m = self._RE_ROUTES_TOTAL.search(out)
        if m: d["route/total"] = m.group(1)

        # --- BGP ---
        if (v := first(self._RE_BGP_LOCAL_AS, out)):
            d["bgp/local_as"] = v
        # Una sola riga peer — prendo la prima
        bgp_m = self._RE_BGP_LINE.search(out)
        if bgp_m:
            d["bgp/peer_remote_as"] = bgp_m.group(2)
            # Up/Down + State/PfxRcd:
            state_or_pfxrcd = bgp_m.group(3)
            if state_or_pfxrcd.isdigit():
                # numero = prefissi ricevuti => peer Established
                d["bgp/peer_state"] = "Established"
                d["bgp/prefixes_rcvd"] = state_or_pfxrcd
            else:
                d["bgp/peer_state"] = state_or_pfxrcd
                d["bgp/prefixes_rcvd"] = "0"

        # --- VDSL ---
        if (v := first(self._RE_VDSL_STATUS, out)): d["vdsl/status"] = v
        if (v := first(self._RE_VDSL_MODE, out)):   d["vdsl/mode"]   = v
        if (m := self._RE_VDSL_LA.search(out)):
            d["vdsl/line_attenuation_ds_db"] = m.group(1)
            d["vdsl/line_attenuation_us_db"] = m.group(2)
        if (m := self._RE_VDSL_SA.search(out)):
            d["vdsl/signal_attenuation_ds_db"] = m.group(1)
            d["vdsl/signal_attenuation_us_db"] = m.group(2)
        if (m := self._RE_VDSL_NM.search(out)):
            d["vdsl/snr_margin_ds_db"] = m.group(1)
            d["vdsl/snr_margin_us_db"] = m.group(2)
        if (m := self._RE_VDSL_ATT.search(out)):
            d["vdsl/attainable_ds_kbps"] = m.group(1)
            d["vdsl/attainable_us_kbps"] = m.group(2)
        if (m := self._RE_VDSL_PWR.search(out)):
            d["vdsl/power_ds_dbm"] = m.group(1)
            d["vdsl/power_us_dbm"] = m.group(2)
        if (m := self._RE_VDSL_SPEED.search(out)):
            d["vdsl/sync_ds_kbps"] = m.group(1)
            d["vdsl/sync_us_kbps"] = m.group(2)
        if (m := self._RE_VDSL_CRC.search(out)):
            d["vdsl/crc_ds"] = m.group(1)
            d["vdsl/crc_us"] = m.group(2)

        # --- Cellular SIM ---
        if (v := first(self._RE_CEL_IMSI, out)):   d["cellular/sim/imsi"]   = v
        if (v := first(self._RE_CEL_ICCID, out)):  d["cellular/sim/iccid"]  = v
        if (v := first(self._RE_CEL_IMEI, out)):   d["cellular/sim/imei"]   = v
        v = first(self._RE_CEL_MSISDN, out)
        d["cellular/sim/msisdn"] = v if v else "—"
        if (v := first(self._RE_CEL_SIMST, out)):  d["cellular/sim/status"] = v
        if (v := first(self._RE_CEL_ACTIVE, out)): d["cellular/sim/active"] = v
        if (v := first(self._RE_CEL_APN, out)):    d["cellular/sim/apn"]    = v

        # --- Cellular Network ---
        if (v := first(self._RE_CEL_OPER, out)):  d["cellular/net/operator"]      = v
        if (v := first(self._RE_CEL_MCC, out)):   d["cellular/net/mcc"]           = v
        if (v := first(self._RE_CEL_MNC, out)):   d["cellular/net/mnc"]           = v
        if (v := first(self._RE_CEL_ROAM, out)):  d["cellular/net/roaming"]       = v
        if (v := first(self._RE_CEL_SVCST, out)): d["cellular/net/service_status"]= v
        if (v := first(self._RE_CEL_MODE, out)):  d["cellular/net/mode"]          = v
        if (v := first(self._RE_CEL_CELLID, out)):d["cellular/net/cell_id"]       = v
        if (v := first(self._RE_CEL_TAC, out)):   d["cellular/net/tac"]           = v

        # --- Cellular Radio ---
        if (v := first(self._RE_CEL_BAND, out)):  d["cellular/radio/band"]        = v
        if (v := first(self._RE_CEL_BW, out)):    d["cellular/radio/bandwidth"]   = v
        if (v := first(self._RE_CEL_RSSI, out)):  d["cellular/radio/rssi"]        = v
        if (v := first(self._RE_CEL_RSRP, out)):  d["cellular/radio/rsrp"]        = v
        if (v := first(self._RE_CEL_RSRQ, out)):  d["cellular/radio/rsrq"]        = v
        if (v := first(self._RE_CEL_SNR, out)):   d["cellular/radio/snr"]         = v
        if (v := first(self._RE_CEL_TEMP, out)):  d["cellular/radio/temperature"] = v

        return d
