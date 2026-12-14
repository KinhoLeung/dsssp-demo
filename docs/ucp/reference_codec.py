"""UCP draft wire reference, vectors and bounded fault checks.

Requires protobuf and grpcio-tools. Payload messages are generated from ucp.proto. This is NOT a production SDK, DSP implementation,
per-method schema validator, or real HID/BLE/WebSocket transport.
Run: python docs/ucp/reference_codec.py
"""

from __future__ import annotations

import json
import re
import sys
sys.dont_write_bytecode = True
from google.protobuf.json_format import MessageToDict
from protobuf_payload import PB, RPC, encode_payload, decode_payload, scan_wire, validate_message
from spectrum_reference import SpectrumAssembler, choose_chunk_points, frequency_page
from ui_reference import make_ui_info, parse_json, read_ui_chunk
import struct
import unittest
from pathlib import Path


HEADER = struct.Struct("<BBH8sIHH")
SEGMENT = struct.Struct("<HHHH")
ZERO_SESSION = bytes(8)
DEMO_SESSION = bytes.fromhex("0102030405060708")


def crc32c(data: bytes) -> int:
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x82F63B78 if crc & 1 else 0)
    return crc ^ 0xFFFFFFFF


def make_record(kind: int, method: int, session: bytes, request_id: int,
                body: dict, status: int = 0, limit: int = 4096) -> bytes:
    payload = encode_payload(kind, method, status, body)
    if len(session) != 8 or not 512 <= limit <= 4096:
        raise ValueError("session length or negotiated limit")
    if len(payload) + 24 > limit:
        raise ValueError("record too large")
    result = HEADER.pack(1, kind, method, session, request_id,
                         len(payload), status) + payload
    result += struct.pack("<I", crc32c(result))
    parse_record(result, limit)
    return result


def parse_record(raw: bytes, limit: int = 4096, decode: bool = True) -> dict:
    if not 512 <= limit <= 4096 or not 24 <= len(raw) <= limit:
        raise ValueError("record size")
    version, kind, method, session, identity, length, status = HEADER.unpack_from(raw)
    if len(raw) != 24 + length:
        raise ValueError("payload length mismatch")
    if crc32c(raw[:-4]) != struct.unpack_from("<I", raw, len(raw) - 4)[0]:
        raise ValueError("CRC mismatch")
    if version != 1 or kind not in (1, 2, 3, 4) or identity == 0:
        raise ValueError("invalid version, kind or ID")
    if kind != 2 and status != 0:
        raise ValueError("status only allowed on response")
    if method == 1:
        if kind not in (1, 2) or identity != 1:
            raise ValueError("HELLO envelope")
        if kind == 1 and session != ZERO_SESSION:
            raise ValueError("HELLO request must use zero session")
        if kind == 2 and ((status == 0) == (session == ZERO_SESSION)):
            raise ValueError("HELLO response session/status mismatch")
    elif session == ZERO_SESSION:
        raise ValueError("non-HELLO record requires session")
    result = {"kind": kind, "method": method, "session": session,
              "id": identity, "status": status, "payload": raw[20:-4]}
    if decode:
        result["body"] = decode_payload(kind, method, status, result["payload"])
    return result


def split_record(raw: bytes, transfer_id: int, capacity: int,
                 hid_padding: bool = False) -> list[bytes]:
    parse_record(raw)
    if not 1 <= transfer_id <= 65535 or not 20 <= capacity <= 512:
        raise ValueError("segment ID/capacity")
    if hid_padding and capacity != 64:
        raise ValueError("this reference HID binding uses 64-byte data")
    chunks = []
    for offset in range(0, len(raw), capacity - 8):
        chunk = raw[offset:offset + capacity - 8]
        packet = SEGMENT.pack(transfer_id, offset, len(raw), len(chunk)) + chunk
        chunks.append(packet.ljust(capacity, b"\0") if hid_padding else packet)
    return chunks


class Reassembler:
    """One ordered Segment channel. The caller passes monotonic seconds."""

    def __init__(self, capacity: int, limit: int = 512, hid: bool = False):
        self.capacity, self.limit, self.hid = capacity, limit, hid
        self.reset()

    def reset(self):
        self.transfer = None
        self.total = 0
        self.buffer = bytearray()
        self.started = 0.0
        self.progress = 0.0
        self.ranges = {}

    def feed(self, packet: bytes, now: float = 0.0) -> bytes | None:
        if self.transfer is not None and (
                now - self.progress >= 5 or now - self.started >= 90):
            self.reset()
        if (len(packet) < 9 or len(packet) > self.capacity or
                (self.hid and len(packet) != self.capacity)):
            self.reset()
            return None
        transfer, offset, total, count = SEGMENT.unpack_from(packet)
        if (transfer == 0 or not 24 <= total <= self.limit or count == 0
                or offset + count > total or count > len(packet) - 8
                or (not self.hid and count != len(packet) - 8)):
            self.reset()
            return None
        chunk = packet[8:8 + count]
        if offset + count < total and count != self.capacity - 8:
            self.reset()
            return None
        if offset == 0 and transfer != self.transfer:
            self.reset()
            self.transfer, self.total = transfer, total
            self.started = self.progress = now
        if transfer != self.transfer:
            # An isolated continuation must not allocate anything.
            if self.transfer is not None:
                self.reset()
            return None
        if total != self.total:
            self.reset()
            return None
        if offset < len(self.buffer):
            if self.ranges.get(offset) == count and self.buffer[offset:offset + count] == chunk:
                return None
            self.reset()
            return None
        if offset != len(self.buffer):
            self.reset()
            return None
        self.ranges[offset] = count
        self.buffer.extend(chunk)
        self.progress = now
        if len(self.buffer) != self.total:
            return None
        result = bytes(self.buffer)
        self.reset()
        return result


