"""UI build/validation and bounded asset-transfer reference, not a Flutter renderer.

JSON syntax uses Python's parser after lexical removal of JSONC comments.
Structure uses ui.schema.json through Ajv; binding checks use a descriptor projection.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
from pathlib import Path
import subprocess
import zlib

from protobuf_payload import PB, validate_message

BASE = Path(__file__).resolve().parent
MAX_COMPRESSED, MAX_PLAIN, MAX_SOURCE = 65536, 524288, 1048576


def parse_json(source, comments=False):
    """JSONC v1 permits // and /* */ comments; trailing commas remain invalid."""
    if isinstance(source, bytes):
        source = source.decode('utf-8', errors='strict')
    if len(source.encode('utf-8')) > (MAX_SOURCE if comments else MAX_PLAIN):
        raise ValueError('JSON source size')
    out, position, depth = [], 0, 0
    while position < len(source):
        char = source[position]
        if char == '"':
            start = position
            position += 1
            while position < len(source):
                if source[position] == '\\':
                    position += 2
                elif source[position] == '"':
                    position += 1
                    break
                else:
                    position += 1
            out.append(source[start:position])
            continue
        if comments and source.startswith('//', position):
            end = source.find('\n', position + 2)
            position = len(source) if end < 0 else end
            out.append(' ')
            continue
        if comments and source.startswith('/*', position):
            end = source.find('*/', position + 2)
            if end < 0:
                raise ValueError('unterminated JSONC comment')
            out.append(' ' + '\n' * source[position:end + 2].count('\n'))
            position = end + 2
            continue
        if char in '[{':
            depth += 1
            if depth > 40:
                raise ValueError('JSON structural depth')
        elif char in ']}':
            depth -= 1
        out.append(char)
        position += 1
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('duplicate JSON key: ' + key)
            result[key] = value
        return result
    def integer(text):
        if len(text) > 11:
            raise ValueError('JSON integer size')
        value = int(text)
        if not -0x80000000 <= value <= 0xFFFFFFFF:
            raise ValueError('JSON integer range')
        return value
    def forbidden(text):
        raise ValueError('non-integer/non-finite JSON number: ' + text)
    document = json.loads(''.join(out), object_pairs_hook=pairs,
                          parse_int=integer, parse_float=forbidden, parse_constant=forbidden)
    # Also rejects unpaired Unicode surrogates accepted by some JSON decoders.
    json.dumps(document, ensure_ascii=False, allow_nan=False).encode('utf-8', errors='strict')
    return document


