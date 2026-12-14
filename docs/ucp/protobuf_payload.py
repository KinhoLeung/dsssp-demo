"""Compile ucp.proto and validate Payload structure for reference_codec.py.

Requires protobuf and grpcio-tools. Business state/DSP constraints are not
implemented here. This is a reference, not a production C or Dart SDK.
"""
import importlib.util
import sys
import tempfile
from pathlib import Path
from google.protobuf.descriptor import FieldDescriptor as FD
from grpc_tools import protoc

BASE = Path(__file__).resolve().parent
GENERATED = tempfile.TemporaryDirectory(prefix="ucp-proto-")
if protoc.main(["protoc", f"-I{BASE}", f"--python_out={GENERATED.name}", str(BASE / "ucp.proto")]):
    raise RuntimeError("ucp.proto compilation failed")
SPEC = importlib.util.spec_from_file_location("ucp_pb2", Path(GENERATED.name) / "ucp_pb2.py")
PB = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = PB
SPEC.loader.exec_module(PB)

RPC = {
    1: ("HelloRequest", "HelloResponse"), 2: ("Empty", "PingResponse"),
    3: ("Empty", "GetInfoResponse"), 0x10: ("ListGroupsRequest", "ListGroupsResponse"),
    0x11: ("DescribeGroupRequest", "DescribeGroupResponse"),
    0x12: ("ListChoicesRequest", "ListChoicesResponse"),
    0x20: ("ReadGroupRequest", "ReadGroupResponse"),
    0x21: ("WriteRequest", "MutationResponse"),
    0x22: ("ResetPropertiesRequest", "MutationResponse"),
    0x30: ("SubscribeStateRequest", "SubscribeStateResponse"),
    0x40: ("ListPresetsRequest", "ListPresetsResponse"),
    0x41: ("PresetSaveRequest", "PresetSaveResponse"),
    0x42: ("PresetLoadRequest", "PresetLoadResponse"),
    0x43: ("PresetRenameRequest", "PresetRenameResponse"),
    0x44: ("SaveSettingsRequest", "SaveSettingsResponse"),
    0x50: ("SubscribeMetersRequest", "SubscribeMetersResponse"),
    0x60: ("ListSpectraRequest", "ListSpectraResponse"),
    0x61: ("ReadSpectrumFrequenciesRequest", "ReadSpectrumFrequenciesResponse"),
    0x62: ("SubscribeSpectrumRequest", "SubscribeSpectrumResponse"),
    0x70: ("Empty", "GetUiInfoResponse"),
    0x71: ("ReadUiChunkRequest", "ReadUiChunkResponse"),
}
REPORTS = {(3, 0x8001): "StateInvalidated", (4, 0x8002): "MeterSample",
           (4, 0x8003): "SpectrumSample"}
OPTIONAL = {
    "GroupDescriptor": {"parent_group_id"},
    "PropertyDescriptor": {"unit", "decimal_exp", "min", "max", "step", "default_value", "max_bytes", "choice_count"},
    "HelloRequest": {"ble_value_capacity"}, "HelloResponse": {"ble_value_capacity"},
    "ReadGroupRequest": {"expected_group_rev"}, "ListPresetsRequest": {"expected_store_rev"},
    "WriteRequest": {"validate_only"}, "ResetPropertiesRequest": {"validate_only"},
    "ErrorDetail": {"field_path", "retry_after_ms", "detail_code", "required_record_bytes", "hello_nonce"},
}

def message_class(kind, method, status=0):
    if kind == 2 and status:
        return PB.ErrorDetail
    if kind in (1, 2) and method in RPC:
        return getattr(PB, RPC[method][kind - 1])
    if (kind, method) in REPORTS:
        return getattr(PB, REPORTS[kind, method])
    raise ValueError("no known payload schema")

def read_varint(data, offset):
    value = 0
    for i in range(10):
        if offset >= len(data):
            raise ValueError("truncated varint")
        byte = data[offset]
        offset += 1
        if i == 9 and byte > 1:
            raise ValueError("varint overflow")
        value |= (byte & 127) << (7 * i)
        if not byte & 128:
            return value, offset
    raise ValueError("varint overflow")

