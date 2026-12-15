import math
import struct
import unittest

from replay import replay


def tone(hz: int) -> bytes:
    samples = (round(8000 * math.sin(math.tau * hz * i / 16000)) for i in range(320))
    return struct.pack("<320h", *samples)


class ReplayTests(unittest.TestCase):
    def test_tones_and_silence_arrive_once_in_order(self) -> None:
        expected = [tone(440), bytes(640), tone(880)]
        received: list[bytes] = []
        replay(b"".join(expected), received.append)
        self.assertTrue(received == expected, "Frame content, count or order changed")

    def test_short_final_frame(self) -> None:
        received: list[bytes] = []
        replay(tone(440) + bytes(12), received.append)
        self.assertEqual(list(map(len, received)), [640, 12])

    def test_empty_stream(self) -> None:
        received: list[bytes] = []
        replay(b"", received.append)
        self.assertEqual(len(received), 0)

    def test_incomplete_sample_fails_before_delivery(self) -> None:
        received: list[bytes] = []
        with self.assertRaises(ValueError):
            replay(tone(440) + bytes(1), received.append)
        self.assertEqual(len(received), 0)