def validate_document(document, model):
    """Return dependency addresses after structural and semantic validation.

    model is a projection of ALREADY validated device descriptors, not firmware.
    Runtime must additionally compare it with HELLO and actual discovered resources.
    """
    raw = json.dumps(document, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
    if len(raw) > MAX_PLAIN:
        raise ValueError('UI document size')
    # Parse first to enforce the same numeric, UTF-8 and structural-depth contract.
    parse_json(raw)
    result = subprocess.run(['node', str(BASE / 'ui_validate.cjs')], input=raw,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
    if result.returncode:
        raise ValueError('UI schema: ' + result.stderr.decode('utf-8', errors='replace')[:1500])
    if document['model_id'] != model['model_id']:
        raise ValueError('UI/model mismatch')
    groups = {group['group_id']: group for group in model['groups']}
    spectra = {item['spectrum_id'] for item in model.get('spectra', [])}
    if len(groups) != len(model['groups']) or len(spectra) != len(model.get('spectra', [])):
        raise ValueError('duplicate model resource')
    props = {}
    for gid, group in groups.items():
        for prop in group['properties']:
            address = gid, prop['property_id']
            if address in props:
                raise ValueError('duplicate model property')
            props[address] = prop
    used_groups, meters, used_spectra, ids = set(), set(), set(), set()
    total_nodes = 0
    def feature(bit):
        if not model['features'] & (1 << bit):
            raise ValueError('required device feature: ' + str(bit))
    def property_at(binding, expected=None, write=False, meter=False):
        address = binding['group_id'], binding['property_id']
        if address not in props:
            raise ValueError('unknown binding: ' + str(address))
        prop, group = props[address], groups[address[0]]
        if expected and prop['type'] not in expected:
            raise ValueError('binding type mismatch: ' + str(address))
        if write and prop['access'] != 'read_write':
            raise ValueError('read-only binding: ' + str(address))
        if (group['scope'] == 'meter') != meter:
            raise ValueError('binding scope mismatch: ' + str(address))
        (meters if meter else used_groups).add(address if meter else address[0])
        return prop
    def condition(value):
        prop = property_at(value['binding'], {'bool', 'int', 'enum', 'text'})
        literal = value['value']
        expected = {'bool': bool, 'int': int, 'enum': int, 'text': str}[prop['type']]
        if type(literal) is not expected:
            raise ValueError('condition type mismatch')
        if prop['type'] == 'enum' and literal not in prop['choices']:
            raise ValueError('unknown condition enum')
        if prop['type'] == 'int' and not prop['min'] <= literal <= prop['max']:
            raise ValueError('condition integer range')
        if prop['type'] == 'text' and len(literal.encode('utf-8')) > prop['max_bytes']:
            raise ValueError('condition text length')
    def visit(item, level=1):
        nonlocal total_nodes
        total_nodes += 1
        if level > 16 or total_nodes > 1024 or item['id'] in ids:
            raise ValueError('UI tree depth/count/duplicate ID')
        ids.add(item['id'])
        for key in ('title', 'label', 'text'):
            if key in item and len(item[key].encode('utf-8')) > (2048 if key == 'text' else 192):
                raise ValueError('UI text UTF-8 length')
        for key in ('visible_when', 'enabled_when'):
            if key in item:
                condition(item[key])
        kind = item.get('type', 'page')
        scalar = {'slider': 'int', 'number': 'int', 'switch': 'bool', 'select': 'enum', 'text_input': 'text'}
        if kind in scalar:
            prop = property_at(item['binding'], {scalar[kind]}, write=True)
            if kind == 'slider' and item.get('scale', 'linear') == 'log' and prop['min'] <= 0:
                raise ValueError('log slider requires positive range')
        elif kind == 'value':
            property_at(item['binding'], {'bool', 'int', 'enum', 'text'})
        elif kind == 'meter':
            feature(1)
            property_at(item['binding'], {'int'}, meter=True)
        elif kind == 'spectrum':
            feature(2)
            if item['spectrum_id'] not in spectra:
                raise ValueError('unknown spectrum binding')
            used_spectra.add(item['spectrum_id'])
        elif kind == 'presets':
            feature(0)
        elif kind == 'eq':
            bank = groups.get(item['bank_group_id'])
            if not bank or bank['kind'] != 5:
                raise ValueError('EQ bank kind')
            property_at(dict(group_id=bank['group_id'], property_id=1), {'bool'}, write=True)
            for gid in item['band_group_ids']:
                band = groups.get(gid)
                if not band or band['kind'] != 6 or band.get('parent_group_id') != bank['group_id']:
                    raise ValueError('EQ band kind/parent')
                for pid, ptype in ((1, 'enum'), (2, 'int'), (3, 'int'), (4, 'int'), (5, 'bool')):
                    prop = property_at(dict(group_id=gid, property_id=pid), {ptype}, write=True)
                    units = {2: ('Hz', 0), 3: ('dB', -2), 4: ('1', -3)}
                    if pid in units and (prop.get('unit'), prop.get('decimal_exp')) != units[pid]:
                        raise ValueError('EQ standard unit/scale')
        elif kind == 'action_button':
            action = item['action']
            if action['op'] == 'save_settings':
                feature(0)
            else:
                for binding in action['targets']:
                    prop = property_at(binding, write=True)
                    if 'default_value' not in prop:
                        raise ValueError('reset target has no default')
        for child in item.get('children', []):
            visit(child, level + 1)
    for page in document['pages']:
        visit(page)
    return dict(group_ids=sorted(used_groups), meter_addresses=[list(p) for p in sorted(meters)],
                spectrum_ids=sorted(used_spectra), node_count=total_nodes)


def evaluate_condition(condition, confirmed):
    """None means unknown/stale; callers must disable interaction until resolved."""
    address = condition['binding']['group_id'], condition['binding']['property_id']
    if address not in confirmed:
        return None
    if type(confirmed[address]) is not type(condition['value']):
        return None
    equal = confirmed[address] == condition['value']
    return equal if condition['op'] == 'eq' else not equal


def build_asset(source, model):
    document = parse_json(source, comments=True)
    dependencies = validate_document(document, model)
    plain = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                       allow_nan=False).encode('utf-8')
    if not 1 <= len(plain) <= MAX_PLAIN:
        raise ValueError('UI plain size')
    stream = io.BytesIO()
    with gzip.GzipFile(filename='', mode='wb', fileobj=stream, compresslevel=9, mtime=0) as output:
        output.write(plain)
    packed = stream.getvalue()
    if not 1 <= len(packed) <= MAX_COMPRESSED:
        raise ValueError('UI compressed size')
    metadata = dict(ui_schema_version=1, model_id=document['model_id'],
                    ui_id=hashlib.sha256(packed).hexdigest(), compression=1,
                    compressed_size=len(packed), uncompressed_size=len(plain))
    return plain, packed, metadata, dependencies


def make_ui_info(metadata, record_limit=512):
    if not 512 <= record_limit <= 4096:
        raise ValueError('record limit')
    info = PB.GetUiInfoResponse(**dict(metadata, model_id=bytes.fromhex(metadata['model_id']),
        ui_id=bytes.fromhex(metadata['ui_id']), max_chunk_bytes=min(1024, record_limit - 72)))
    validate_message(info)
    return info


class UiReadError(ValueError):
    def __init__(self, status, field):
        super().__init__(field)
        self.status, self.field = status, field


def read_ui_chunk(packed, info, request):
    """Immutable flash read; ordinary RPC caching/retries are handled externally."""
    validate_message(request)
    if request.ui_id != info.ui_id:
        raise UiReadError(6, 'ui_id')
    if request.offset >= info.compressed_size or request.length > info.max_chunk_bytes:
        raise UiReadError(5, 'offset/length')
    if len(packed) != info.compressed_size:
        raise ValueError('invalid local asset storage')
    response = PB.ReadUiChunkResponse(ui_id=info.ui_id, offset=request.offset,
                                      data=packed[request.offset:request.offset + request.length])
    validate_message(response)
    return response


def decode_asset(packed, info, model):
    validate_message(info)
    if info.ui_schema_version != 1 or info.model_id.hex() != model['model_id']:
        raise ValueError('unsupported UI schema or model mismatch')
    if len(packed) != info.compressed_size or hashlib.sha256(packed).digest() != info.ui_id:
        raise ValueError('UI asset length/hash mismatch')
    decoder = zlib.decompressobj(wbits=31)
    plain = decoder.decompress(packed, info.uncompressed_size + 1)
    if (len(plain) != info.uncompressed_size or not decoder.eof or
            decoder.unused_data or decoder.unconsumed_tail):
        raise ValueError('gzip size/truncation/trailing data or multiple members')
    document = parse_json(plain)
    if document.get('ui_schema_version') != info.ui_schema_version:
        raise ValueError('UI schema metadata mismatch')
    return document, validate_document(document, model)


class UiDownload:
    """Sequential bounded download. Prefix is trusted only after final hash check."""
    def __init__(self, info, hello_model_id, record_limit=512, prefix=b''):
        validate_message(info)
        if (info.ui_schema_version != 1 or info.model_id != hello_model_id or
                not 512 <= record_limit <= 4096 or
                info.max_chunk_bytes > min(1024, record_limit - 72) or
                len(prefix) > info.compressed_size):
            raise ValueError('UI metadata/session/size mismatch')
        self.info = PB.GetUiInfoResponse()
        self.info.CopyFrom(info)
        self.buffer = bytearray(prefix)

    def next_request(self):
        if len(self.buffer) == self.info.compressed_size:
            return None
        return PB.ReadUiChunkRequest(ui_id=self.info.ui_id, offset=len(self.buffer),
            length=min(self.info.max_chunk_bytes, self.info.compressed_size - len(self.buffer)))

    def accept(self, response):
        validate_message(response)
        request = self.next_request()
        if (request is None or response.ui_id != request.ui_id or
                response.offset != request.offset or len(response.data) != request.length):
            raise ValueError('UI chunk identity/offset/length mismatch')
        self.buffer.extend(response.data)

    def finish(self, model):
        return decode_asset(bytes(self.buffer), self.info, model)
