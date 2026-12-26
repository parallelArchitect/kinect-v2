import unittest
from kinecttrace.usbtrace import _verify_transfer

class TestUSBTransferPayload(unittest.TestCase):
    def event(self, **override):
        e = dict(event='usb_command_transfer', command_id=62, sequence=1,
                 endpoint=2, requested_bytes=36, transferred_bytes=0,
                 libusb_status=-7, stage='send', start_monotonic_ns=1,
                 end_monotonic_ns=2, payload_hex=bytes(36).hex())
        e.update(override)
        return e

    def test_timeout_send_preserves_submitted_bytes_without_size_conflict(self):
        issues=[]
        _verify_transfer(self.event(), 111, issues)
        self.assertEqual(issues, [])

    def test_truncated_send_still_fails(self):
        issues=[]
        _verify_transfer(self.event(payload_hex=bytes(35).hex()), 111, issues)
        self.assertIn('TRANSFER_111: PAYLOAD_BYTE_COUNT_MISMATCH', issues)

    def test_receive_compares_observed_bytes(self):
        issues=[]
        _verify_transfer(self.event(stage='response_data', transferred_bytes=0), 111, issues)
        self.assertIn('TRANSFER_111: PAYLOAD_BYTE_COUNT_MISMATCH', issues)

    def test_invalid_transfer_counts_still_fail(self):
        issues=[]
        _verify_transfer(self.event(transferred_bytes=37), 111, issues)
        self.assertIn('TRANSFER_111: INVALID_TRANSFER_SIZE', issues)

if __name__ == '__main__': unittest.main()
