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


# Frames and expected values from KristianP26/ble-scale-sync, which reverse
# engineered both Xiaomi layouts.
V2_STABLE_75KG = "0220ea0701010c00000000983a"
V2_STABLE_75KG_IMPEDANCE = "0222ea0701010c0000f401983a"
V2_POUNDS = "0322ea0701010c0000f4019740"
V2_JIN = "0262ea0701010c0000f401b036"
V2_UNSTABLE = "0200ea0701010c00000000343a"
V2_LOAD_REMOVED = "02a6b207010402371b4a02684c"
V1_POUNDS = "238e4eea070818103913"
V1_90KG = "226e46ea070818103913"


def test_mi_scale_v2_layout():
    assert scale_ble.decode_mi_scale_v2(bytes.fromhex(V2_STABLE_75KG)) == {
        "weight_kg": 75.0,
        "stabilised": True,
    }
    assert scale_ble.decode_mi_scale_v2(bytes.fromhex(V2_STABLE_75KG_IMPEDANCE)) == {
        "weight_kg": 75.0,
        "stabilised": True,
        "impedance_ohm": 500,
    }
    assert scale_ble.decode_mi_scale_v2(bytes.fromhex(V2_POUNDS))["weight_kg"] == pytest.approx(75.0, abs=0.01)
    assert scale_ble.decode_mi_scale_v2(bytes.fromhex(V2_JIN))["weight_kg"] == 70.0


def test_mi_scale_v2_rejects_unusable_frames():
    assert scale_ble.decode_mi_scale_v2(bytes.fromhex(V2_UNSTABLE)) is None, "still settling"
    assert scale_ble.decode_mi_scale_v2(bytes.fromhex(V2_LOAD_REMOVED)) is None, "nobody on the scale"
    assert scale_ble.decode_mi_scale_v2(bytes.fromhex("0220ea0701010c000000000000")) is None, "too light"
    assert scale_ble.decode_mi_scale_v2(b"\x02\x20") is None, "wrong length"


def test_mi_scale_legacy_layout():
    assert scale_ble.decode_mi_scale_legacy(bytes.fromhex(V1_90KG)) == {
        "weight_kg": 90.15,
        "stabilised": True,
    }
    assert scale_ble.decode_mi_scale_legacy(bytes.fromhex(V1_POUNDS))["weight_kg"] == pytest.approx(91.2, abs=0.05)
    assert scale_ble.decode_mi_scale_legacy(bytes.fromhex("32604eea070818103913"))["weight_kg"] == pytest.approx(
        100.3, abs=0.05
    )


def test_mi_scale_legacy_rejects_unusable_frames():
    assert scale_ble.decode_mi_scale_legacy(bytes.fromhex("036e46ea070818103913")) is None, "unstable"
    assert scale_ble.decode_mi_scale_legacy(bytes.fromhex("a36e46ea070818103913")) is None, "load removed"
    assert scale_ble.decode_mi_scale_legacy(bytes.fromhex("220000ea070818103913")) is None, "zero weight"
    assert scale_ble.decode_mi_scale_legacy(bytes.fromhex(V1_90KG + "00")) is None, "wrong length"


def test_service_uuids_match_in_short_and_full_forms():
    assert scale_ble._uuid_matches("181b", scale_ble.BODY_COMPOSITION_UUID)
    assert scale_ble._uuid_matches("0000181b-0000-1000-8000-00805f9b34fb", scale_ble.BODY_COMPOSITION_UUID)
    assert scale_ble._uuid_matches("0000181b00001000800000805f9b34fb", scale_ble.BODY_COMPOSITION_UUID)
    assert not scale_ble._uuid_matches("181d", scale_ble.BODY_COMPOSITION_UUID)


def test_mi_scale_decoders_are_opt_in():
    assert set(scale_ble.DECODERS) == set()
    with pytest.raises(scale_ble.BleError):
        scale_ble.enable_decoder("nope")

    scale_ble.enable_decoder("mi-scale")
    try:
        v2 = {"service_data": {scale_ble.BODY_COMPOSITION_UUID: V2_STABLE_75KG}}
        v1 = {"service_data": {scale_ble.WEIGHT_SCALE_UUID: V1_90KG}}
        assert scale_ble.decode(v2)["weight_kg"] == 75.0
        assert scale_ble.decode(v1)["weight_kg"] == 90.15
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
                "service_data": {scale_ble.BODY_COMPOSITION_UUID: V2_STABLE_75KG},
            }
        ]

    monkeypatch.setattr(scale_ble, "_read_characteristic", no_characteristic)
    monkeypatch.setattr(scale_ble, "_discover", fake_discover)

    reading = scale_ble.read_weight("aa:bb", decoder="mi-scale-v2")
    assert reading == {"decoder": "mi-scale-v2", "weight_kg": 75.0, "stabilised": True}
    scale_ble.DECODERS.pop("mi-scale-v2", None)


def test_read_weight_retries_while_the_reading_settles(monkeypatch):
    monkeypatch.setattr(scale_ble, "_require_bleak", lambda: None)

    async def no_characteristic(address, timeout):
        raise scale_ble.BleError("no 0x2A9D")

    frames = [V2_UNSTABLE, V2_STABLE_75KG]
    scans = []

    async def fake_discover(timeout):
        scans.append(timeout)
        return [
            {
                "address": "AA:BB",
                "service_data": {scale_ble.BODY_COMPOSITION_UUID: frames[min(len(scans) - 1, len(frames) - 1)]},
            }
        ]

    monkeypatch.setattr(scale_ble, "_read_characteristic", no_characteristic)
    monkeypatch.setattr(scale_ble, "_discover", fake_discover)

    reading = scale_ble.read_weight("AA:BB", decoder="mi-scale-v2", timeout=6.0)

    assert reading["weight_kg"] == 75.0
    assert len(scans) == 2, "an unstable frame must be retried"
    scale_ble.DECODERS.pop("mi-scale-v2", None)


def test_read_weight_fails_fast_without_a_decoder(monkeypatch):
    monkeypatch.setattr(scale_ble, "_require_bleak", lambda: None)
    scans = []

    async def no_characteristic(address, timeout):
        raise scale_ble.BleError("no 0x2A9D")

    async def fake_discover(timeout):
        scans.append(timeout)
        return []

    monkeypatch.setattr(scale_ble, "_read_characteristic", no_characteristic)
    monkeypatch.setattr(scale_ble, "_discover", fake_discover)

    with pytest.raises(scale_ble.BleError) as excinfo:
        scale_ble.read_weight("AA:BB")

    assert "解码器" in str(excinfo.value)
    assert scans == [], "nothing can be decoded, so scanning is pointless"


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