def check_scalar(field, value):
    if field.type not in (FD.TYPE_UINT32, FD.TYPE_SINT32, FD.TYPE_BOOL, FD.TYPE_ENUM):
        raise ValueError("unsupported scalar type")
    if value > 0xFFFFFFFF or (field.type == FD.TYPE_BOOL and value not in (0, 1)):
        raise ValueError("scalar outside wire domain")

def scan_wire(data, descriptor, allow_unknown=False, depth=1, budget=None):
    """Scan before generated decoding can merge duplicate or drop unknown fields."""
    if depth > 8:
        raise ValueError("message depth")
    if budget is None:
        budget = [0]
    position, seen, oneofs, counts = 0, set(), set(), {}
    while position < len(data):
        tag, position = read_varint(data, position)
        number, wire = tag >> 3, tag & 7
        if not 1 <= number <= 0x1FFFFFFF or wire not in (0, 1, 2, 5):
            raise ValueError("invalid tag/wire type")
        budget[0] += 1
        if budget[0] > 1024:
            raise ValueError("field-value budget")
        field = descriptor.fields_by_number.get(number)
        if field is None and not allow_unknown:
            raise ValueError("unknown request field")
        if field is not None:
            if not field.is_repeated:
                if number in seen:
                    raise ValueError("duplicate singular")
                seen.add(number)
            if field.containing_oneof is not None:
                group = field.containing_oneof.name
                if group in oneofs:
                    raise ValueError("duplicate oneof")
                oneofs.add(group)
            expected = 2 if field.type in (FD.TYPE_STRING, FD.TYPE_BYTES, FD.TYPE_MESSAGE) else 0
            if wire != expected and not (field.is_repeated and expected == 0 and wire == 2):
                raise ValueError("schema wire type mismatch")
        if wire == 0:
            scalar, position = read_varint(data, position)
            if field is not None:
                check_scalar(field, scalar)
            elements = 1
        else:
            if wire == 2:
                size, position = read_varint(data, position)
            else:
                size = 8 if wire == 1 else 4
            if size > len(data) - position:
                raise ValueError("truncated value")
            value = data[position:position + size]
            position += size
            elements = 1
            if field is not None:
                if field.type == FD.TYPE_MESSAGE:
                    scan_wire(value, field.message_type, allow_unknown, depth + 1, budget)
                elif field.type == FD.TYPE_STRING:
                    value.decode("utf-8", errors="strict")
                elif field.type != FD.TYPE_BYTES:
                    j, elements = 0, 0
                    while j < len(value):
                        scalar, j = read_varint(value, j)
                        check_scalar(field, scalar)
                        elements += 1
                        budget[0] += 1
                        if budget[0] > 1024:
                            raise ValueError("packed field-value budget")
        if field is not None and field.is_repeated:
            counts[number] = counts.get(number, 0) + elements
            if counts[number] > 128:
                raise ValueError("repeated count")

def validate_message(message):
    """Presence/common string bounds. Not a complete per-method business validator."""
    desc = message.DESCRIPTOR
    if "value" in desc.oneofs_by_name and message.WhichOneof("value") is None:
        raise ValueError("value oneof unset")
    for field in desc.fields:
        if field.is_repeated:
            values = getattr(message, field.name)
            if len(values) > 128:
                raise ValueError("repeated count")
        elif field.containing_oneof and field.containing_oneof.name == "value":
            if message.WhichOneof("value") != field.name:
                continue
            values = [getattr(message, field.name)]
        else:
            if not message.HasField(field.name):
                if field.name not in OPTIONAL.get(desc.name, set()):
                    raise ValueError(f"missing {desc.name}.{field.name}")
                continue
            values = [getattr(message, field.name)]
        for value in values:
            if field.type == FD.TYPE_MESSAGE:
                validate_message(value)
            elif field.type in (FD.TYPE_STRING, FD.TYPE_BYTES):
                raw = value.encode("utf-8") if field.type == FD.TYPE_STRING else value
                limit = {"label_key": 48, "key": 48, "path": 96, "unit": 16, "name": 48,
                         "vendor": 48, "product": 48, "firmware": 48, "serial": 48,
                         "field_path": 64}.get(field.name, 128)
                exact = {"hello_nonce": 8, "device_id": 16, "boot_id": 8, "model_id": 16}.get(field.name)
                if field.name == "ui_id":
                    exact = 32
                if desc.name == "ReadUiChunkResponse" and field.name == "data":
                    limit = 1024
                if len(raw) > limit or (exact is not None and len(raw) != exact):
                    raise ValueError("string/bytes length")
    validate_spectrum_fields(message)
    validate_ui_fields(message)


