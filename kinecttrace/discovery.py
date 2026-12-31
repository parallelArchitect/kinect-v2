"""Portable ESP32 and Vibeat hardware discovery."""

from dataclasses import dataclass
from pathlib import Path
import re
import time


class DiscoveryError(RuntimeError):
    pass


@dataclass(frozen=True)
class BLEDevice:
    address: str
    name: str
    rssi: int


def serial_interfaces():
    """Enumerate serial interfaces without machine-specific defaults."""
    try:
        from serial.tools import list_ports
    except ImportError as exc:
        raise DiscoveryError(
            "Discovery requires PySerial: pip install pyserial==3.5"
        ) from exc

    stable = {
        p.resolve(): str(p)
        for p in sorted(Path("/dev/serial/by-id").glob("*"))
    }

    return tuple(sorted({
        stable.get(Path(port.device).resolve(), port.device)
        for port in list_ports.comports()
        if port.vid is not None
    }))


def decode_name(payload):
    """Decode BLE advertising local-name fields."""
    data = bytes.fromhex(payload)
    offset = 0

    while offset < len(data):
        length = data[offset]
        if length == 0:
            break

        end = offset + length + 1
        if end > len(data):
            break

        if data[offset + 1] in (0x08, 0x09):
            return data[offset + 2:end].decode("utf-8", errors="replace")

        offset = end

    return ""


def parse_advertisement(line):
    """Extract a device from a complete firmware advertisement."""
    match = re.fullmatch(
        r"ADV ms=\d+ addr=([0-9a-fA-F:]{17}) "
        r"type=\d+ rssi=(-?\d+) "
        r"name_hex=([0-9a-fA-F]*) raw=([0-9a-fA-F]*)",
        line.strip(),
    )

    if not match:
        return None

    address, rssi, name_hex, payload = match.groups()

    if not re.fullmatch(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", address):
        return None

    try:
        name = (
            bytes.fromhex(name_hex).decode("utf-8", errors="replace")
            if name_hex else decode_name(payload)
        )
    except ValueError:
        return None

    return BLEDevice(address.lower(), name, int(rssi))


def discover_vibeat(port):
    """Verify ESP32 protocol and perform a bounded BLE scan."""
    try:
        import serial
    except ImportError as exc:
        raise DiscoveryError("PySerial is required for discovery") from exc

    devices = {}

    with serial.Serial(
        port, 115200, timeout=0.2,
        write_timeout=2, exclusive=True
    ) as connection:

        connection.dtr = False
        connection.rts = False
        buffer = bytearray()

        def lines_until(seconds):
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                buffer.extend(connection.read(4096))
                if len(buffer) > 65536:
                    raise DiscoveryError("Invalid firmware response")

                while b"\n" in buffer:
                    line, _, remaining = buffer.partition(b"\n")
                    buffer[:] = remaining
                    yield line.decode("ascii", errors="replace").strip()

        print("Checking ESP32 firmware readiness...", flush=True)

        def handshake_lines():
            yield from lines_until(5)
            print("No handshake received. Press ESP32 EN/RESET.", flush=True)
            yield from lines_until(15)

        for line in handshake_lines():
            if line.startswith("S5W_GATT_READY"):
                if "commands=SCAN,CONNECT_address" not in line:
                    raise DiscoveryError("Unsupported firmware protocol")
                break
        else:
            raise DiscoveryError("ESP32 firmware handshake timed out")

        print("ESP32 firmware: PASS", flush=True)
        print("Scanning for Vibeat devices (12 seconds)...", flush=True)

        connection.write(b"SCAN\n")
        connection.flush()
        started = False

        for line in lines_until(20):
            if line.startswith("SCAN_START"):
                started = True
            elif line == "SCAN_END" and started:
                break
            elif line.startswith("ERROR"):
                raise DiscoveryError(line)
            elif started:
                device = parse_advertisement(line)
                if device and device.name.upper().startswith("S5W-"):
                    devices[device.address] = device
        else:
            raise DiscoveryError("BLE scan did not complete")

    return tuple(sorted(devices.values(), key=lambda d: d.address))


def configuration_path():
    import os

    root = Path(os.environ.get("XDG_CONFIG_HOME") or
                Path.home() / ".config")
    return root / "kinecttrace" / "hardware.json"


def select_device(items, label):
    if not items:
        raise DiscoveryError(f"No {label} detected")

    print(f"\nAvailable {label}s")
    print("-" * 48)

    for index, item in enumerate(items, 1):
        if isinstance(item, BLEDevice):
            print(f"  [{index}] {item.name}")
            print(f"      Signal: {item.rssi} dBm")
        else:
            print(f"  [{index}] {item}")

    print("-" * 48)

    if label == "Vibeat device" and len(items) > 1:
        print("If unsure, switch off other Vibeat devices and repeat setup.")

    if len(items) == 1:
        if input(f"Use this {label}? [y/N]: ").strip().lower() == "y":
            return items[0]
        raise DiscoveryError("Selection cancelled")

    try:
        choice = int(input(f"Select {label}: "))
        if 1 <= choice <= len(items):
            return items[choice - 1]
    except ValueError:
        pass

    raise DiscoveryError("Invalid selection")


def save_configuration(port, address):
    import json
    import os
    import tempfile

    path = configuration_path()
    path.parent.mkdir(parents=True, exist_ok=True)

    fd, temporary = tempfile.mkstemp(dir=path.parent)

    try:
        with os.fdopen(fd, "w") as stream:
            json.dump({
                "schema": 1,
                "serial": port,
                "s5w_address": address,
            }, stream, indent=2)
            stream.write("\n")

        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)

    return path