class StopAndWaitReference:
    """Synchronous post-HELLO reference; no actual DSP or persistence."""
    def __init__(self):
        self.last_id = 1
        self.request = self.response = None

    def receive(self, raw, execute):
        parsed = parse_record(raw, decode=False)
        if parsed["kind"] != 1 or parsed["method"] == 1 or parsed["session"] != DEMO_SESSION:
            raise ValueError("ordinary request for this session expected")
        identity = parsed["id"]
        if identity < self.last_id:
            return make_record(2, parsed["method"], parsed["session"], identity, {}, 14)
        if identity == self.last_id:
            if raw != self.request:
                raise ValueError("terminate session: ID reuse")
            return self.response
        if identity != self.last_id + 1:
            raise ValueError("terminate session: skipped ID")
        self.last_id, self.request = identity, raw
        if parsed["method"] not in RPC:
            status, body = 1, {}
        else:
            try:
                parsed["body"] = decode_payload(1, parsed["method"], 0, parsed["payload"])
            except ValueError:
                status, body = 2, {}
            else:
                status, body = execute(parsed)
        self.response = make_record(2, parsed["method"], parsed["session"], identity, body, status)
        return self.response


WRITE_BODY = {"guards": [{"group_id": 100, "group_rev": 7}],
              "entries": [{"group_id": 100, "property_id": 1, "int_value": -1250}]}
WRITE_PROTOBUF_HEX = "0a040864100712070864100118c313"
MUTATION = {"state_rev": 8, "groups": [{"group_id": 100, "group_rev": 8}],
            "actual_values": [{"group_id": 100, "property_id": 1, "int_value": -1250}], "applied": True}

SPECTRUM_DESCRIPTOR = {
    "spectrum_id": 1, "path": "spectrum/output/main/left/post_eq",
    "label_key": "spectrum.main_left", "point_count": 256, "unit": "dBFS",
    "decimal_exp": -1, "min": -1200, "max": 0, "min_interval_ms": 50,
}


def spectrum_fixture(count=256, minimum=-1200, maximum=0, token=23):
    descriptor = PB.SpectrumDescriptor(**dict(SPECTRUM_DESCRIPTOR, point_count=count,
                                               min=minimum, max=maximum))
    subscription = PB.SubscribeSpectrumResponse(
        spectrum_id=1, enabled=True, actual_interval_ms=100,
        subscription_id=token, chunk_points=choose_chunk_points(descriptor, 512))
    return descriptor, subscription


def spectrum_blocks(descriptor, subscription, frame=1, captured=123456):
    # Deterministic final device levels, not an FFT or host-side signal processing.
    values = [descriptor.min if index % 2 == 0 else descriptor.max
              for index in range(descriptor.point_count)]
    return [PB.SpectrumSample(spectrum_id=descriptor.spectrum_id,
                              subscription_id=subscription.subscription_id, frame_id=frame,
                              captured_at_ms=captured, first_bin=first,
                              levels=values[first:first + subscription.chunk_points])
            for first in range(0, descriptor.point_count, subscription.chunk_points)]


