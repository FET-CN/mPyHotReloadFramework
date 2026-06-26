"""Phase 0: pure-CPython tests for the wire protocol.

Covers host encode/decode round-trip, CRC self-heal/resync, text interleaving,
chunked feeds, and byte-compatibility between the host and device encoders.
"""

import importlib.util
import sys
from pathlib import Path

import pytest

from mpyhr import protocol as host

ROOT = Path(__file__).parent.parent


def _load_device_protocol():
    """Import device/mpyhr/protocol.py under CPython (its encode path is pure)."""
    path = ROOT / "device" / "mpyhr" / "protocol.py"
    spec = importlib.util.spec_from_file_location("device_protocol", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


device = _load_device_protocol()


# --- CRC -------------------------------------------------------------------

def test_crc16_known_vector():
    # XMODEM CRC of b"123456789" is 0x31C3.
    assert host.crc16(b"123456789") == 0x31C3


def test_crc16_matches_device():
    for data in [b"", b"\x00", b"hello world", bytes(range(256))]:
        assert host.crc16(data) == device.crc16(data)


# --- encode ----------------------------------------------------------------

def test_encode_frame_byte_compatible_with_device():
    cases = [
        (host.PING, b""),
        (host.RELOAD, b"app"),
        (host.PUSH_CHUNK, bytes(range(256))),
        (host.LOG, "héllo 世界".encode("utf-8")),
    ]
    for cmd, payload in cases:
        assert host.encode_frame(cmd, payload) == device.encode_frame(cmd, payload)


def test_encode_accepts_str_payload():
    assert host.encode_frame(host.LOG, "hi") == host.encode_frame(host.LOG, b"hi")


def test_encode_frame_structure():
    frame = host.encode_frame(host.PONG, b"v1")
    assert frame[0] == host.SENTINEL
    assert frame[1] == host.PONG
    assert int.from_bytes(frame[2:6], "big") == 2
    assert frame[6:8] == b"v1"
    assert len(frame) == host.HEADER_LEN + 2 + host.CRC_LEN


# --- decode round-trip -----------------------------------------------------

def test_round_trip_single_frame():
    dec = host.FrameDecoder()
    events = dec.feed(host.encode_frame(host.RELOAD, b"app"))
    assert events == [("frame", host.RELOAD, b"app")]


def test_round_trip_empty_payload():
    dec = host.FrameDecoder()
    events = dec.feed(host.encode_frame(host.PING))
    assert events == [("frame", host.PING, b"")]


def test_multiple_frames_in_one_feed():
    dec = host.FrameDecoder()
    blob = host.encode_frame(host.PING) + host.encode_frame(host.GET_STATE)
    events = dec.feed(blob)
    assert events == [
        ("frame", host.PING, b""),
        ("frame", host.GET_STATE, b""),
    ]


def test_payload_containing_sentinel_byte():
    # LEN-prefixing means a 0x1E inside the payload must NOT break parsing.
    payload = bytes([host.SENTINEL, host.SENTINEL, 0x00, host.SENTINEL])
    dec = host.FrameDecoder()
    events = dec.feed(host.encode_frame(host.PUSH_CHUNK, payload))
    assert events == [("frame", host.PUSH_CHUNK, payload)]


def test_chunked_feed_reassembles():
    frame = host.encode_frame(host.PUSH_CHUNK, bytes(range(100)))
    dec = host.FrameDecoder()
    events = []
    for byte in frame:  # feed one byte at a time
        events += dec.feed(bytes([byte]))
    assert events == [("frame", host.PUSH_CHUNK, bytes(range(100)))]


# --- text interleaving -----------------------------------------------------

def test_raw_text_before_frame():
    dec = host.FrameDecoder()
    blob = b"MicroPython banner\r\n" + host.encode_frame(host.PING)
    events = dec.feed(blob)
    assert events == [
        ("text", b"MicroPython banner\r\n"),
        ("frame", host.PING, b""),
    ]


def test_pure_text_no_sentinel():
    dec = host.FrameDecoder()
    events = dec.feed(b"just a traceback line\n")
    assert events == [("text", b"just a traceback line\n")]


def test_text_after_frame():
    dec = host.FrameDecoder()
    blob = host.encode_frame(host.EVENT, b"reloaded:app") + b"print output\n"
    events = dec.feed(blob)
    assert events == [
        ("frame", host.EVENT, b"reloaded:app"),
        ("text", b"print output\n"),
    ]


# --- CRC self-heal / resync ------------------------------------------------

def test_crc_corruption_resyncs_to_next_frame():
    good = host.encode_frame(host.RELOAD, b"app")
    corrupt = bytearray(host.encode_frame(host.PING, b"xyz"))
    corrupt[-1] ^= 0xFF  # break the CRC
    dec = host.FrameDecoder()
    events = dec.feed(bytes(corrupt) + good)
    # The corrupt frame's bytes degrade to text; the good frame still parses.
    frames = [e for e in events if e[0] == "frame"]
    assert frames == [("frame", host.RELOAD, b"app")]


def test_false_sentinel_in_text_does_not_swallow_following_frame():
    # A lone 0x1E in text with a bogus huge length must not eat real frames.
    dec = host.FrameDecoder()
    bogus = bytes([host.SENTINEL, 0x99, 0xFF, 0xFF, 0xFF, 0xFF])  # LEN huge
    events = dec.feed(bogus + host.encode_frame(host.PING))
    frames = [e for e in events if e[0] == "frame"]
    assert ("frame", host.PING, b"") in frames


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
