"""Fault and integration checks for the device-described UI protocol reference."""
import copy
import gzip
import hashlib
import json
from pathlib import Path
import unittest
import zlib

from protobuf_payload import PB, encode_payload
from ui_reference import (MAX_PLAIN, UiDownload, UiReadError, build_asset, decode_asset,
                          evaluate_condition, make_ui_info, parse_json, read_ui_chunk,
                          validate_document)
import reference_codec as wire

BASE = Path(__file__).resolve().parent


class UiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (BASE / 'examples/ui.jsonc').read_bytes()
        cls.model = parse_json((BASE / 'examples/ui-model.fixture.json').read_bytes())
        cls.plain, cls.packed, cls.meta, cls.dependencies = build_asset(cls.source, cls.model)
        cls.info = make_ui_info(cls.meta)
        cls.document = parse_json(cls.plain)

    def test_jsonc_lexical_comments_and_strict_json(self):
        raw = r'''{/* comment */"url":"http://a/*b*/", "quote":"a\"//b", // x
        "flag":false,"value":0}'''
        parsed = parse_json(raw, comments=True)
        self.assertEqual(parsed['url'], 'http://a/*b*/')
        self.assertEqual(parsed['quote'], 'a"//b')
        self.assertIs(parsed['flag'], False)
        for bad in ('{"a":1,"a":2}', '{"x":1,}', '{/*open', '{a:1}',
                    '{"x":NaN}', '{"x":1.0}', '{"x":1e3}', '{"x":4294967296}',
                    '{"x":-2147483649}', '\ufeff{}', r'{"x":"\ud800"}', '[' * 41 + '0' + ']' * 41):
            with self.subTest(source=bad[:40]), self.assertRaises((ValueError, UnicodeError)):
                parse_json(bad, comments=True)
        with self.assertRaises(UnicodeError):
            parse_json(b'\xff', comments=True)

    def test_reproducible_build_and_checked_in_artifacts(self):
        plain, packed, meta, dependencies = build_asset(b'// added comment\n' + self.source, self.model)
        self.assertEqual((plain, packed, meta, dependencies),
                         (self.plain, self.packed, self.meta, self.dependencies))
        built = BASE / 'examples/ui-built'
        self.assertEqual((built / 'ui.json').read_bytes(), self.plain)
        self.assertEqual((built / 'ui.json.gz').read_bytes(), self.packed)
        self.assertEqual(json.loads((built / 'ui.meta.json').read_text()), self.meta)
        self.assertEqual(self.dependencies['spectrum_ids'], [1])
        self.assertEqual(self.dependencies['meter_addresses'], [[500, 1]])

    def test_schema_unknown_fields_ids_and_semantic_binding_errors(self):
        def check_bad(edit):
            document, model = copy.deepcopy(self.document), copy.deepcopy(self.model)
            edit(document, model)
            with self.assertRaises(ValueError):
                validate_document(document, model)
        def gain(d): return d['pages'][0]['children'][0]['children'][1]['children'][0]
        cases = [
            lambda d, m: gain(d).update(min=-1),
            lambda d, m: gain(d).update(type='custom_script'),
            lambda d, m: gain(d).update(binding=dict(group_id=65535, property_id=1)),
            lambda d, m: gain(d).update(binding=dict(group_id=301, property_id=1)),
            lambda d, m: gain(d).update(binding=dict(group_id=1, property_id=3)),
            lambda d, m: gain(d).update(scale='log'),
            lambda d, m: gain(d).update(id='output_page'),
            lambda d, m: gain(d).update(label='汉' * 100),
            lambda d, m: d['pages'][1]['children'][2].update(spectrum_id=2),
            lambda d, m: d['pages'][0]['children'][2]['visible_when'].update(value=True),
            lambda d, m: d['pages'][0]['children'][2]['visible_when'].update(value=99),
            lambda d, m: m.update(features=11),
            lambda d, m: m['groups'][2].update(parent_group_id=1),
            lambda d, m: m['groups'][2]['properties'][1].update(unit='kHz'),
            lambda d, m: d.update(model_id='00' * 16),
        ]
        for index, edit in enumerate(cases):
            with self.subTest(case=index):
                check_bad(edit)

    def test_global_node_bound_and_condition_unknown_is_not_false(self):
        document = dict(ui_schema_version=1, model_id=self.model['model_id'], pages=[
            dict(id=f'p{page}', title='Page', children=[dict(id=f'n{page}_{item}', type='text', text='x')
                for item in range(40)]) for page in range(26)])
        with self.assertRaises(ValueError):
            validate_document(document, self.model)
        condition = dict(binding=dict(group_id=300, property_id=1), op='ne', value=0)
        self.assertIsNone(evaluate_condition(condition, {}))
        self.assertIsNone(evaluate_condition(condition, {(300, 1): False}))
        self.assertFalse(evaluate_condition(condition, {(300, 1): 0}))
        self.assertTrue(evaluate_condition(condition, {(300, 1): 1}))

    def test_ui_chunk_wire_exception_and_all_transports(self):
        self.assertGreater(self.info.max_chunk_bytes, 128)
        for capacity, hid in ((20, False), (185, False), (64, True), (None, False)):
            download = UiDownload(self.info, self.info.model_id)
            receiver = wire.Reassembler(capacity, hid=hid) if capacity else None
            request_id = 2
            while (request := download.next_request()) is not None:
                response = read_ui_chunk(self.packed, self.info, request)
                raw = wire.make_record(2, 0x71, wire.DEMO_SESSION, request_id, response, limit=512)
                self.assertLessEqual(len(raw), 512)
                received = raw if receiver is None else None
                if receiver:
                    for packet in wire.split_record(raw, request_id, capacity, hid):
                        value = receiver.feed(packet, request_id * .001)
                        if value is not None:
                            received = value
                    self.assertIsNotNone(received)
                    self.assertEqual(received, raw)
                download.accept(wire.parse_record(received)['body'])
                request_id += 1
            self.assertEqual(download.finish(self.model)[0], self.document)
        with self.assertRaises(ValueError):
            encode_payload(1, 0x21, 0, dict(guards=[dict(group_id=1, group_rev=1)],
                entries=[dict(group_id=1, property_id=1, bytes_value=b'x' * 129)]))

    def test_ui_response_loss_cache_and_wrong_resource_or_offset(self):
        server, reads = wire.StopAndWaitReference(), []
        request = PB.ReadUiChunkRequest(ui_id=self.info.ui_id, offset=0, length=self.info.max_chunk_bytes)
        raw = wire.make_record(1, 0x71, wire.DEMO_SESSION, 2, request)
        def execute(parsed):
            reads.append(parsed['id'])
            return 0, read_ui_chunk(self.packed, self.info, parsed['body'])
        response = server.receive(raw, execute)
        self.assertEqual(server.receive(raw, execute), response)
        self.assertEqual(reads, [2])
        wrong = PB.ReadUiChunkRequest(ui_id=bytes(32), offset=0, length=1)
        with self.assertRaises(UiReadError) as error:
            read_ui_chunk(self.packed, self.info, wrong)
        self.assertEqual(error.exception.status, 6)
        wrong.ui_id = self.info.ui_id
        wrong.offset = self.info.compressed_size
        with self.assertRaises(UiReadError) as error:
            read_ui_chunk(self.packed, self.info, wrong)
        self.assertEqual(error.exception.status, 5)
        download = UiDownload(self.info, self.info.model_id)
        bad = wire.parse_record(response)['body']
        bad.offset = 1
        with self.assertRaises(ValueError):
            download.accept(bad)
        self.assertEqual(download.buffer, b'')

    def test_ui_resume_and_reject_mismatched_metadata(self):
        download = UiDownload(self.info, self.info.model_id, prefix=self.packed[:100])
        while (request := download.next_request()) is not None:
            download.accept(read_ui_chunk(self.packed, self.info, request))
        self.assertEqual(download.finish(self.model)[0], self.document)
        for change in (dict(ui_schema_version=2), dict(model_id=bytes(16)), dict(max_chunk_bytes=1024)):
            bad = PB.GetUiInfoResponse()
            bad.CopyFrom(self.info)
            for key, value in change.items():
                setattr(bad, key, value)
            with self.assertRaises(ValueError):
                UiDownload(bad, self.info.model_id, 512)
        corrupt = UiDownload(self.info, self.info.model_id, prefix=b'x' + self.packed[1:])
        with self.assertRaises(ValueError):
            corrupt.finish(self.model)

    def test_ui_gzip_corruption_limits_and_no_multiple_members(self):
        def check_bad(data, size=None, update_hash=True):
            info = PB.GetUiInfoResponse()
            info.CopyFrom(self.info)
            info.compressed_size = len(data)
            if size is not None:
                info.uncompressed_size = size
            if update_hash:
                info.ui_id = hashlib.sha256(data).digest()
            with self.assertRaises((ValueError, zlib.error)):
                decode_asset(data, info, self.model)
        corrupt = bytearray(self.packed)
        corrupt[-8] ^= 1
        check_bad(bytes(corrupt))
        check_bad(self.packed[:-1])
        check_bad(self.packed + b'\x00')
        check_bad(self.packed + gzip.compress(b'{}'))
        check_bad(gzip.compress(b'x' * (MAX_PLAIN + 1)), size=MAX_PLAIN)
        check_bad(self.packed, size=len(self.plain) - 1)
        check_bad(self.packed, size=len(self.plain) + 1)
        check_bad(bytes(corrupt), update_hash=False)
