"""BLE smart-scale support: discovery, decoding and one-shot reads.

Three decoders ship here:

* `weight-measurement` — the Bluetooth SIG Weight Measurement characteristic
  (0x2A9D), whose layout is fixed by the spec.
* `mi-scale-v2` — Xiaomi Mi Body Composition Scale 2: a 13-byte frame in 0x181B
  service data.
* `mi-scale-legacy` — Xiaomi Mi Smart Scale (XMTZC04HM): a 10-byte frame in
  0x181D service data.

The two Xiaomi layouts follow the reverse-engineering in
KristianP26/ble-scale-sync and are checked against its captured and
characterisation frames. They stay disabled until you ask for them with
`endurance scale-read --decoder mi-scale-v2` (or `mi-scale-legacy`, or
`mi-scale` for both).
"""

import asyncio
import datetime
import logging
from collections.abc import Callable

_LOGGER = logging.getLogger(__name__)

DECODERS: dict[str, Callable[[dict], dict | None]] = {}

WEIGHT_MEASUREMENT_UUID = "00002a9d-0000-1000-8000-00805f9b34fb"
BODY_COMPOSITION_UUID = "0000181b-0000-1000-8000-00805f9b34fb"
WEIGHT_SCALE_UUID = "0000181d-0000-1000-8000-00805f9b34fb"

KG_PER_LB = 0.45359237
KG_PER_JIN = 0.5
MIN_WEIGHT_KG = 10.0
MAX_WEIGHT_KG = 300.0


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


def _weight_from_raw(raw: int, pounds: bool, jin: bool) -> float:
    if pounds:
        return raw / 100 * KG_PER_LB
    if jin:
        return raw / 100 * KG_PER_JIN
    return raw / 200


def decode_mi_scale_v2(payload: bytes) -> dict | None:
    """Xiaomi Mi Body Composition Scale 2: 13-byte frame in 0x181B service data.

    [0] bit0 = pounds. [1] bit1 = impedance present, bit5 = stable, bit6 = jin,
    bit7 = load removed. [9-10] impedance, [11-12] weight, both uint16 LE.
    """
    if len(payload) != 13:
        return None
    control0, control1 = payload[0], payload[1]
    if control1 & 0x80:
        return None  # nothing is on the scale
    weight = _weight_from_raw(
        int.from_bytes(payload[11:13], "little"),
        pounds=bool(control0 & 0x01),
        jin=bool(control1 & 0x40),
    )
    if not MIN_WEIGHT_KG < weight <= MAX_WEIGHT_KG:
        return None
    if not control1 & 0x20:
        return None  # still settling

    result = {"weight_kg": round(weight, 3), "stabilised": True}
    if control1 & 0x02:
        impedance = int.from_bytes(payload[9:11], "little")
        if impedance:
            result["impedance_ohm"] = impedance
    return result


def decode_mi_scale_legacy(payload: bytes) -> dict | None:
    """Xiaomi Mi Smart Scale (XMTZC04HM): 10-byte frame in 0x181D service data.

    [0] bit0 = pounds, bit4 = jin, bit5 = stable, bit7 = load removed.
    [1-2] weight, uint16 LE. No impedance.
    """
    if len(payload) != 10:
        return None
    flags = payload[0]
    if not flags & 0x20 or flags & 0x80:
        return None
    raw = int.from_bytes(payload[1:3], "little")
    if raw == 0:
        return None
    weight = _weight_from_raw(raw, pounds=bool(flags & 0x01), jin=bool(flags & 0x10))
    if not MIN_WEIGHT_KG < weight <= MAX_WEIGHT_KG:
        return None
    return {"weight_kg": round(weight, 3), "stabilised": True}


def _uuid_matches(advertised: str, uuid: str) -> bool:
    """Accept full, dashed and short ('181b') forms of a 128-bit UUID."""
    candidate = advertised.lower().replace("-", "")
    target = uuid.lower().replace("-", "")
    return candidate in (target, target[:8], target[4:8])


def _service_payload(advertisement: dict, uuid: str) -> bytes | None:
    for advertised, hex_payload in (advertisement.get("service_data") or {}).items():
        if _uuid_matches(advertised, uuid):
            try:
                return bytes.fromhex(hex_payload)
            except ValueError:
                return None
    return None


def _mi_scale_v2_decoder(advertisement: dict) -> dict | None:
    payload = _service_payload(advertisement, BODY_COMPOSITION_UUID)
    return decode_mi_scale_v2(payload) if payload else None


def _mi_scale_legacy_decoder(advertisement: dict) -> dict | None:
    payload = _service_payload(advertisement, WEIGHT_SCALE_UUID)
    return decode_mi_scale_legacy(payload) if payload else None


def _mi_scale_decoder(advertisement: dict) -> dict | None:
    return _mi_scale_v2_decoder(advertisement) or _mi_scale_legacy_decoder(advertisement)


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
    elif not DECODERS:
        raise BleError(
            "没有可用的广播解码器：先用 endurance scale-scan 确认型号，"
            "再带 --decoder 重试（例如 mi-scale-v2）"
        )

    # A scale keeps advertising while you stand on it, so take the last frame
    # and retry while it is still settling.
    attempt_timeout = max(2.0, min(timeout, 6.0))
    last_error = f"扫描未发现 {address}"
    for _ in range(3):
        try:
            devices = asyncio.run(_discover(attempt_timeout))
        except Exception as e:
            raise BleError(f"蓝牙扫描失败: {e}") from e

        match = next((device for device in devices if device["address"].lower() == address.lower()), None)
        if match is None:
            continue
        reading = decode(match, only=decoder)
        if reading is None:
            last_error = f"{address} 的广播无法解码（可用解码器: {', '.join(sorted(DECODERS)) or '无'}）"
            continue
        if reading.get("stabilised") is False:
            last_error = "读数尚未稳定，请站稳后重试"
            continue
        return reading

    raise BleError(last_error)


OPTIONAL_DECODERS["mi-scale"] = _mi_scale_decoder
OPTIONAL_DECODERS["mi-scale-v2"] = _mi_scale_v2_decoder
OPTIONAL_DECODERS["mi-scale-legacy"] = _mi_scale_legacy_decoder
