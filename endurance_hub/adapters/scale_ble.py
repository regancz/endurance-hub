"""BLE smart-scale support: discovery, decoding and one-shot reads.

Two decoders ship here:

* `weight-measurement` — the Bluetooth SIG Weight Measurement characteristic
  (0x2A9D), whose layout is fixed by the spec.
* `mi-scale` — the Xiaomi 0x181B broadcast, implemented from community
  documentation and **not verified against hardware**. It only accepts payloads
  whose length, flags and weight range match, and it stays disabled until you ask
  for it with `endurance scale-read --decoder mi-scale`.
"""

import asyncio
import datetime
import logging
from collections.abc import Callable

_LOGGER = logging.getLogger(__name__)

DECODERS: dict[str, Callable[[dict], dict | None]] = {}

WEIGHT_MEASUREMENT_UUID = "00002a9d-0000-1000-8000-00805f9b34fb"
BODY_COMPOSITION_UUID = "0000181b-0000-1000-8000-00805f9b34fb"

MI_SCALE_LENGTHS = (10, 13)


class BleError(Exception):
    """BLE is unavailable, or a device could not be read."""


def _require_bleak() -> None:
    try:
        import bleak  # noqa: F401
    except ImportError as e:
        raise BleError("缺少 bleak，请安装 endurance-hub[ble]") from e


OPTIONAL_DECODERS: dict[str, Callable[[dict], dict | None]] = {}


def enable_decoder(name: str) -> None:
    """Enable a shipped-but-unverified decoder by name."""
    decoder = OPTIONAL_DECODERS.get(name)
    if decoder is None:
        raise BleError(f"未知解码器: {name}")
    DECODERS[name] = decoder


def register_decoder(name: str):
    """Register a decoder that maps a normalised advertisement to a body-comp record."""

    def wrapper(func):
        DECODERS[name] = func
        return func

    return wrapper


def decode(advertisement: dict, only: str | None = None) -> dict | None:
    """Try the registered decoders; return the first result, tagged with its name."""
    for name, decoder in DECODERS.items():
        if only and name != only:
            continue
        try:
            result = decoder(advertisement)
        except Exception as e:
            _LOGGER.warning("decoder %s failed: %s", name, e)
            continue
        if result:
            return {"decoder": name, **result}
    return None


def decode_weight_measurement(payload: bytes) -> dict | None:
    """Bluetooth SIG Weight Measurement (0x2A9D).

    flags bit0 selects the unit, bit1 a timestamp, bit2 a user id, bit3 BMI and
    height. Weight is a uint16 at 0.005 kg (SI) or 0.01 lb (imperial).
    """
    if len(payload) < 3:
        return None
    flags = payload[0]
    imperial = bool(flags & 0x01)
    raw = int.from_bytes(payload[1:3], "little")
    weight = raw * 0.01 * 0.45359237 if imperial else raw * 0.005
    result = {"weight_kg": round(weight, 3)}

    offset = 3
    if flags & 0x02 and len(payload) >= offset + 7:
        year = int.from_bytes(payload[offset:offset + 2], "little")
        month, day, hour, minute, second = payload[offset + 2:offset + 7]
        try:
            result["measured_at"] = datetime.datetime(year, month, day, hour, minute, second).isoformat()
        except ValueError:
            pass
        offset += 7
    if flags & 0x04 and len(payload) >= offset + 1:
        result["user_id"] = payload[offset]
        offset += 1
    if flags & 0x08 and len(payload) >= offset + 4:
        result["bmi"] = round(int.from_bytes(payload[offset:offset + 2], "little") * 0.1, 1)
        result["height_m"] = round(int.from_bytes(payload[offset + 2:offset + 4], "little") * 0.001, 3)
    return result


def decode_mi_scale(payload: bytes) -> dict | None:
    """Xiaomi 0x181B broadcast, community-documented layout.

    v1 uses a 10-byte payload with the weight at bytes 1-2, v2 a 13-byte payload
    with the weight at bytes 11-12 and impedance at bytes 9-10. Both store the
    weight as uint16 / 200 in kilograms unless the jin or pound flag is set.
    """
    if len(payload) not in MI_SCALE_LENGTHS:
        return None
    flags = payload[0]
    if flags & 0x01 or flags & 0x02:
        return None  # jin or pound units are not supported

    if len(payload) == 10:
        weight_raw = int.from_bytes(payload[1:3], "little")
        impedance_raw = None
    else:
        weight_raw = int.from_bytes(payload[11:13], "little")
        impedance_raw = int.from_bytes(payload[9:11], "little")

    weight = weight_raw / 200
    if not 20 <= weight <= 300:
        return None

    result = {"weight_kg": round(weight, 3)}
    if impedance_raw:
        result["impedance_ohm"] = impedance_raw
    if flags & 0x20:
        result["stabilised"] = True
    return result


def _mi_scale_decoder(advertisement: dict) -> dict | None:
    for uuid, hex_payload in (advertisement.get("service_data") or {}).items():
        if uuid.lower().startswith(BODY_COMPOSITION_UUID[:8]):
            return decode_mi_scale(bytes.fromhex(hex_payload))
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
    return [_normalise(address, device, adv) for address, (device, adv) in (found or {}).items()]


async def _read_characteristic(address: str, timeout: float) -> bytes:
    from bleak import BleakClient

    async with BleakClient(address, timeout=timeout) as client:
        if not client.is_connected:
            raise BleError(f"无法连接 {address}")
        try:
            return bytes(await client.read_gatt_char(WEIGHT_MEASUREMENT_UUID))
        except Exception as e:
            raise BleError(f"{address} 未提供体重特征值 0x2A9D: {e}") from e


def scan(timeout: float = 10.0) -> list[dict]:
    """Scan for nearby BLE devices and return their advertisements."""
    _require_bleak()
    try:
        return asyncio.run(_discover(timeout))
    except BleError:
        raise
    except Exception as e:
        raise BleError(f"蓝牙扫描失败: {e}") from e


def read_weight(address: str, timeout: float = 15.0, decoder: str | None = None) -> dict:
    """Read one weight from a scale.

    Tries the SIG 0x2A9D characteristic first, then falls back to decoding the
    device's advertisement with the registered decoders.
    """
    _require_bleak()

    if decoder is None:
        try:
            payload = asyncio.run(_read_characteristic(address, timeout))
        except BleError as e:
            _LOGGER.info("characteristic read unavailable: %s", e)
        else:
            reading = decode_weight_measurement(payload)
            if reading:
                return {"decoder": "weight-measurement", **reading}

    if decoder:
        enable_decoder(decoder)

    try:
        devices = asyncio.run(_discover(timeout))
    except Exception as e:
        raise BleError(f"蓝牙扫描失败: {e}") from e

    match = next((device for device in devices if device["address"].lower() == address.lower()), None)
    if match is None:
        raise BleError(f"扫描未发现 {address}")
    reading = decode(match, only=decoder)
    if reading is None:
        raise BleError(f"{address} 的广播无法解码（可用解码器: {', '.join(sorted(DECODERS)) or '无'}）")
    return reading


OPTIONAL_DECODERS["mi-scale"] = _mi_scale_decoder
