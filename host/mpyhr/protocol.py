"""Wire protocol for the mpyhr control channel (host side, CPython).

Frame layout (binary, length-prefixed, CRC-checked):

    0x1E        SENTINEL  (ASCII RS; does not occur in normal text / py source)
    1 byte      CMD
    4 bytes     LEN       (big-endian uint32, payload length)
    LEN bytes   PAYLOAD
    2 bytes     CRC16     (CCITT/XMODEM over CMD | LEN | PAYLOAD)

LEN delimits the payload exactly, so payloads need no escaping even if they
contain 0x1E. The sentinel is only a *resync* anchor: scan for it, read the
header, read LEN payload, verify CRC. On CRC failure we drop one byte and
rescan -- self-healing against line noise. Non-frame bytes are surfaced as raw
text (device boot banner, pre-runtime tracebacks).

This file MUST stay byte-compatible with device/mpyhr/protocol.py.
"""

SENTINEL = 0x1E
HEADER_LEN = 6  # SENTINEL(1) + CMD(1) + LEN(4)
CRC_LEN = 2
MAX_PAYLOAD = 65536  # guard against a false sentinel parsing a bogus huge LEN

# --- command ids -----------------------------------------------------------
PING = 0x01
PONG = 0x02
PUSH_BEGIN = 0x10
PUSH_CHUNK = 0x11
PUSH_END = 0x12
PUSH_ACK = 0x13
RELOAD = 0x20
RELOAD_RESULT = 0x21
GET_STATE = 0x30
STATE = 0x31
LOG = 0x40
EVENT = 0x4F

NAMES = {
    PING: "PING", PONG: "PONG",
    PUSH_BEGIN: "PUSH_BEGIN", PUSH_CHUNK: "PUSH_CHUNK",
    PUSH_END: "PUSH_END", PUSH_ACK: "PUSH_ACK",
    RELOAD: "RELOAD", RELOAD_RESULT: "RELOAD_RESULT",
    GET_STATE: "GET_STATE", STATE: "STATE",
    LOG: "LOG", EVENT: "EVENT",
}


def crc16(data):
    """CRC16-CCITT/XMODEM (poly 0x1021, init 0x0000). Table-free, ~12 lines."""
    crc = 0
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = (crc << 1) ^ 0x1021
            else:
                crc <<= 1
        crc &= 0xFFFF
    return crc


def encode_frame(cmd, payload=b""):
    """Build a complete frame for cmd + payload."""
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    n = len(payload)
    body = bytearray(1 + 4 + n)  # CMD | LEN | PAYLOAD  (the CRC'd region)
    body[0] = cmd
    body[1:5] = n.to_bytes(4, "big")
    body[5:] = payload
    crc = crc16(body)
    return bytes([SENTINEL]) + bytes(body) + crc.to_bytes(2, "big")


class FrameDecoder:
    """Incremental, self-resyncing demux of a byte stream into frames + text.

    Feed arbitrary chunks; get back a list of events:
        ("frame", cmd, payload_bytes)
        ("text", raw_bytes)
    """

    def __init__(self):
        self.buf = bytearray()

    def feed(self, data):
        self.buf += data
        events = []
        buf = self.buf
        while buf:
            idx = buf.find(SENTINEL)
            if idx < 0:
                # No sentinel at all -> everything pending is raw text.
                events.append(("text", bytes(buf)))
                buf.clear()
                break
            if idx > 0:
                events.append(("text", bytes(buf[:idx])))
                del buf[:idx]
            # buf[0] is now the sentinel.
            if len(buf) < HEADER_LEN:
                break  # need more bytes to read the header
            cmd = buf[1]
            length = int.from_bytes(buf[2:6], "big")
            if length > MAX_PAYLOAD:
                # Bogus length -> treat sentinel as a false positive.
                events.append(("text", bytes(buf[0:1])))
                del buf[:1]
                continue
            total = HEADER_LEN + length + CRC_LEN
            if len(buf) < total:
                break  # wait for the full payload + CRC
            crc_recv = int.from_bytes(buf[HEADER_LEN + length:total], "big")
            crc_calc = crc16(buf[1:HEADER_LEN + length])
            if crc_recv == crc_calc:
                payload = bytes(buf[HEADER_LEN:HEADER_LEN + length])
                events.append(("frame", cmd, payload))
                del buf[:total]
            else:
                # CRC mismatch: drop the sentinel byte and rescan.
                events.append(("text", bytes(buf[0:1])))
                del buf[:1]
        return events
