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