def main(argv=None):
    import argparse
    import sys

    parser = argparse.ArgumentParser(
        prog="kinecttrace discover",
        description="One-time ESP32 and Vibeat hardware setup.",
        epilog=(
            "Hardware configuration is saved locally. "
            "Repeat setup only when hardware changes. "
            "For normal recording, use: kinecttrace record --duration 30"
        ),
    )
    parser.add_argument("--serial", help="Explicit ESP32 serial interface")
    args = parser.parse_args(argv)

    try:
        print("KINECTTRACE | ONE-TIME HARDWARE SETUP")
        print("Repeat only when hardware changes or configuration becomes invalid.")

        port = args.serial or select_device(
            serial_interfaces(), "serial interface"
        )

        devices = discover_vibeat(port)
        device = select_device(devices, "Vibeat device")

        path = save_configuration(port, device.address)

        print(f"  ESP32: {port}")
        print(f"  Vibeat: {device.name}")
        print(f"  Configuration: {path}")
        print("HARDWARE CONFIGURATION: PASS")
        return 0

    except (RuntimeError, OSError, EOFError, KeyboardInterrupt) as exc:
        print(f"HARDWARE DISCOVERY FAILED: {exc}", file=sys.stderr)
        return 2


def resolve_configuration(*, serial=None, address=None):
    """Resolve explicit overrides or previously confirmed hardware."""
    import json
    import os

    if serial is None or address is None:
        path = configuration_path()

        try:
            config = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise DiscoveryError(
                "Hardware setup required. Run: kinecttrace discover"
            ) from exc
        except (OSError, ValueError) as exc:
            raise DiscoveryError(
                "Invalid hardware configuration. Run: kinecttrace discover"
            ) from exc

        if not isinstance(config, dict) or config.get("schema") != 1:
            raise DiscoveryError(
                "Unsupported configuration. Run: kinecttrace discover"
            )

        if serial is None:
            serial = config.get("serial")
        if address is None:
            address = config.get("s5w_address")

    if not isinstance(serial, str) or not serial:
        raise DiscoveryError("ESP32 not configured. Run: kinecttrace discover")

    if not Path(serial).is_char_device():
        raise DiscoveryError(
            f"ESP32 interface unavailable: {serial}. "
            "Reconnect hardware or run: kinecttrace discover"
        )

    if not os.access(serial, os.R_OK | os.W_OK):
        raise DiscoveryError(f"Serial permission denied: {serial}")

    if not isinstance(address, str) or not re.fullmatch(
        r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", address
    ):
        raise DiscoveryError(
            "Invalid Vibeat address. Run: kinecttrace discover"
        )

    return serial, address.lower()
