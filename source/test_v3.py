import asyncio
import datetime as dt
import queue
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import app
import analysis_engine as engine
import device_backend as backend


def report(evidence=(), live_status='completed'):
    value = {'version': '3.0', 'started': '2026-12-11T10:00:00', 'device': {'local_id': 'same'},
             'coverage': {'pairing': {'status': 'completed'}, 'live': {'status': live_status}},
             'evidence': list(evidence), 'camera_log': [], 'limits': []}
    value['analysis'] = engine.summarize(value['evidence'], value['coverage'])
    return value


class ClassificationTests(unittest.TestCase):
    def test_real_report_noise_is_ignored_even_error_level(self):
        samples = [
            ('GetLuxInfo - GetLuxInfo: Sending lux, ret = 0x0', 'appleh16camerad'),
            ('getProperty: Incoming query from client, num pending requests = 1', 'appleh16camerad'),
            ('Created with priority: 13, state transition timeout: 10 seconds', 'cameracaptured'),
            ('Setting memory pool prewarming timeout to 3.0 seconds', 'cameracaptured'),
            ('_osStateData: videoeffects/com.apple.camera/background-replacement-unavailablereasons = 1', 'cameracaptured'),
            ('AuthContext com.apple.camera previous FailedUnavailable new AllowedWhenInUse', 'locationd'),
            ('Failed to report the Sensor Interface Error Statistics to analyticsd: E00002BC', 'appleh16camerad'),
            ('Audit: XPC peer missing client — would reject', 'appleh16camerad')]
        for message, process in samples:
            with self.subTest(message=message):
                self.assertIsNone(engine.classify(message, 'ERROR', process))

    def test_real_report_failures_survive(self):
        self.assertEqual(engine.classify('CameraCapture failed to create capture device with err (-536870208)', 'FAULT', 'cameracaptured'), 'camera_unavailable')
        self.assertEqual(engine.classify('Graph start failed 3 consecutive times within 0.219sec. Last failed with error (-16401).', 'ERROR', 'cameracaptured'), 'capture_start_failure')

    def test_front_and_faceid_scope_is_explicit(self):
        self.assertEqual(engine.component_for('GetCameraConfig error chan:4', 'cameracaptured'), 'camera_unspecified')
        self.assertEqual(engine.component_for('front facing camera failed', 'cameracaptured'), 'front_camera')
        self.assertEqual(engine.classify('TrueDepth sensor not responding', 'ERROR', 'biometrickitd'), 'faceid_hardware_signal')
        self.assertEqual(engine.classify('Face ID calibration failed', 'ERROR', 'biometrickitd'), 'faceid_configuration')
        self.assertIsNone(engine.classify('Face ID no face detected', 'ERROR', 'biometrickitd'))

    def test_buffer_counts_repeated_messages_and_retains_latest(self):
        buffer = engine.EvidenceBuffer(limit=3, context_limit=2)
        for n in range(7):
            buffer.add({'message': f'front camera failed with test-{n}', 'process': 'Camera', 'time': str(n), 'source': 'live'})
        buffer.add({'message': 'front camera failed with test-6', 'process': 'Camera', 'time': '8', 'source': 'live'})
        self.assertEqual(buffer.counts['camera_error'], 8)
        self.assertEqual(len(buffer.items), 3)
        self.assertEqual(buffer.evicted, 4)
        self.assertEqual(list(buffer.items.values())[-1]['occurrences'], 2)
        self.assertEqual(buffer.context[-1]['time'], '8')

    def test_no_evidence_never_means_faceid_pass_or_fixed(self):
        after = report()
        for key in ('front_camera', 'faceid_truedepth', 'nfc'):
            c = after['analysis']['components'][key]
            self.assertEqual(c['status'], 'not_verified')
            self.assertEqual(c['functional_test'], 'not_run')
        before = report([{'category': 'capture_start_failure', 'source': 'live', 'message': 'synthetic'}])
        result = engine.compare_reports(before, after)
        self.assertFalse(result['repair_verified'])
        self.assertEqual(result['status'], 'no_error_observed_not_verified')

    def test_compare_requires_same_device_and_complete_new_capture(self):
        before = report(); after = report(live_status='unavailable')
        self.assertEqual(engine.compare_reports(before, after)['status'], 'not_comparable')
        after = report(); after['device']['local_id'] = 'different'
        self.assertEqual(engine.compare_reports(before, after)['status'], 'not_comparable')


class FakeService:
    def __init__(self, *args, **kwargs): pass
    async def __aenter__(self): return self
    async def __aexit__(self, *args): pass


