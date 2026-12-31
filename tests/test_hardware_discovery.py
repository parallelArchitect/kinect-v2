import json
from unittest.mock import patch

import pytest

from kinecttrace.discovery import (
    DiscoveryError,
    decode_name,
    parse_advertisement,
    resolve_configuration,
    save_configuration,
    select_device,
)


def test_advertisement_name():
    assert decode_name("02010608095335572d414243") == "S5W-ABC"


def test_advertisement_parsing():
    device = parse_advertisement(
        "ADV ms=100 addr=02:11:22:33:44:55 type=0 "
        "rssi=-50 name_hex= raw=02010608095335572d414243"
    )
    assert device.name == "S5W-ABC"
    assert device.address == "02:11:22:33:44:55"
    assert device.rssi == -50


@pytest.mark.parametrize("line", ["", "ADV incomplete", "SCAN_END"])
def test_invalid_advertisement(line):
    assert parse_advertisement(line) is None


def test_missing_device():
    with pytest.raises(DiscoveryError):
        select_device([], "Vibeat device")


def test_multiple_devices():
    with patch("builtins.input", return_value="2"):
        assert select_device(["Device A", "Device B"], "device") == "Device B"


def test_cancelled_selection():
    with patch("builtins.input", return_value="n"):
        with pytest.raises(DiscoveryError):
            select_device(["Device A"], "device")


def test_configuration(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    path = save_configuration("/dev/null", "02:11:22:33:44:55")

    assert json.loads(path.read_text())["schema"] == 1
    assert resolve_configuration() == (
        "/dev/null", "02:11:22:33:44:55"
    )


def test_missing_configuration(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))

    with pytest.raises(DiscoveryError, match="Hardware setup required"):
        resolve_configuration()


def test_explicit_override():
    assert resolve_configuration(
        serial="/dev/null",
        address="02:AA:BB:CC:DD:EE",
    ) == ("/dev/null", "02:aa:bb:cc:dd:ee")


def test_invalid_address():
    with pytest.raises(DiscoveryError):
        resolve_configuration(serial="/dev/null", address="invalid")


def test_missing_serial():
    with pytest.raises(DiscoveryError):
        resolve_configuration(
            serial="/nonexistent/serial",
            address="02:11:22:33:44:55",
        )