def validate_ui_fields(message):
    """Local wire bounds; cross-check resource identity and negotiated L separately."""
    name = message.DESCRIPTOR.name
    valid = True
    if name == "GetUiInfoResponse":
        valid = (message.ui_schema_version >= 1 and message.compression == 1 and
                 1 <= message.compressed_size <= 65536 and
                 1 <= message.uncompressed_size <= 524288 and
                 1 <= message.max_chunk_bytes <= 1024)
    elif name == "ReadUiChunkRequest":
        valid = message.offset < 65536 and 1 <= message.length <= 1024
    elif name == "ReadUiChunkResponse":
        valid = 1 <= len(message.data) <= 1024 and message.offset + len(message.data) <= 65536
    if not valid:
        raise ValueError(f"invalid {name} fields")


def validate_spectrum_fields(message):
    """Local spectrum bounds only; model/session-dependent checks are separate."""
    name = message.DESCRIPTOR.name
    def require(condition):
        if not condition:
            raise ValueError(f"invalid {name} fields")
    if name == "GetInfoResponse":
        require(message.spectrum_count <= 16)
    if name in {"SpectrumDescriptor", "ReadSpectrumFrequenciesRequest",
                "ReadSpectrumFrequenciesResponse", "SubscribeSpectrumRequest",
                "SubscribeSpectrumResponse", "SpectrumSample"}:
        require(1 <= message.spectrum_id <= 65535)
    if name == "SpectrumDescriptor":
        import re
        require(re.fullmatch(r"[a-z0-9_-]+(?:/[a-z0-9_-]+)*", message.path) is not None)
        require(message.label_key.isascii())
        require(1 <= message.point_count <= 4096 and message.unit == "dBFS")
        require(-6 <= message.decimal_exp <= 0 and message.min < message.max)
        require(20 <= message.min_interval_ms <= 5000)
        require(message.ByteSize() <= 232)
    elif name == "ListSpectraRequest":
        require(message.after_spectrum_id <= 65535 and 1 <= message.limit <= 16)
    elif name == "ListSpectraResponse":
        ids = [item.spectrum_id for item in message.spectra]
        require(len(ids) <= 16 and all(a < b for a, b in zip(ids, ids[1:])))
        require(message.next_after == 0 or (bool(ids) and message.next_after == ids[-1]))
    elif name == "ReadSpectrumFrequenciesRequest":
        require(message.offset < 4096 and 1 <= message.limit <= 128)
    elif name == "ReadSpectrumFrequenciesResponse":
        values = message.frequencies_millihz
        require(1 <= len(values) <= 128 and message.offset + len(values) <= 4096)
        require(all(a < b for a, b in zip(values, values[1:])))
        require(message.offset == 0 or values[0] > 0)
        require(message.next_offset in (0, message.offset + len(values)))
    elif name == "SubscribeSpectrumRequest":
        require(20 <= message.interval_ms <= 5000 if message.enabled else message.interval_ms == 0)
    elif name == "SubscribeSpectrumResponse":
        if message.enabled:
            require(20 <= message.actual_interval_ms <= 5000)
            require(message.subscription_id >= 2 and 1 <= message.chunk_points <= 128)
        else:
            require(message.actual_interval_ms == message.subscription_id == message.chunk_points == 0)
    elif name == "SpectrumSample":
        require(message.subscription_id >= 2 and message.frame_id >= 1)
        require(1 <= len(message.levels) <= 128 and message.first_bin + len(message.levels) <= 4096)

def decode_payload(kind, method, status, payload):
    cls = message_class(kind, method, status)
    scan_wire(payload, cls.DESCRIPTOR, allow_unknown=kind != 1)
    message = cls.FromString(payload)
    validate_message(message)
    return message

def encode_payload(kind, method, status, body):
    cls = message_class(kind, method, status)
    message = body if isinstance(body, cls) else cls(**body)
    validate_message(message)
    result = message.SerializeToString()
    decode_payload(kind, method, status, result)
    return result
