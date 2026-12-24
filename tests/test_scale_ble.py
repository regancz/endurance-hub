import pytest

from endurance_hub.adapters import scale_ble


class FakeAdvertisement:
    def __init__(self, local_name=None, rssi=-60, service_uuids=(), manufacturer_data=None, service_data=None):
        self.local_name = local_name
        self.rssi = rssi
        self.service_uuids = list(service_uuids)
        self.manufacturer_data = manufacturer_data or {}
        self.service_data = service_data or {}


class FakeDevice:
    def __init__(self, name=None):
        self.name = name


def test_normalise_dumps_payloads_as_hex():
    advertisement = FakeAdvertisement(
        local_name="MI SCALE",
        service_uuids=["0000181b-0000-1000-8000-00805f9b34fb"],
        manufacturer_data={0x0157: b"\x01\x02"},
        service_data={"0000181d-0000-1000-8000-00805f9b34fb": b"\xaa"},
    )

    result = scale_ble._normalise("AA:BB", FakeDevice("fallback"), advertisement)

    assert result["address"] == "AA:BB"
    assert result["name"] == "MI SCALE"
    assert result["rssi"] == -60
    assert result["manufacturer_data"] == {"0x0157": "0102"}
    assert result["service_data"] == {"0000181d-0000-1000-8000-00805f9b34fb": "aa"}


def test_normalise_falls_back_to_device_name_and_empty_payloads():
    result = scale_ble._normalise("AA:BB", FakeDevice("device name"), FakeAdvertisement())
    assert result["name"] == "device name"
    assert result["manufacturer_data"] == {}
    assert result["service_data"] == {}
    assert result["service_uuids"] == []


def test_no_decoder_is_enabled_by_default():
    assert scale_ble.DECODERS == {}
    assert scale_ble.decode({"address": "AA:BB"}) is None


def test_registered_decoder_is_used_and_tagged():
    @scale_ble.register_decoder("test-scale")
    def decoder(advertisement):
        return {"weight_kg": 71.2}

    try:
        assert scale_ble.decode({"address": "AA:BB"}) == {
            "decoder": "test-scale",
            "weight_kg": 71.2,
        }
    finally:
        scale_ble.DECODERS.pop("test-scale")


def test_failing_decoder_is_skipped():
    @scale_ble.register_decoder("broken")
    def broken(advertisement):
        raise ValueError("bad payload")

    @scale_ble.register_decoder("working")
    def working(advertisement):
        return {"weight_kg": 70.0}

    try:
        assert scale_ble.decode({})["decoder"] == "working"
    finally:
        scale_ble.DECODERS.pop("broken")
        scale_ble.DECODERS.pop("working")


def test_scan_without_bleak_raises(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "bleak":
            raise ImportError("no bleak")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(scale_ble.BleError):
        scale_ble.scan(timeout=0.1)


# ---------- decoders ----------


def test_sig_weight_measurement_units():
    assert scale_ble.decode_weight_measurement(bytes([0x00, 0x90, 0x57])) == {"weight_kg": 112.08}
    assert scale_ble.decode_weight_measurement(bytes([0x01, 0x58, 0x1B]))["weight_kg"] == 31.751
    assert scale_ble.decode_weight_measurement(b"\x00") is None


def test_sig_weight_measurement_optional_fields():
    payload = (
        bytes([0x0E])
        + (22416).to_bytes(2, "little")
        + (2026).to_bytes(2, "little")
        + bytes([12, 24, 8, 30, 0])
        + bytes([7])
        + (221).to_bytes(2, "little")
        + (1780).to_bytes(2, "little")
    )

    result = scale_ble.decode_weight_measurement(payload)

    assert result["measured_at"].startswith("2026-12-24T08:30")
    assert result["user_id"] == 7
    assert result["bmi"] == 22.1
    assert result["height_m"] == 1.78


def test_sig_weight_measurement_ignores_invalid_timestamp():
    payload = bytes([0x02, 0x90, 0x57]) + (2026).to_bytes(2, "little") + bytes([13, 40, 8, 30, 0])
    result = scale_ble.decode_weight_measurement(payload)
    assert "measured_at" not in result
    assert result["weight_kg"] == 112.08


def test_mi_scale_layouts_and_rejections():
    v1 = bytes([0x00, 0x90, 0x57] + [0] * 7)
    v2 = bytes([0x20] + [0] * 8 + [0x50, 0x01, 0x90, 0x57])

    assert scale_ble.decode_mi_scale(v1) == {"weight_kg": 112.08}
    assert scale_ble.decode_mi_scale(v2) == {
        "weight_kg": 112.08,
        "impedance_ohm": 336,
        "stabilised": True,
    }
    assert scale_ble.decode_mi_scale(bytes([0x02, 0x90, 0x57] + [0] * 7)) is None, "jin unit"
    assert scale_ble.decode_mi_scale(bytes([0x00, 0x00, 0x00] + [0] * 7)) is None, "out of range"
    assert scale_ble.decode_mi_scale(bytes([0x00] * 5)) is None, "unknown length"


def test_mi_scale_is_opt_in():
    assert "mi-scale" not in scale_ble.DECODERS
    with pytest.raises(scale_ble.BleError):
        scale_ble.enable_decoder("nope")

    scale_ble.enable_decoder("mi-scale")
    try:
        advertisement = {"service_data": {scale_ble.BODY_COMPOSITION_UUID: "00905700000000000000"}}
        assert scale_ble.decode(advertisement) == {"decoder": "mi-scale", "weight_kg": 112.08}
    finally:
        scale_ble.DECODERS.pop("mi-scale")


# ---------- read_weight ----------


def test_read_weight_prefers_the_sig_characteristic(monkeypatch):
    monkeypatch.setattr(scale_ble, "_require_bleak", lambda: None)

    async def fake_read(address, timeout):
        return bytes([0x00, 0x90, 0x57])

    monkeypatch.setattr(scale_ble, "_read_characteristic", fake_read)

    assert scale_ble.read_weight("AA:BB") == {"decoder": "weight-measurement", "weight_kg": 112.08}


def test_read_weight_falls_back_to_the_advertisement(monkeypatch):
    monkeypatch.setattr(scale_ble, "_require_bleak", lambda: None)

    async def no_characteristic(address, timeout):
        raise scale_ble.BleError("no 0x2A9D")

    async def fake_discover(timeout):
        return [
            {
                "address": "AA:BB",
                "service_data": {scale_ble.BODY_COMPOSITION_UUID: "00905700000000000000"},
            }
        ]

    monkeypatch.setattr(scale_ble, "_read_characteristic", no_characteristic)
    monkeypatch.setattr(scale_ble, "_discover", fake_discover)

    reading = scale_ble.read_weight("aa:bb", decoder="mi-scale")
    assert reading == {"decoder": "mi-scale", "weight_kg": 112.08}
    scale_ble.DECODERS.pop("mi-scale", None)


def test_read_weight_reports_missing_device_and_decoder(monkeypatch):
    monkeypatch.setattr(scale_ble, "_require_bleak", lambda: None)

    async def no_characteristic(address, timeout):
        raise scale_ble.BleError("no 0x2A9D")

    async def empty(timeout):
        return []

    monkeypatch.setattr(scale_ble, "_read_characteristic", no_characteristic)
    monkeypatch.setattr(scale_ble, "_discover", empty)

    with pytest.raises(scale_ble.BleError):
        scale_ble.read_weight("AA:BB")
    with pytest.raises(scale_ble.BleError):
        scale_ble.read_weight("AA:BB", decoder="nope")
