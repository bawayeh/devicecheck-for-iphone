import asyncio
import datetime as dt
import html
import json
from pathlib import Path
import queue
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import analysis_engine as engine
import app
import device_backend as backend


class AnalysisTests(unittest.TestCase):
    def test_no_invented_failure_from_success_or_unrelated(self):
        for line in ('Camera initialized successfully', 'Camera: no errors', 'Camera errors=0'):
            self.assertIsNone(engine.classify(line))

    def test_categories_are_observations_and_never_root_cause_verdicts(self):
        self.assertEqual(engine.classify('Camera sensor I2C communication failed'), 'sensor_path')
        self.assertEqual(engine.classify('Camera unavailable: permission denied'), 'access')
        self.assertEqual(engine.classify('Camera error: thermal pressure'), 'pressure')
        evidence = [{'category': 'sensor_path', 'message': 'synthetic sensor error', 'source': 'test'}]
        self.assertEqual(engine.summarize(evidence, {})['root_cause'], 'undetermined')

    def test_missing_log_not_pass(self):
        self.assertIn('غير كافية', engine.summarize([], {'live': {'status': 'unavailable'}})['conclusion'])
        self.assertIn('لا يثبت', engine.summarize([], {'live': {'status': 'completed'}})['conclusion'])

    def test_report_escapes_device_log(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'DATA_DIR', Path(directory)):
            r = {'started': 'test', 'device': {}, 'coverage': {}, 'limits': [], 'camera_log': [{'message': '<script>alert(1)</script>'}],
                 'analysis': engine.summarize([], {})}
            path = app.save_report(r)
            document = path.read_text(encoding='utf-8')
            self.assertNotIn('<script>', document)
            self.assertIn('&lt;script&gt;', document)
            self.assertTrue(path.with_suffix('.json').exists())


class FakeContext:
    def __init__(self, *args, **kwargs):
        pass
    async def __aenter__(self):
        return self
    async def __aexit__(self, *args):
        pass


class BackendTests(unittest.IsolatedAsyncioTestCase):
    async def test_auto_scan_collects_live_error(self):
        class Lock:
            all_values = {'DeviceClass': 'iPhone', 'ProductType': 'iPhoneTest', 'ProductVersion': 'test'}
            async def get_value(self, **kwargs): return {'BatteryCurrentCapacity': 70}
            async def close(self): pass
        async def connect(**kwargs): return Lock()
        class Diag(FakeContext):
            async def info(self, kind): return {'status': 'synthetic'}
        class Trace(FakeContext):
            async def syslog(self, **kwargs):
                yield SimpleNamespace(message='Camera sensor I2C communication failed', filename='/usr/cameracaptured', level=SimpleNamespace(name='ERROR'), timestamp=dt.datetime.now())
                await asyncio.sleep(10)
        async def crashes(lock, report): report['coverage']['crashes'] = {'status': 'completed', 'files_read': 0}
        b = backend.PhoneBackend()
        with patch.object(backend, 'create_using_usbmux', connect), patch.object(backend, 'DiagnosticsService', Diag), patch.object(backend, 'OsTraceService', Trace), patch.object(b, 'crashes', crashes):
            r = await b.scan(SimpleNamespace(serial='SYNTHETIC'), lambda *x: None, threading.Event(), seconds=0.15)
        self.assertEqual(r['coverage']['live']['status'], 'completed')
        self.assertEqual(r['evidence'][0]['category'], 'sensor_path')
        self.assertNotIn('SYNTHETIC', json.dumps(r))
        self.assertEqual(r['analysis']['root_cause'], 'undetermined')

    async def test_log_service_failure_is_unavailable(self):
        class Trace(FakeContext):
            async def __aenter__(self): raise PermissionError('synthetic service denied')
        r = {'coverage': {}, 'camera_log': [], 'evidence': []}
        with patch.object(backend, 'OsTraceService', Trace), patch.object(backend, 'SyslogService', Trace):
            await backend.PhoneBackend().live(None, r, lambda *x: None, threading.Event(), .1)
        self.assertEqual(r['coverage']['live']['status'], 'unavailable')
        self.assertIn('غير كافية', engine.summarize([], r['coverage'])['conclusion'])

    async def test_pair_failure_does_not_claim_camera_problem(self):
        async def bad(**kwargs): raise PermissionError('Trust required')
        with patch.object(backend, 'create_using_usbmux', bad):
            r = await backend.PhoneBackend().scan(SimpleNamespace(serial='test'), lambda *x: None, threading.Event())
        self.assertEqual(r['coverage']['connection']['status'], 'failed')
        self.assertEqual(r['evidence'], [])

    async def test_controller_starts_on_attach_and_rescans_after_reconnect(self):
        events = queue.Queue()
        class FakeBackend:
            scans = 0
            polls = 0
            async def devices(self):
                self.polls += 1
                if self.polls == 1: return []
                if self.polls == 4: return []
                return [SimpleNamespace(serial='fake')]
            async def scan(self, device, emit, stop):
                self.scans += 1
                if self.scans == 2: controller.quit.set()
                return {'coverage': {}}
        fake = FakeBackend(); controller = app.Controller(events, fake)
        real_sleep = asyncio.sleep
        async def quick_sleep(seconds): await real_sleep(0)
        with patch.object(app, 'save_report', lambda r: Path('synthetic.html')), patch.object(app.asyncio, 'sleep', quick_sleep):
            await asyncio.wait_for(controller.run(), 2)
        self.assertEqual(fake.scans, 2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
