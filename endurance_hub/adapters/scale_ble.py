"""BLE smart-scale support: discovery and payload capture.

Turning a broadcast into a weight needs a decoder that matches the exact scale
model, and a wrong guess would silently write bad data. So this module ships
discovery plus a decoder registry, and enables **no** decoder by default: an
unverified decoder can never put weights into the store. Capture a payload with
`endurance scale-scan`, then register a decoder for that model.
"""

import asyncio
import logging
from collections.abc import Callable

_LOGGER = logging.getLogger(__name__)

DECODERS: dict[str, Callable[[dict], dict | None]] = {}


class BleError(Exception):
    """BLE is unavailable or the scan failed."""


def register_decoder(name: str):
    """Register a decoder that maps a normalised advertisement to a body-comp record."""

    def wrapper(func):
        DECODERS[name] = func
        return func

    return wrapper


def decode(advertisement: dict) -> dict | None:
    """Try every registered decoder; return the first result, tagged with its name."""
    for name, decoder in DECODERS.items():
        try:
            result = decoder(advertisement)
        except Exception as e:
            _LOGGER.warning("decoder %s failed: %s", name, e)
            continue
        if result:
            return {"decoder": name, **result}
    return None


def _normalise(address: str, device, advertisement) -> dict:
    manufacturer = getattr(advertisement, "manufacturer_data", None) or {}
    service_data = getattr(advertisement, "service_data", None) or {}
    return {
        "address": address,
        "name": getattr(advertisement, "local_name", None) or getattr(device, "name", None),
        "rssi": getattr(advertisement, "rssi", None),
        "service_uuids": sorted(getattr(advertisement, "service_uuids", None) or []),
        "manufacturer_data": {f"0x{cid:04x}": data.hex() for cid, data in manufacturer.items()},
        "service_data": {uuid: data.hex() for uuid, data in service_data.items()},
    }


async def _discover(timeout: float) -> list[dict]:
    from bleak import BleakScanner

    found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    devices = []
    for address, (device, advertisement) in (found or {}).items():
        devices.append(_normalise(address, device, advertisement))
    return devices


def scan(timeout: float = 10.0) -> list[dict]:
    """Scan for nearby BLE devices and return their advertisements."""
    try:
        import bleak  # noqa: F401
    except ImportError as e:
        raise BleError("缺少 bleak，请安装 endurance-hub[ble]") from e
    try:
        return asyncio.run(_discover(timeout))
    except BleError:
        raise
    except Exception as e:
        raise BleError(f"蓝牙扫描失败: {e}") from e
