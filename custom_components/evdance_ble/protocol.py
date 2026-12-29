"""EVDANCE proprietary BLE wire protocol framing, CRC-8/ITU, and command builders."""

from __future__ import annotations

from dataclasses import dataclass
import struct

FRAME_DELIMITER = 0x7E
ESCAPE_BYTE = 0x7D
ESCAPE_7D = 0x01  # 0x7D -> 0x7D 0x01
ESCAPE_7E = 0x02  # 0x7E -> 0x7D 0x02

# Confirmed protocol message types from com.yccteam.evdance (libapp.so).
MSG_TYPE_CONNECT_STATUS = 0x02
MSG_TYPE_DP_COMMAND = 0x06
MSG_TYPE_DP_REPORT = 0x07
MSG_TYPE_AUTH_RESP = 0x0D
MSG_TYPE_AUTH_REQ = 0x0E
MSG_TYPE_AUTH_RESULT = 0x10
MSG_TYPE_ACK = 0xFA
MSG_TYPE_DEVICE_INFO_JSON = 0xFB
MSG_TYPE_PROPERTY_JSON1 = 0xFC
MSG_TYPE_PROPERTY_JSON2 = 0xFE

# Confirmed Data Point (DP) keys from libapp.so.
DP_MAX_CURRENT = 0x04  # 2-byte big-endian uint16 (Amps)
DP_THREE_PHASE = 0x06  # 3 x 2-byte big-endian uint16 (voltage, current, power)
DP_WORKING_MODE = 0x0E  # 1-byte uint8 (1=plug-and-charge, 2=anti-theft, 3=swipe card)
DP_CHARGING_SWITCH = 0x12  # 1-byte uint8 (0x02=start, 0x01=stop)

# Charging working modes (JSON "mtp"/"workingMode" and DP 0x0E).
WORKING_MODE_PLUG_AND_CHARGE = 0x01
WORKING_MODE_ANTI_THEFT = 0x02
WORKING_MODE_SWIPE_CARD = 0x03

# Cap buffered bytes inside FrameAccumulator to prevent unbounded growth on malformed streams.
MAX_FRAME_BUFFER_SIZE = 4096


class ProtocolError(ValueError):
    """Raised when an EVDANCE BLE frame or DP payload cannot be decoded."""


@dataclass(frozen=True, slots=True)
class ProtocolMessage:
    """An unescaped EVDANCE BLE protocol message."""

    msg_type: int
    sub_type: int
    payload: bytes


@dataclass(frozen=True, slots=True)
class DPMessage:
    """A decoded Data Point (MessageDataDP) payload."""

    key: int
    value: bytes


def crc8_itu(data: bytes | bytearray | memoryview) -> int:
    """Compute CRC-8/ITU (poly=0x07, init=0x00, xorout=0x55, no reflection)."""
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            if crc & 0x80:
                crc = ((crc << 1) ^ 0x07) & 0xFF
            else:
                crc = (crc << 1) & 0xFF
    return crc ^ 0x55


def escape(data: bytes | bytearray) -> bytes:
    """Apply 0x7D byte-stuffing to inner frame bytes."""
    out = bytearray()
    for b in data:
        if b == FRAME_DELIMITER:
            out.append(ESCAPE_BYTE)
            out.append(ESCAPE_7E)
        elif b == ESCAPE_BYTE:
            out.append(ESCAPE_BYTE)
            out.append(ESCAPE_7D)
        else:
            out.append(b)
    return bytes(out)


def unescape(data: bytes | bytearray) -> bytes:
    """Reverse 0x7D byte-stuffing on inner frame bytes."""
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        b = data[i]
        if b == ESCAPE_BYTE:
            if i + 1 >= n:
                raise ProtocolError("truncated escape sequence")
            nxt = data[i + 1]
            if nxt == ESCAPE_7D:
                out.append(ESCAPE_BYTE)
            elif nxt == ESCAPE_7E:
                out.append(FRAME_DELIMITER)
            else:
                raise ProtocolError(f"invalid escape sequence: 0x7D 0x{nxt:02X}")
            i += 2
        else:
            out.append(b)
            i += 1
    return bytes(out)


def encode_frame(msg: ProtocolMessage) -> bytes:
    """Serialize a ProtocolMessage into a framed, escaped BLE packet.

    Wire layout:
      0x7E + escape([msg_type, len_hi, len_lo, sub_type, *payload, crc8]) + 0x7E
    where length = 1 + len(payload).
    """
    data_len = 1 + len(msg.payload)
    body = bytearray(4 + len(msg.payload))
    body[0] = msg.msg_type & 0xFF
    body[1] = (data_len >> 8) & 0xFF
    body[2] = data_len & 0xFF
    body[3] = msg.sub_type & 0xFF
    body[4:] = msg.payload
    crc = crc8_itu(body)
    body.append(crc)
    return bytes([FRAME_DELIMITER]) + escape(body) + bytes([FRAME_DELIMITER])


