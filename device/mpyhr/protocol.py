# Wire protocol for the mpyhr control channel (device side, MicroPython).
#
# MUST stay byte-compatible with host/mpyhr/protocol.py. See that file for the
# full frame-format documentation. Frame layout:
#
#     0x1E  CMD(1)  LEN(4, big-endian)  PAYLOAD(LEN)  CRC16(2)
#
# The host only ever sends well-formed frames to the device, so read_frame()
# just scans for the sentinel, reads the header + payload + CRC, and verifies.
# On CRC failure it resynchronises by scanning for the next sentinel.

import sys

SENTINEL = 0x1E
HEADER_LEN = 6  # SENTINEL(1) + CMD(1) + LEN(4)
CRC_LEN = 2
MAX_PAYLOAD = 65536

# --- command ids (mirror of host) -----------------------------------------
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

_WRITE_CHUNK = 4096  # cap stdout writes for memory safety


def crc16(data):
    # CRC16-CCITT/XMODEM (poly 0x1021, init 0x0000).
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
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    n = len(payload)
    body = bytearray(1 + 4 + n)
    body[0] = cmd
    body[1] = (n >> 24) & 0xFF
    body[2] = (n >> 16) & 0xFF
    body[3] = (n >> 8) & 0xFF
    body[4] = n & 0xFF
    body[5:] = payload
    crc = crc16(body)
    return bytes([SENTINEL]) + bytes(body) + bytes([(crc >> 8) & 0xFF, crc & 0xFF])


def write_frame(cmd, payload=b""):
    # Synchronous write to stdout. Control traffic is low-volume; chunk large
    # payloads so we never hand a huge buffer to the underlying stream.
    frame = encode_frame(cmd, payload)
    out = sys.stdout.buffer
    mv = memoryview(frame)
    off = 0
    while off < len(mv):
        n = out.write(mv[off:off + _WRITE_CHUNK])
        # Some ports return None from write(); assume full write in that case.
        off += n if n is not None else (len(mv) - off)


async def read_frame(reader):
    """Read one frame from an asyncio StreamReader. Returns (cmd, payload).

    Resynchronises on the sentinel and verifies CRC; on mismatch keeps scanning.
    Raises EOFError if the stream closes.
    """
    while True:
        # Scan for the sentinel one byte at a time (control traffic is sparse).
        b = await reader.readexactly(1)
        if b[0] != SENTINEL:
            continue
        header = await reader.readexactly(HEADER_LEN - 1)  # CMD + LEN
        cmd = header[0]
        length = (header[1] << 24) | (header[2] << 16) | (header[3] << 8) | header[4]
        if length > MAX_PAYLOAD:
            continue  # false sentinel; resync
        payload = await reader.readexactly(length) if length else b""
        crc_bytes = await reader.readexactly(CRC_LEN)
        crc_recv = (crc_bytes[0] << 8) | crc_bytes[1]
        # CRC covers CMD | LEN | PAYLOAD (i.e. everything after the sentinel).
        crc_calc = crc16(bytes(header) + bytes(payload))
        if crc_recv == crc_calc:
            return cmd, bytes(payload)
        # else: bad frame, loop and rescan for the next sentinel