class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def test_auto_repair_is_opt_in_and_only_once_per_session(self):
        for enabled, category, expected in [(False, 'capture_start_failure', 0), (True, 'capture_start_failure', 1), (True, 'faceid_configuration', 0), (True, 'nfc_overcurrent', 0)]:
            with self.subTest(enabled=enabled, category=category):
                class FakeBackend:
                    scans = 0
                    async def devices(self): return [SimpleNamespace(serial='fake')]
                    async def scan(self, device, emit, stop):
                        self.scans += 1
                        if self.scans == 2 or not expected: controller.quit.set()
                        return report([{'source': 'live', 'category': category, 'message': 'synthetic failure'}])
                fake = FakeBackend(); controller = app.Controller(queue.Queue(), fake)
                if enabled: controller.auto_repair_enabled.set()
                actions = []
                async def repair():
                    actions.append('once'); controller.rescan.set()
                real_sleep = asyncio.sleep
                async def quick_sleep(seconds): await real_sleep(0)
                with patch.object(controller, 'publish', lambda r: None), patch.object(controller, 'repair_workflow', repair), patch.object(app.asyncio, 'sleep', quick_sleep):
                    await asyncio.wait_for(controller.run(), 2)
                self.assertEqual(len(actions), expected)

    async def test_restart_request_is_only_restart_and_closed(self):
        calls = []
        class Lock:
            all_values = {'DeviceClass': 'iPhone'}
            async def close(self): calls.append('lock-close')
        async def connect(**kwargs): return Lock()
        class Diag(FakeService):
            async def restart(self): calls.append('restart')
            async def __aexit__(self, *args): calls.append('diagnostic-close')
        with patch.object(backend, 'create_using_usbmux', connect), patch.object(backend, 'DiagnosticsService', Diag):
            action = await backend.PhoneBackend().restart_device(SimpleNamespace(serial='fake'))
        self.assertEqual(calls, ['restart', 'diagnostic-close', 'lock-close'])
        self.assertEqual(action['status'], 'request_accepted')

    async def test_restart_disconnect_reconnect_and_postscan_once(self):
        device = SimpleNamespace(serial='fake')
        class FakeBackend:
            checks = 0; restarts = 0; scans = 0
            async def devices(self):
                self.checks += 1
                return [] if self.checks == 2 else [device]
            async def restart_device(self, d):
                self.restarts += 1
                return {'status': 'request_accepted'}
            async def scan(self, d, emit, stop):
                self.scans += 1
                return report()
        fake = FakeBackend(); controller = app.Controller(queue.Queue(), fake)
        controller.latest_device = device; controller.latest_report = report()
        outputs = []
        with patch.object(controller, 'publish', outputs.append):
            await controller.repair_workflow(reconnect_timeout=1, poll_interval=.001)
        self.assertEqual(fake.restarts, 1); self.assertEqual(fake.scans, 1)
        self.assertTrue(outputs[0]['intervention']['usb_reconnect_observed'])
        self.assertFalse(outputs[0]['intervention']['comparison']['repair_verified'])

    async def test_restart_never_repeated_if_no_disconnect(self):
        device = SimpleNamespace(serial='fake')
        class FakeBackend:
            restarts = 0
            async def devices(self): return [device]
            async def restart_device(self, d):
                self.restarts += 1; return {'status': 'request_accepted'}
        fake = FakeBackend(); controller = app.Controller(queue.Queue(), fake)
        controller.latest_device = device; controller.latest_report = report()
        outputs = []
        with patch.object(controller, 'publish', outputs.append):
            await controller.repair_workflow(reconnect_timeout=.02, poll_interval=.001)
        self.assertEqual(fake.restarts, 1)
        self.assertEqual(outputs[0]['intervention']['status'], 'reconnect_not_verified')

    async def test_multiple_phones_blocks_restart(self):
        class FakeBackend:
            async def devices(self): return [SimpleNamespace(serial='a'), SimpleNamespace(serial='b')]
            async def restart_device(self, d): raise AssertionError('must not restart')
        controller = app.Controller(queue.Queue(), FakeBackend())
        controller.latest_device = SimpleNamespace(serial='a'); controller.latest_report = report()
        outputs = []
        with patch.object(controller, 'publish', outputs.append):
            await controller.repair_workflow()
        self.assertEqual(outputs[0]['intervention']['status'], 'failed')

    async def test_capture_filters_stale_and_keeps_evidence_after_first_200(self):
        class Trace(FakeService):
            async def syslog(self, **kwargs):
                yield SimpleNamespace(message='front camera error STALE', filename='Camera', level=SimpleNamespace(name='ERROR'), timestamp=dt.datetime.now()-dt.timedelta(minutes=1))
                for n in range(320):
                    yield SimpleNamespace(message=f'front camera failed TEST-{n}', filename='Camera', level=SimpleNamespace(name='ERROR'), timestamp=dt.datetime.now())
                yield SimpleNamespace(message='Face ID sensor not responding LATE', filename='biometrickitd', level=SimpleNamespace(name='ERROR'), timestamp=dt.datetime.now())
                await asyncio.sleep(5)
        r = report(); events = []
        with patch.object(backend, 'OsTraceService', Trace):
            await backend.PhoneBackend().live(None, r, lambda *x: events.append(x), threading.Event(), 5)
        self.assertEqual(r['coverage']['live']['discarded_pre_capture'], 1)
        self.assertEqual(len(r['evidence']), 321)
        self.assertTrue(any('LATE' in e['message'] for e in r['evidence']))
        self.assertFalse(any('STALE' in e['message'] for e in r['evidence']))
        self.assertLessEqual(len([e for e in events if e[0] == 'progress']), 6)


if __name__ == '__main__':
    unittest.main(verbosity=2)