def decode_frame(raw: bytes | bytearray) -> ProtocolMessage:
    """Validate delimiters, unescape, verify CRC-8/ITU, and parse ProtocolMessage.

    Note: body[1:3] is intentionally not enforced against len(body)-3 because charger
    firmware does not always populate body[1:3] as big-endian len(body)-3 (the official
    app parser likewise relies solely on 0x7E delimiters and CRC-8/ITU).
    """
    if len(raw) < 2 or raw[0] != FRAME_DELIMITER or raw[-1] != FRAME_DELIMITER:
        raise ProtocolError("invalid frame delimiters")
    inner = unescape(raw[1:-1])
    if len(inner) < 5:
        raise ProtocolError(f"frame too short: {len(inner)} bytes")
    body = inner[:-1]
    expected_crc = inner[-1]
    actual_crc = crc8_itu(body)
    if expected_crc != actual_crc:
        raise ProtocolError(
            f"CRC mismatch: got 0x{actual_crc:02X}, want 0x{expected_crc:02X}"
        )
    return ProtocolMessage(
        msg_type=body[0],
        sub_type=body[3],
        payload=bytes(body[4:]),
    )


def encode_dp(dp_key: int, value: bytes | bytearray) -> bytes:
    """Serialize a MessageDataDP payload: [dpKey(2B BE), dpLen(2B BE), dpValue]."""
    return struct.pack(">HH", dp_key, len(value)) + bytes(value)


def decode_dp(payload: bytes | bytearray) -> DPMessage:
    """Parse a MessageDataDP payload."""
    if len(payload) < 4:
        raise ProtocolError(f"DP payload too short: {len(payload)} bytes")
    key, length = struct.unpack(">HH", payload[:4])
    if len(payload) < 4 + length:
        raise ProtocolError(
            f"DP value truncated: have {len(payload) - 4}, need {length}"
        )
    return DPMessage(key=key, value=bytes(payload[4 : 4 + length]))


def build_ack(acked_msg_type: int) -> bytes:
    """Build a 0xFA ACK frame acknowledging acked_msg_type."""
    return encode_frame(
        ProtocolMessage(
            msg_type=MSG_TYPE_ACK,
            sub_type=0x00,
            payload=bytes([acked_msg_type & 0xFF, 0x00]),
        )
    )


def build_auth_response(device_name: str, user_id: str = "") -> bytes:
    """Build the 0x0D handshake response sent upon receiving 0x0E.

    Body: [0x0E] + "YCC" + [len(deviceName)] + deviceName + [len(userID)] + userID.
    """
    name_bytes = device_name.encode("utf-8")[:255]
    user_bytes = user_id.encode("utf-8")[:255]
    payload = (
        b"YCC"
        + bytes([len(name_bytes)])
        + name_bytes
        + bytes([len(user_bytes)])
        + user_bytes
    )
    return encode_frame(
        ProtocolMessage(
            msg_type=MSG_TYPE_AUTH_RESP,
            sub_type=MSG_TYPE_AUTH_REQ,
            payload=payload,
        )
    )


def _build_dp_command(dp_key: int, value: bytes) -> bytes:
    dp = encode_dp(dp_key, value)
    return encode_frame(
        ProtocolMessage(
            msg_type=MSG_TYPE_DP_COMMAND,
            sub_type=dp[0],
            payload=dp[1:],
        )
    )


def build_start_charging() -> bytes:
    """Build the DP 0x12 start-charging command (0x02)."""
    return _build_dp_command(DP_CHARGING_SWITCH, b"\x02")


def build_stop_charging() -> bytes:
    """Build the DP 0x12 stop-charging command (0x01)."""
    return _build_dp_command(DP_CHARGING_SWITCH, b"\x01")


def build_set_max_current(amps: int) -> bytes:
    """Build the DP 0x04 command to set max charging current limit in Amps."""
    return _build_dp_command(DP_MAX_CURRENT, struct.pack(">H", amps))


def build_set_plug_and_charge(enabled: bool) -> bytes:
    """Build the DP 0x0E command toggling Plug and Charge (True -> 0x01) vs Anti-theft (False -> 0x02)."""
    mode = WORKING_MODE_PLUG_AND_CHARGE if enabled else WORKING_MODE_ANTI_THEFT
    return _build_dp_command(DP_WORKING_MODE, bytes([mode]))


class FrameAccumulator:
    """Buffer incoming BLE notification chunks and extract 0x7E...0x7E frames."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def reset(self) -> None:
        """Discard any buffered partial frame bytes."""
        self._buf.clear()

    def push(self, chunk: bytes | bytearray) -> list[bytes]:
        """Append a BLE notification chunk and return all complete frames found."""
        self._buf.extend(chunk)
        frames: list[bytes] = []

        while True:
            start = self._buf.find(FRAME_DELIMITER)
            if start < 0:
                self._buf.clear()
                break
            if start > 0:
                # Discard leading noise before start delimiter.
                del self._buf[:start]

            end = self._buf.find(FRAME_DELIMITER, 1)
            if end < 0:
                # Incomplete frame; reset if it exceeds the safety cap.
                if len(self._buf) > MAX_FRAME_BUFFER_SIZE:
                    self._buf.clear()
                break

            frame_len = end + 1
            frame = bytes(self._buf[:frame_len])
            del self._buf[:frame_len]

            # Skip empty 0x7E 0x7E syncs if two delimiters were back-to-back.
            if frame_len == 2:
                continue
            frames.append(frame)

        return frames
