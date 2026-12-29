
import json
import tempfile
import unittest
from pathlib import Path

from kinecttrace.usbtrace import examine_usb_session


class TestUSBResponseDataFailure(unittest.TestCase):

    def examine(self, status):
        with tempfile.TemporaryDirectory() as directory:
            session = Path(directory)

            events = [
                {
                    "event": "usb_command_transfer",
                    "command_id": 62,
                    "sequence": 0,
                    "stage": "send",
                    "endpoint": 2,
                    "requested_bytes": 36,
                    "transferred_bytes": 36,
                    "libusb_status": 0,
                    "payload_hex": bytes(36).hex(),
                    "start_monotonic_ns": 10,
                    "end_monotonic_ns": 20,
                },
                {
                    "event": "usb_command_transfer",
                    "command_id": 62,
                    "sequence": 0,
                    "stage": "response_data",
                    "endpoint": 129,
                    "requested_bytes": 16,
                    "transferred_bytes": 0,
                    "libusb_status": status,
                    "payload_hex": "",
                    "start_monotonic_ns": 30,
                    "end_monotonic_ns": 40,
                },
                {
                    "event": "usb_command_result",
                    "command_id": 62,
                    "sequence": 0,
                    "result": "RESPONSE_DATA_FAILED",
                    "monotonic_ns": 50,
                },
            ]

            (session / "usb_commands.jsonl").write_text(
                "".join(json.dumps(event) + "\n" for event in events)
            )

            return examine_usb_session(session)

    def test_timeout_is_recognized(self):
        report = self.examine(-7)
        self.assertEqual(report["status"], "EVIDENCE_VALIDATED")
        self.assertEqual(report["issues"], [])
        self.assertEqual(
            report["usb_commands"]["results"]["RESPONSE_DATA_FAILED"], 1
        )
        self.assertEqual(
            report["usb_commands"]["libusb_statuses"]["-7"], 1
        )

    def test_false_failure_claim_is_rejected(self):
        report = self.examine(0)
        self.assertEqual(report["status"], "EVIDENCE_INCONSISTENT")
        self.assertIn(
            "TRANSACTION_0: INVALID_RESPONSE_DATA_FAILED_CLAIM",
            report["issues"],
        )