class WireTests(unittest.TestCase):
    def setUp(self):
        self.write = make_record(1, 0x21, DEMO_SESSION, 2, WRITE_BODY)

    def test_published_crc_check(self):
        self.assertEqual(crc32c(b"123456789"), 0xE3069283)
        self.assertEqual(crc32c(b""), 0)

    def test_manual_protobuf_vector(self):
        self.assertEqual(self.write[20:-4].hex(), WRITE_PROTOBUF_HEX)
        self.assertEqual(len(self.write), 39)
        self.assertEqual(parse_record(self.write)["body"].entries[0].int_value, -1250)

    def test_empty_payload_and_required_presence(self):
        ping = make_record(1, 2, DEMO_SESSION, 3, {})
        error = make_record(2, 0x21, DEMO_SESSION, 2, {}, 8)
        self.assertEqual(len(ping), 24)
        self.assertEqual(len(error), 24)
        self.assertEqual(len(split_record(ping, 1, 20)), 2)
        with self.assertRaises(ValueError):
            make_record(2, 2, DEMO_SESSION, 3, {})
        validate_message(PB.ListGroupsRequest(after_group_id=0, limit=1))
        with self.assertRaises(ValueError):
            validate_message(PB.ListGroupsRequest(limit=1))

    def test_explicit_zero_false_empty_and_integer_boundaries(self):
        for member, value in (("int_value", 0), ("int_value", -0x80000000),
                              ("int_value", 0x7fffffff), ("bool_value", False),
                              ("enum_value", 0), ("text_value", ""), ("bytes_value", b"")):
            message = PB.ParameterEntry(group_id=100, property_id=1, **{member: value})
            decoded = PB.ParameterEntry.FromString(message.SerializeToString())
            validate_message(decoded)
            self.assertEqual(decoded.WhichOneof("value"), member)
            self.assertEqual(getattr(decoded, member), value)
        with self.assertRaises(ValueError):
            validate_message(PB.ParameterEntry(group_id=100, property_id=1))

    def test_reject_ambiguous_or_malformed_protobuf(self):
        invalid = ["0864086410011800", "0864100118002000", "0864100118001800",
                   "086410012002", "0864100118014801", "0a016410011800",
                   "086410013201ff", "08641001320501", "08641001188080808010",
                   "00", "0b", "08" + "ff" * 10]
        for value in invalid:
            with self.subTest(hex=value), self.assertRaises(ValueError):
                scan_wire(bytes.fromhex(value), PB.ParameterEntry.DESCRIPTOR)
        with self.assertRaises(ValueError):
            scan_wire(bytes.fromhex("12080864100118004801"), PB.WriteRequest.DESCRIPTOR)
        with self.assertRaises(ValueError):
            scan_wire(b"\x10\x01" * 129, PB.SubscribeStateRequest.DESCRIPTOR)

    def test_field_order_packed_unpacked_and_unknown_response(self):
        reverse = bytes.fromhex("18c31310010864")
        scan_wire(reverse, PB.ParameterEntry.DESCRIPTOR)
        self.assertEqual(PB.ParameterEntry.FromString(reverse).int_value, -1250)
        for raw in (bytes.fromhex("080112020a0b1864"), bytes.fromhex("0801100a100b1864")):
            scan_wire(raw, PB.SubscribeStateRequest.DESCRIPTOR)
            self.assertEqual(list(PB.SubscribeStateRequest.FromString(raw).group_ids), [10, 11])
        scan_wire(bytes.fromhex("a00601"), PB.ErrorDetail.DESCRIPTOR, allow_unknown=True)

    def test_reject_truncation_corruption_and_extra_data(self):
        for length in range(len(self.write)):
            with self.subTest(length=length), self.assertRaises(ValueError):
                parse_record(self.write[:length])
        for offset in range(len(self.write)):
            corrupt = bytearray(self.write)
            corrupt[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                parse_record(bytes(corrupt))
        with self.assertRaises(ValueError):
            parse_record(self.write + b"\0")
        with self.assertRaises(ValueError):
            make_record(1, 0x21, DEMO_SESSION, 0, WRITE_BODY)
        with self.assertRaises(ValueError):
            make_record(1, 0x21, ZERO_SESSION, 2, WRITE_BODY)

    def test_all_binding_boundaries(self):
        # Byte strings intentionally retain zero bytes at fragment boundaries.
        for blob_size in (0, 1, 12, 31, 55, 56, 57, 100, 127, 128):
            record = make_record(2, 0x20, DEMO_SESSION, 2,
                                 {"group_id": 100, "group_rev": 7, "state_rev": 7, "next_after": 0,
                                  "values": [{"property_id": n + 1, "bytes_value": bytes(blob_size)} for n in range(3)]}, limit=512)
            for capacity, hid in ((20, False), (185, False), (244, False), (64, True)):
                receiver = Reassembler(capacity, hid=hid)
                complete = []
                for index, packet in enumerate(split_record(record, 1, capacity, hid)):
                    result = receiver.feed(packet, index * 0.01)
                    if result is not None:
                        complete.append(result)
                self.assertEqual(complete, [record])
                self.assertEqual(parse_record(complete[0]), parse_record(record))

    def test_loss_duplicate_reordering_and_recovery(self):
        packets = split_record(self.write, 1, 20)
        self.assertGreater(len(packets), 2)
        for missing in range(len(packets)):
            receiver = Reassembler(20)
            completed = [receiver.feed(p, i * .01) for i, p in enumerate(packets) if i != missing]
            self.assertTrue(all(r is None for r in completed))
            recovered = [receiver.feed(p, 1 + i * .01)
                         for i, p in enumerate(split_record(self.write, 2, 20))]
            self.assertEqual([r for r in recovered if r is not None], [self.write])
        receiver = Reassembler(20)
        self.assertIsNone(receiver.feed(packets[0], 0))
        self.assertIsNone(receiver.feed(packets[0], 1))
        completed = [receiver.feed(p, 1 + i * .01) for i, p in enumerate(packets[1:])]
        self.assertEqual([r for r in completed if r is not None], [self.write])
        receiver = Reassembler(20)
        completed = [receiver.feed(p, i * .01) for i, p in enumerate(reversed(packets))]
        self.assertTrue(all(r is None for r in completed))

    def test_bounds_timeout_and_nonidentical_overlap(self):
        receiver = Reassembler(20)
        packets = split_record(self.write, 1, 20)
        receiver.feed(packets[0], 0)
        self.assertIsNone(receiver.feed(packets[1], 6))
        self.assertEqual(len(receiver.buffer), 0)
        receiver.feed(packets[0], 7)
        bad_duplicate = bytearray(packets[0])
        bad_duplicate[-1] ^= 1
        self.assertIsNone(receiver.feed(bytes(bad_duplicate), 8))
        self.assertEqual(len(receiver.buffer), 0)
        for packet in (SEGMENT.pack(1, 0, 65535, 12) + bytes(12),
                       SEGMENT.pack(1, 65530, 512, 12) + bytes(12),
                       SEGMENT.pack(1, 0, 100, 0)):
            self.assertIsNone(receiver.feed(packet, 9))
            self.assertEqual(len(receiver.buffer), 0)

    def test_lost_response_duplicate_retirement_and_changed_body(self):
        server = StopAndWaitReference()
        executions = []

        def execute(parsed):
            executions.append(parsed["id"])
            return 0, ({"state_rev": 8, "store_rev": 1, "uptime_ms": 100} if parsed["method"] == 2 else MUTATION)

        response = server.receive(self.write, execute)
        self.assertEqual(server.receive(self.write, execute), response)
        self.assertEqual(executions, [2])
        changed = make_record(1, 0x21, DEMO_SESSION, 2, {"guards": [{"group_id": 100, "group_rev": 7}], "entries": [{"group_id": 100, "property_id": 1, "int_value": -1200}]})
        with self.assertRaises(ValueError):
            server.receive(changed, execute)
        ping = make_record(1, 2, DEMO_SESSION, 3, {})
        server.receive(ping, execute)
        self.assertEqual(parse_record(server.receive(self.write, execute))["status"], 14)
        self.assertEqual(executions, [2, 3])
        with self.assertRaises(ValueError):
            server.receive(make_record(1, 2, DEMO_SESSION, 5, {}), execute)

    def test_busy_is_cached_and_new_id_is_a_new_attempt(self):
        server = StopAndWaitReference()
        executions = []

        def busy(parsed):
            executions.append(parsed["id"])
            return 8, {"retry_after_ms": 100}

        first = server.receive(self.write, busy)
        self.assertEqual(server.receive(self.write, busy), first)
        self.assertEqual(executions, [2])
        server.receive(make_record(1, 0x21, DEMO_SESSION, 3, WRITE_BODY), busy)
        self.assertEqual(executions, [2, 3])


    def test_semantically_equal_reencoding_is_not_a_retry(self):
        server = StopAndWaitReference()
        server.receive(self.write, lambda parsed: (0, MUTATION))
        payload = self.write[20:-4]
        reordered = payload[6:] + payload[:6]
        self.assertEqual(decode_payload(1, 0x21, 0, reordered), parse_record(self.write)["body"])
        raw = self.write[:20] + reordered
        raw += struct.pack("<I", crc32c(raw))
        with self.assertRaises(ValueError):
            server.receive(raw, lambda parsed: (0, MUTATION))

    def test_bad_payload_final_error_is_cached_without_execution(self):
        server = StopAndWaitReference()
        calls = []
        raw = HEADER.pack(1, 1, 0x21, DEMO_SESSION, 2, 1, 0) + b"\xff"
        raw += struct.pack("<I", crc32c(raw))
        def execute(parsed):
            calls.append(parsed)
            return 0, MUTATION
        error = server.receive(raw, execute)
        self.assertEqual(parse_record(error)["status"], 2)
        self.assertEqual(server.receive(raw, execute), error)
        self.assertEqual(calls, [])
        server.receive(make_record(1, 0x21, DEMO_SESSION, 3, WRITE_BODY), execute)
        self.assertEqual(len(calls), 1)

    def test_document_field_numbers_and_dispatch_match_schema(self):
        base = Path(__file__).resolve().parent
        protocol = (base / "PROTOCOL.md").read_text(encoding="utf-8")
        model = (base / "MODEL.md").read_text(encoding="utf-8")
        spectrum = (base / "SPECTRUM.md").read_text(encoding="utf-8")
        ui = (base / "UI.md").read_text(encoding="utf-8")
        field_table = r"(?m)^\|\s*(\d+)(?:，可选)?\s*\|\s*([a-z_]+)\s*\|"
        sections = [
            (protocol.split("### 9.1 HELLO", 1)[1].split("成功响应：", 1)[0], PB.HelloRequest),
            (protocol.split("### 9.1 HELLO", 1)[1].split("成功响应：", 1)[1].split("### 9.2", 1)[0], PB.HelloResponse),
            (protocol.split("## 11. 错误与反馈", 1)[1].split("| status", 1)[0], PB.ErrorDetail),
            (model.split("### 1.1 GroupDescriptor", 1)[1].split("### 1.2", 1)[0], PB.GroupDescriptor),
            (model.split("### 1.2 PropertyDescriptor", 1)[1].split("## 2.", 1)[0], PB.PropertyDescriptor),
            (spectrum.split("### 2.1 SpectrumDescriptor", 1)[1].split("### 2.2", 1)[0], PB.SpectrumDescriptor),
            (spectrum.split("## 4. SPECTRUM_SAMPLE", 1)[1].split("### 4.1", 1)[0], PB.SpectrumSample),
            (ui.split("### 5.1", 1)[1].split("### 5.2", 1)[0], PB.GetUiInfoResponse),
            (ui.split("Request 为 ReadUiChunkRequest：", 1)[1].split("Response 为", 1)[0], PB.ReadUiChunkRequest),
            (ui.split("Response 为 ReadUiChunkResponse：", 1)[1].split("data 是", 1)[0], PB.ReadUiChunkResponse),
        ]
        for section, cls in sections:
            actual = {name: int(number) for number, name in re.findall(field_table, section)}
            expected = {field.name: field.number for field in cls.DESCRIPTOR.fields}
            self.assertEqual(actual, expected, cls.DESCRIPTOR.full_name)
        for method, (request, response) in RPC.items():
            row = next(line for line in protocol.splitlines() if line.startswith(f"| `0x{method:04x}`"))
            cells = [cell.strip() for cell in row.strip("|").split("|")]
            self.assertEqual(cells[2:4], [request, response], f"method 0x{method:04x}")

    def test_spectrum_paging_and_structural_bounds(self):
        frequencies = [0] + list(range(0xFFFFFFFF - 255, 0xFFFFFFFF))
        offset, collected = 0, []
        while True:
            page = frequency_page(1, frequencies, offset, 128, 512)
            record = make_record(2, 0x61, DEMO_SESSION, 2, page, limit=512)
            parsed = parse_record(record)["body"]
            self.assertEqual(parsed.offset, len(collected))
            collected.extend(parsed.frequencies_millihz)
            if parsed.next_offset == 0:
                break
            self.assertLess(len(parsed.frequencies_millihz), 128)
            offset = parsed.next_offset
        self.assertEqual(collected, frequencies)
        for table in ([10, 10], [20, 10], [-1, 10], [0x100000000]):
            with self.assertRaises(ValueError):
                frequency_page(1, table, 0, 128, 512)
        for values in ([], [0] * 129):
            with self.assertRaises(ValueError):
                encode_payload(4, 0x8003, 0, dict(spectrum_id=1, subscription_id=23,
                    frame_id=1, captured_at_ms=0, first_bin=0, levels=values))
        with self.assertRaises(ValueError):
            validate_message(PB.SubscribeSpectrumRequest(spectrum_id=1, enabled=False, interval_ms=50))
        with self.assertRaises(ValueError):
            validate_message(PB.SubscribeSpectrumResponse(spectrum_id=1, enabled=False,
                actual_interval_ms=0, subscription_id=23, chunk_points=0))
        with self.assertRaises(ValueError):
            validate_message(PB.SpectrumDescriptor(**dict(SPECTRUM_DESCRIPTOR, point_count=4097)))

    def test_spectrum_worst_case_capacity_and_full_frame_boundaries(self):
        for count in (1, 128, 129, 256, 4096):
            for minimum, maximum in ((-1200, 0), (-0x80000000, 0x7FFFFFFF)):
                descriptor, subscription = spectrum_fixture(count, minimum, maximum, 0xFFFFFFFF)
                assembler = SpectrumAssembler(descriptor, subscription, 0xFFFFFFFF)
                blocks = spectrum_blocks(descriptor, subscription, 0xFFFFFFFF, 0xFFFFFFFF)
                rendered = []
                for index, block in enumerate(blocks):
                    record = make_record(4, 0x8003, DEMO_SESSION, index + 1, block, limit=512)
                    result = assembler.feed(parse_record(record)["body"], index * .001)
                    self.assertLessEqual(len(assembler.buffer), count)
                    if result is not None:
                        rendered.append(result)
                self.assertEqual(rendered, [[minimum if i % 2 == 0 else maximum for i in range(count)]])
                self.assertEqual(assembler.buffer, [])

    def test_spectrum_all_transports_and_duplicate_sample_records(self):
        descriptor, subscription = spectrum_fixture()
        blocks = spectrum_blocks(descriptor, subscription)
        first = make_record(4, 0x8003, DEMO_SESSION, 1, blocks[0], limit=512)
        meter = make_record(4, 0x8002, DEMO_SESSION, 2,
            {"uptime_ms": 123456, "values": [{"group_id": 500, "property_id": 1, "int_value": -1250}]})
        last = make_record(4, 0x8003, DEMO_SESSION, 3, blocks[1], limit=512)
        # Duplicates are filtered by the common Sample-id layer before dispatch;
        # the meter record between blocks does not break spectrum assembly.
        for capacity, hid in ((20, False), (185, False), (64, True), (None, False)):
            assembler = SpectrumAssembler(descriptor, subscription, 23)
            receiver = Reassembler(capacity, hid=hid) if capacity else None
            highest, complete = 0, []
            for transfer, raw in enumerate((first, first, meter, last, last), 1):
                received = raw if receiver is None else None
                if receiver:
                    for packet in split_record(raw, transfer, capacity, hid):
                        result = receiver.feed(packet, transfer * .01)
                        if result is not None:
                            received = result
                parsed = parse_record(received)
                if parsed["id"] <= highest:
                    continue
                highest = parsed["id"]
                if parsed["method"] == 0x8003:
                    result = assembler.feed(parsed["body"], transfer * .01)
                    if result is not None:
                        complete.append(result)
            self.assertEqual(len(complete), 1)
            self.assertEqual(len(complete[0]), 256)

    def test_spectrum_missing_blocks_recover_on_next_frame(self):
        descriptor, subscription = spectrum_fixture(257)
        blocks = spectrum_blocks(descriptor, subscription)
        for missing in range(len(blocks)):
            assembler = SpectrumAssembler(descriptor, subscription, 23)
            for index, block in enumerate(blocks):
                if index != missing:
                    self.assertIsNone(assembler.feed(block, index * .01))
            results = [assembler.feed(block, 1 + index * .01) for index, block
                       in enumerate(spectrum_blocks(descriptor, subscription, frame=2))]
            self.assertEqual(sum(value is not None for value in results), 1)
            self.assertEqual(len(results[-1]), 257)

    def test_spectrum_bad_order_overlap_timestamp_and_values(self):
        descriptor, subscription = spectrum_fixture(257)
        blocks = spectrum_blocks(descriptor, subscription)
        bad_time = PB.SpectrumSample()
        bad_time.CopyFrom(blocks[1])
        bad_time.captured_at_ms += 1
        bad_value = PB.SpectrumSample()
        bad_value.CopyFrom(blocks[1])
        bad_value.levels[0] = descriptor.min - 1
        bad_size = PB.SpectrumSample()
        bad_size.CopyFrom(blocks[1])
        del bad_size.levels[-1]
        for sequence in (list(reversed(blocks)), [blocks[0], blocks[0], *blocks[1:]],
                         [blocks[0], bad_time, blocks[2]], [blocks[0], bad_value, blocks[2]],
                         [blocks[0], bad_size, blocks[2]]):
            assembler = SpectrumAssembler(descriptor, subscription, 23)
            for index, block in enumerate(sequence):
                self.assertIsNone(assembler.feed(block, index * .01))
            self.assertEqual(assembler.buffer, [])

    def test_spectrum_timeout_old_subscription_and_timestamp_wrap(self):
        descriptor, subscription = spectrum_fixture()
        assembler = SpectrumAssembler(descriptor, subscription, 23)
        first, last = spectrum_blocks(descriptor, subscription, captured=0xFFFFFFFE)
        assembler.feed(first, 0)
        assembler.expire(2)
        self.assertEqual(assembler.buffer, [])
        self.assertIsNone(assembler.feed(first, 2.1))  # expired frame cannot restart
        self.assertIsNone(assembler.feed(last, 2.2))
        fresh = spectrum_blocks(descriptor, subscription, frame=2, captured=1)
        assembler.feed(fresh[0], 3)
        self.assertIsNone(assembler.feed(last, 3.01))  # old frame cannot clear fresh frame
        _, old_subscription = spectrum_fixture(token=22)
        for block in spectrum_blocks(descriptor, old_subscription, frame=99):
            self.assertIsNone(assembler.feed(block, 3.02))
        self.assertEqual(len(assembler.feed(fresh[1], 3.03)), 256)
        self.assertIsNone(assembler.feed(fresh[0], 3.04))  # completed frame cannot restart

    def test_spectrum_subscription_retry_does_not_restart(self):
        server, changes = StopAndWaitReference(), []
        def execute(parsed):
            changes.append(parsed["id"])
            request = parsed["body"]
            return 0, dict(spectrum_id=request.spectrum_id, enabled=request.enabled,
                actual_interval_ms=100 if request.enabled else 0,
                subscription_id=parsed["id"] if request.enabled else 0,
                chunk_points=128 if request.enabled else 0)
        start = make_record(1, 0x62, DEMO_SESSION, 2,
                            dict(spectrum_id=1, enabled=True, interval_ms=50))
        response = server.receive(start, execute)
        self.assertEqual(server.receive(start, execute), response)
        self.assertEqual(changes, [2])
        close = make_record(1, 0x62, DEMO_SESSION, 3,
                            dict(spectrum_id=1, enabled=False, interval_ms=0))
        self.assertFalse(parse_record(server.receive(close, execute))["body"].enabled)
        self.assertEqual(parse_record(server.receive(start, execute))["status"], 14)
        self.assertEqual(changes, [2, 3])


def write_vectors():
    nonce = bytes.fromhex("1020304050607080")
    definitions = [
        ("hello_ble_request", 1, 1, ZERO_SESSION, 1,
         {"hello_nonce": nonce, "max_record": 512, "requested_features": 15, "ble_value_capacity": 20}, 0),
        ("hello_ble_response", 2, 1, DEMO_SESSION, 1,
         {"hello_nonce": nonce, "device_id": bytes.fromhex("00112233445566778899aabbccddeeff"),
          "boot_id": bytes.fromhex("1112131415161718"), "model_id": bytes.fromhex("ffeeddccbbaa99887766554433221100"),
          "max_record": 512, "selected_features": 15, "max_write_entries": 16, "max_write_groups": 8,
          "state_rev": 7, "store_rev": 1, "ble_value_capacity": 20}, 0),
        ("write_gain_request", 1, 0x21, DEMO_SESSION, 2, WRITE_BODY, 0),
        ("write_gain_response", 2, 0x21, DEMO_SESSION, 2, MUTATION, 0),
        ("write_conflict_response", 2, 0x21, DEMO_SESSION, 2, {"groups": [{"group_id": 100, "group_rev": 9}]}, 6),
        ("ping_request", 1, 2, DEMO_SESSION, 3, {}, 0),
        ("state_invalidated", 3, 0x8001, DEMO_SESSION, 1,
         {"state_rev": 8, "groups": [{"group_id": 100, "group_rev": 8}], "all_subscribed_groups": False, "store_rev": 1}, 0),
        ("meter_sample", 4, 0x8002, DEMO_SESSION, 1,
         {"uptime_ms": 123456, "values": [{"group_id": 500, "property_id": 1, "int_value": -1250}]}, 0),
        ("write_zero_request", 1, 0x21, DEMO_SESSION, 2,
         {"guards": [{"group_id": 100, "group_rev": 7}], "entries": [{"group_id": 100, "property_id": 1, "int_value": 0}]}, 0),
        ("write_false_request", 1, 0x21, DEMO_SESSION, 2,
         {"guards": [{"group_id": 100, "group_rev": 7}], "entries": [{"group_id": 100, "property_id": 3, "bool_value": False}]}, 0),
        ("get_info_with_spectrum", 2, 3, DEMO_SESSION, 2,
         dict(vendor="UCP Demo", product="Audio Controller", firmware="1.0-draft",
              serial="DEMO001", max_sessions=2, group_count=16, preset_slot_count=4, spectrum_count=1), 0),
        ("list_spectra_request", 1, 0x60, DEMO_SESSION, 3,
         dict(after_spectrum_id=0, limit=16), 0),
        ("list_spectra_response", 2, 0x60, DEMO_SESSION, 3,
         dict(spectra=[SPECTRUM_DESCRIPTOR], next_after=0), 0),
        ("spectrum_start_request", 1, 0x62, DEMO_SESSION, 23,
         dict(spectrum_id=1, enabled=True, interval_ms=50), 0),
        ("spectrum_start_response", 2, 0x62, DEMO_SESSION, 23,
         dict(spectrum_id=1, enabled=True, actual_interval_ms=100, subscription_id=23, chunk_points=128), 0),
        ("spectrum_sample_first", 4, 0x8003, DEMO_SESSION, 105,
         dict(spectrum_id=1, subscription_id=23, frame_id=1, captured_at_ms=123456,
              first_bin=0, levels=[-635, -582, -410, -367] * 32), 0),
        ("spectrum_sample_last", 4, 0x8003, DEMO_SESSION, 106,
         dict(spectrum_id=1, subscription_id=23, frame_id=1, captured_at_ms=123456,
              first_bin=128, levels=[-400, -500, -600, -700] * 32), 0),
        ("spectrum_stop_request", 1, 0x62, DEMO_SESSION, 24,
         dict(spectrum_id=1, enabled=False, interval_ms=0), 0),
        ("spectrum_stop_response", 2, 0x62, DEMO_SESSION, 24,
         dict(spectrum_id=1, enabled=False, actual_interval_ms=0, subscription_id=0, chunk_points=0), 0),
    ]
    frequencies = [20000 + index * 78000 for index in range(256)]
    offset, identity = 0, 4
    while True:
        page = frequency_page(1, frequencies, offset, 128, 512)
        definitions.extend([
            (f"spectrum_frequencies_request_{offset}", 1, 0x61, DEMO_SESSION, identity,
             dict(spectrum_id=1, offset=offset, limit=128), 0),
            (f"spectrum_frequencies_response_{offset}", 2, 0x61, DEMO_SESSION, identity, page, 0),
        ])
        if page.next_offset == 0:
            break
        offset, identity = page.next_offset, identity + 1
    base = Path(__file__).resolve().parent
    built = base / 'examples/ui-built'
    ui_meta = parse_json((built / 'ui.meta.json').read_bytes())
    ui_packed = (built / 'ui.json.gz').read_bytes()
    ui_info = make_ui_info(ui_meta, 512)
    definitions.extend([
        ('ui_info_request', 1, 0x70, DEMO_SESSION, 2, {}, 0),
        ('ui_info_response', 2, 0x70, DEMO_SESSION, 2, ui_info, 0),
    ])
    offset, identity = 0, 3
    while offset < len(ui_packed):
        request = PB.ReadUiChunkRequest(ui_id=ui_info.ui_id, offset=offset,
                                       length=min(ui_info.max_chunk_bytes, len(ui_packed)-offset))
        response = read_ui_chunk(ui_packed, ui_info, request)
        definitions.extend([
            (f'ui_chunk_request_{offset}', 1, 0x71, DEMO_SESSION, identity, request, 0),
            (f'ui_chunk_response_{offset}', 2, 0x71, DEMO_SESSION, identity, response, 0),
        ])
        offset += len(response.data)
        identity += 1
    definitions.append(('ui_chunk_resource_conflict', 2, 0x71, DEMO_SESSION, identity,
                        dict(field_path='ui_id'), 6))
    vectors = []
    for index, (name, kind, method, session, identity, body, status) in enumerate(definitions, 1):
        raw = make_record(kind, method, session, identity, body, status, 512)
        message = parse_record(raw)["body"]
        vectors.append({"name": name, "kind": kind, "method": method, "session_hex": session.hex(),
                        "id": identity, "status": status, "payload_type": message.DESCRIPTOR.full_name,
                        "body_diagnostic": MessageToDict(message, preserving_proto_field_name=True),
                        "payload_bytes": len(raw)-24, "payload_hex": raw[20:-4].hex(),
                        "record_bytes": len(raw), "record_hex": raw.hex(),
                        "crc32c_value_hex": f"{crc32c(raw[:-4]):08x}", "crc32c_le_hex": raw[-4:].hex(),
                        "websocket_binary_message_hex": raw.hex(),
                        "ble_m20_segments_hex": [p.hex() for p in split_record(raw, index, 20)],
                        "hid_data64_reports_hex": [p.hex() for p in split_record(raw, index, 64, True)]})
    output = {"protocol": "UCP 1.0-draft", "payload_encoding": "protobuf", "schema": "ucp.proto",
              "header_bytes": 20, "crc_bytes": 4, "minimum_record_bytes": 24, "segment_header_bytes": 8,
              "notes": ["Independent scenarios, not a chronological session.",
                        "body_diagnostic is JSON only; its bytes fields use ProtoJSON base64 for display, never on wire.",
                        "HID arrays have 64 data bytes; hidapi write adds a leading 00 API byte.",
                        "BLE HELLO bodies are semantically valid only on BLE; HID packing illustrates framing."],
              "crc_check": {"ascii": "123456789", "value_hex": "e3069283"}, "vectors": vectors}
    base = Path(__file__).resolve().parent
    (base / "wire_vectors.json").write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    request = next(v for v in vectors if v["name"] == "write_gain_request")
    response = next(v for v in vectors if v["name"] == "write_gain_response")
    doc = (base / "PROTOCOL.md").read_text(encoding="utf-8")
    begin, end = "<!-- WIRE_EXAMPLE_BEGIN -->", "<!-- WIRE_EXAMPLE_END -->"
    a, b = doc.index(begin) + len(begin), doc.index(end)
    block = (f"\n\n完整 Record（{request['record_bytes']} bytes）：\n\n```text\n{request['record_hex']}\n```\n\n"
             f"成功响应为 {response['record_bytes']} bytes。\n\n"
             "| 绑定 | 请求分片数 | 请求与成功响应合计 |\n|---|---:|---:|\n"
             f"| HID，64-byte Report 数据 | {len(request['hid_data64_reports_hex'])} | {len(request['hid_data64_reports_hex']) + len(response['hid_data64_reports_hex'])} 份 Report |\n"
             f"| BLE，M=20 | {len(request['ble_m20_segments_hex'])} | {len(request['ble_m20_segments_hex']) + len(response['ble_m20_segments_hex'])} 次 Characteristic value 传输 |\n"
             "| BLE，M=185 | 1 | 2 次 Characteristic value 传输 |\n| WebSocket | 无应用层分片 | 2 条 binary message |\n\n")
    (base / "PROTOCOL.md").write_text(doc[:a] + block + doc[b:], encoding="utf-8")
    doc = (base / "SPECTRUM.md").read_text(encoding="utf-8")
    begin, end = "<!-- SPECTRUM_WIRE_BEGIN -->", "<!-- SPECTRUM_WIRE_END -->"
    a, b = doc.index(begin) + len(begin), doc.index(end)
    block = ("\n\n以下统计由参考脚本从 ucp.proto 生成；完整 Payload/Record/CRC 见 wire_vectors.json。\n\n"
             "| 示例 | Payload bytes | Record bytes | HID Reports | BLE M=20 分片 |\n"
             "|---|---:|---:|---:|---:|\n")
    for name in ("spectrum_start_request", "spectrum_start_response",
                 "spectrum_sample_first", "spectrum_sample_last", "spectrum_stop_response"):
        item = next(v for v in vectors if v["name"] == name)
        block += (f"| {name} | {item['payload_bytes']} | {item['record_bytes']} | "
                  f"{len(item['hid_data64_reports_hex'])} | {len(item['ble_m20_segments_hex'])} |\n")
    block += ("\n示例频率表为 256 个设备预置频率（20…19910 Hz），vectors 包含所有分页；"
              "仅作为演示数据，产品上位机从设备读取，不按该示例公式计算频率。\n\n")
    (base / "SPECTRUM.md").write_text(doc[:a] + block + doc[b:], encoding="utf-8")
    return vectors


if __name__ == "__main__":
    from ui_tests import UiTests
    suite = unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(WireTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(UiTests)])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        raise SystemExit(1)
    vectors = write_vectors()
    print(f"Compiled ucp.proto; generated {len(vectors)} Protobuf vectors and updated documentation.")
