"""Base driver: SSH shell con Cisco IOS-XE + helper di parsing.

Ogni driver concreto definisce:
  - COMMANDS: list[str] di `show ...` da eseguire ogni ciclo
  - parse(output: str) -> dict[str, str]: mappa topic_suffix -> valore
"""
from __future__ import annotations
import re
import time
import paramiko


_PROMPT_RE = re.compile(rb"[\w.-]+[>#]\s*$")


class CiscoDriver:
    """Base class. Subclass override COMMANDS + parse()."""

    COMMANDS: list[str] = []

    def __init__(self, host: str, user: str, password: str):
        self.host = host
        self.user = user
        self.password = password
        self._client: paramiko.SSHClient | None = None
        self._chan = None

    def open(self) -> None:
        if self._client is not None:
            return
        c = paramiko.SSHClient()
        c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        c.connect(
            self.host, port=22, username=self.user, password=self.password,
            look_for_keys=False, allow_agent=False, timeout=15,
            disabled_algorithms={"keys": ["rsa-sha2-256", "rsa-sha2-512"]},
        )
        chan = c.invoke_shell()
        chan.settimeout(20)
        chan.send("terminal length 0\n")
        _read_until_prompt(chan)
        self._client = c
        self._chan = chan

    def close(self) -> None:
        try:
            if self._client is not None:
                self._client.close()
        finally:
            self._client = None
            self._chan = None

    def run(self, cmd: str, timeout: int = 30) -> str:
        """Esegue un singolo `show ...` sulla shell aperta e ritorna stdout."""
        if self._chan is None:
            raise RuntimeError("driver not opened")
        self._chan.send(cmd + "\n")
        return _read_until_prompt(self._chan, timeout=timeout)

    def collect(self) -> str:
        """Concatena l'output di tutti i COMMANDS."""
        return "\n".join(self.run(c) for c in self.COMMANDS)

    def poll(self) -> dict[str, str]:
        """Apre la SSH, esegue COMMANDS, parsa, chiude. Ritorna dict topic→valore."""
        try:
            self.open()
            out = self.collect()
            return self.parse(out)
        finally:
            self.close()

    # Subclass override
    def parse(self, output: str) -> dict[str, str]:
        raise NotImplementedError


def _read_until_prompt(chan, timeout: int = 15) -> str:
    buf = b""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if chan.recv_ready():
            buf += chan.recv(65536)
            if _PROMPT_RE.search(buf[-128:]):
                break
        else:
            time.sleep(0.1)
    return buf.decode("utf-8", errors="replace")


# --- shared regex / parsing helpers ---

def first(regex: re.Pattern, text: str, group: int = 1) -> str | None:
    m = regex.search(text)
    return m.group(group).strip() if m else None


def first_int(regex: re.Pattern, text: str) -> int | None:
    s = first(regex, text)
    if s is None:
        return None
    try:
        return int(s)
    except ValueError:
        return None
