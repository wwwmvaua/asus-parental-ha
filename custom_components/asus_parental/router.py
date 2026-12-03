"""SSH access to ASUS router parental-control settings (nvram MULTIFILTER_*)."""

from __future__ import annotations

import asyncio
import logging
import shlex
from dataclasses import dataclass, field

import asyncssh

from .const import MODE_ALLOWED, MODE_BLOCKED

_LOGGER = logging.getLogger(__name__)

NVRAM_KEYS = (
    "MULTIFILTER_ALL",
    "MULTIFILTER_ENABLE",
    "MULTIFILTER_MAC",
    "MULTIFILTER_DEVICENAME",
)

# Newer firmware separates list items with ">", some older builds with "&#62".
SEPARATORS = ("&#62", ">")

TIMEOUT = 20


class RouterError(Exception):
    """Raised when the router cannot be reached or returns unexpected data."""


@dataclass
class ChildDevice:
    mac: str
    name: str
    mode: str

    @property
    def blocked(self) -> bool:
        return self.mode == MODE_BLOCKED


@dataclass
class ParentalState:
    enabled_globally: bool
    separator: str
    devices: dict[str, ChildDevice] = field(default_factory=dict)  # key: MAC upper


def _split(raw: str, sep: str) -> list[str]:
    return raw.split(sep) if raw else []


def _detect_separator(*raws: str) -> str:
    for sep in SEPARATORS:
        if any(sep in r for r in raws):
            return sep
    return ">"


class AsusParentalRouter:
    """Reads and changes parental-control state over SSH."""

    def __init__(self, host: str, port: int, username: str, password: str) -> None:
        self._host = host
        self._port = port
        self._username = username
        self._password = password
        self._lock = asyncio.Lock()

    async def _run(self, command: str) -> str:
        try:
            async with asyncio.timeout(TIMEOUT):
                async with asyncssh.connect(
                    self._host,
                    port=self._port,
                    username=self._username,
                    password=self._password,
                    known_hosts=None,  # home LAN router; host key not pinned
                ) as conn:
                    result = await conn.run(command, check=True)
                    return str(result.stdout)
        except (asyncssh.Error, OSError, TimeoutError) as err:
            raise RouterError(f"SSH to {self._host} failed: {err}") from err

    async def read_state(self) -> ParentalState:
        cmd = "; ".join(f'echo "{k}=$(nvram get {k})"' for k in NVRAM_KEYS)
        out = await self._run(cmd)
        values: dict[str, str] = {}
        for line in out.splitlines():
            key, _, val = line.partition("=")
            if key in NVRAM_KEYS:
                values[key] = val.strip()

        macs_raw = values.get("MULTIFILTER_MAC", "")
        names_raw = values.get("MULTIFILTER_DEVICENAME", "")
        modes_raw = values.get("MULTIFILTER_ENABLE", "")
        sep = _detect_separator(macs_raw, names_raw, modes_raw)

        macs = _split(macs_raw, sep)
        names = _split(names_raw, sep)
        modes = _split(modes_raw, sep)

        state = ParentalState(
            enabled_globally=values.get("MULTIFILTER_ALL") == "1", separator=sep
        )
        for i, mac in enumerate(macs):
            mac = mac.strip().upper()
            if not mac:
                continue
            state.devices[mac] = ChildDevice(
                mac=mac,
                name=(names[i] if i < len(names) and names[i] else mac),
                mode=(modes[i] if i < len(modes) and modes[i] else MODE_ALLOWED),
            )
        return state

    async def set_blocked(self, mac: str, blocked: bool) -> None:
        await self.set_many({mac: blocked})

    async def set_many(self, changes: dict[str, bool]) -> None:
        """Block/allow several devices (already in the router's list) in one write."""
        changes = {m.upper(): b for m, b in changes.items()}
        if not changes:
            return
        async with self._lock:
            # Re-read right before writing so we never overwrite fresh changes.
            cmd = 'echo "$(nvram get MULTIFILTER_MAC)"; echo "$(nvram get MULTIFILTER_ENABLE)"'
            out = (await self._run(cmd)).split("\n")
            macs_raw = out[0].strip() if out else ""
            modes_raw = out[1].strip() if len(out) > 1 else ""
            sep = _detect_separator(macs_raw, modes_raw)

            macs = [m.strip().upper() for m in _split(macs_raw, sep)]
            missing = [m for m in changes if m not in macs]
            if missing:
                raise RouterError(
                    f"{', '.join(missing)} not in the router's parental-control list; "
                    "add the device once in the ASUS app first"
                )
            modes = _split(modes_raw, sep)
            modes += [MODE_ALLOWED] * (len(macs) - len(modes))

            for mac, blocked in changes.items():
                modes[macs.index(mac)] = MODE_BLOCKED if blocked else MODE_ALLOWED
            new_modes = sep.join(modes)

            parts = [f"nvram set MULTIFILTER_ENABLE={shlex.quote(new_modes)}"]
            if any(changes.values()):
                parts.append("nvram set MULTIFILTER_ALL=1")
            parts += ["nvram commit", "service restart_firewall"]
            _LOGGER.debug("Applying %s", changes)
            await self._run(" && ".join(parts))
