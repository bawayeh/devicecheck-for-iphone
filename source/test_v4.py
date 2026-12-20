import asyncio
import datetime as dt
import json
import queue
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import analysis_engine as engine
import device_backend as backend
import app
from phases import stage_for


class NFCTests(unittest.TestCase):
    def test_real_nfc_overcurrent_is_not_generic_or_automatically_repaired(self):
        self.assertEqual(engine.classify('_Callback_NFDriverNotifyGeneral:2417 TxLDO OverCurrent Error', 'ERROR', 'nfcd'), 'nfc_overcurrent')
        item = {'category': 'nfc_overcurrent', 'component': 'nfc', 'source': 'live', 'message': 'TxLDO OverCurrent Error'}
        summary = engine.summarize([item], {})
        self.assertIn('TxLDO OverCurrent', summary['nfc']['suspected_cause'])
        self.assertEqual(summary['root_cause'], 'undetermined')

    def test_hardware_routine_inactive_and_timeout_parameters_are_not_failures(self):
        for message, process in [
            ('Will process CoreWiFi XPC request intf=en0, timeout=4000000000ns', 'wifid'),
            ('reset attention lost timeout for GlobalBacklightIdleTimer', 'SpringBoard'),
            ('SelfTriggerDetector cannot be turned on since speaker is inactive or speaker volume is low', 'audiomxd'),
            ('AppleHaptics Live symbol reads cannot be performed when haptics are inactive', 'kernel'),
            ('Failed to retrieve signing ID. ManagedConfigOverride state is false.', 'bluetoothd')]:
            self.assertIsNone(engine.classify(message, 'ERROR', process))

    def test_nfc_controller_rf_permission_and_card_are_distinct(self):
        cases = [
            ('NFC controller initialization failed with transport error', 'nfc_controller'),
            ('NFC tag timed out waiting for response', 'nfc_rf_session'),
            ('NFC permission denied for reader session', 'nfc_permission'),
            ('NFC secure element communication failed', 'nfc_secure_element'),
            ('NFC payment declined by issuer', 'nfc_payment_app')]
        for message, expected in cases:
            with self.subTest(message=message): self.assertEqual(engine.classify(message, 'ERROR', 'nfcd'), expected)

    def test_card_added_is_neither_rf_pass_nor_failure(self):
        b = engine.EvidenceBuffer()
        b.add({'message': 'NFC card added, provisioning complete', 'process': 'nfcd', 'time': 'now', 'source': 'live'})
        self.assertFalse(b.items)
        self.assertEqual(b.nfc_events['provisioning_only'], 1)
        summary = engine.summarize([], {'live': {'status': 'completed', 'component_activity': dict(b.activity_counts), 'nfc_events': dict(b.nfc_events)}})
        self.assertEqual(summary['components']['nfc']['status'], 'activity_only')
        self.assertEqual(summary['nfc']['antenna_test'], 'not_run')

    def test_tag_observation_is_not_global_nfc_pass(self):
        b = engine.EvidenceBuffer()
        b.add({'message': 'NFC NDEF tag read completed', 'process': 'nfcd', 'time': 'now', 'source': 'live'})
        self.assertEqual(b.nfc_events['tag_activity'], 1)
        self.assertEqual(len(b.items), 0)

    def test_nfc_identifiers_and_payload_are_redacted_before_storage(self):
        b = engine.EvidenceBuffer()
        item = b.add({'message': 'NFC controller failed; UID=04ABCDEF123456 PAN=4111111111111111 APDU=00a404001234567890', 'process': 'nfcd', 'time': 'now', 'source': 'live'})
        serialized = json.dumps({'item': item, 'context': list(b.context), 'nfc': list(b.nfc_context)})
        for value in ('04ABCDEF123456', '4111111111111111', '00a404001234567890'):
            self.assertNotIn(value, serialized)
        self.assertEqual(item['category'], 'nfc_controller')

    def test_nfc_evidence_not_evicted_by_camera_spam(self):
        b = engine.EvidenceBuffer(limit=3)
        b.add({'message': 'NFC controller initialization failed', 'process': 'nfcd', 'time': '0', 'source': 'live'})
        for n in range(10):
            b.add({'message': f'front camera failed test-{n}', 'process': 'Camera', 'time': str(n), 'source': 'live'})
        self.assertTrue(any(e['component'] == 'nfc' for e in b.items.values()))
        self.assertEqual(len(b.items), 3)

    def test_new_real_report_false_positives_are_removed(self):
        messages = [
            'BKDevice::effectiveProtectedConfigurationForUser: faceID enabled=1, error:(null)',
            '-[BWFigCaptureDevice _copyProperty:requireSupported:error:]: copied Clock, value: 1',
            'AVHapticPlayer -[AVHapticPlayer setBehavior:error:]: behavior: 5',
            'Notifications disabled, dropping ConfigurationCommitted notification',
            'ADJasperColorInFieldCalibration jasper controller fail',
            'Jasper Calibration: Cannot run ToF-Color infield calibration (-22964)',
            'ADJasperColorInFieldCalibration not satisfied (not an error but data quality control)']
        for message in messages:
            with self.subTest(message=message): self.assertIsNone(engine.classify(message, 'ERROR', 'Camera'))

    def test_truedepth_and_frontwide_failures_reach_front_dashboard(self):
        b = engine.EvidenceBuffer()
        for message in ['Failed to get device AVCaptureDeviceTypeBuiltInTrueDepthCamera', 'Failed to find device FrontWide for mode Photo']:
            b.add({'message': message, 'process': 'Camera', 'time': 'now', 'source': 'live'})
        summary = engine.summarize(list(b.items.values()), {'live': {'component_failures': dict(b.component_counts)}}, dict(b.counts))
        self.assertEqual(summary['components']['front_camera']['evidence_count'], 2)
        self.assertEqual(summary['components']['faceid_truedepth']['evidence_count'], 1)
        self.assertNotIn('معايرة غير مكتملة', summary['suspected_cause'])

    def test_wifi_bluetooth_and_cellular_failures_are_now_in_scope(self):
        for message, process, expected in [('WiFi communication failed', 'kernel', 'wifi_error'), ('Bluetooth controller initialization failed', 'bluetoothd', 'bluetooth_error'), ('baseband modem failed', 'CommCenter', 'cellular_error')]:
            self.assertEqual(engine.classify(message, 'ERROR', process), expected)

    def test_telemetry_and_usb_do_not_mark_hardware_passed(self):
        result = engine.summarize([], {'pairing': {'status': 'completed'}, 'battery': {'status': 'completed'}, 'storage': {'status': 'completed'}})
        self.assertEqual(result['components']['battery']['status'], 'telemetry_only')
        self.assertEqual(result['components']['usb_charging']['status'], 'usb_data_connection_only')
        self.assertTrue(all(c['functional_test'] == 'not_run' for c in result['components'].values()))
        self.assertEqual(result['components']['nfc']['status'], 'not_verified')

    def test_error_null_and_success_do_not_become_controller_failure(self):
        for message in ['NFC controller initialized; error=0', 'NFC controller no errors', 'NFC session user cancelled', 'NFC controller error:(null)']:
            self.assertIsNone(engine.classify(message, 'ERROR', 'nfcd'))

    def test_nfc_failure_via_subsystem_is_classified(self):
        b = engine.EvidenceBuffer()
        e = b.add({'message': 'controller initialization failed', 'subsystem': 'com.apple.CoreNFC', 'process': 'Shortcuts', 'time': 'now', 'source': 'live'})
        self.assertEqual(e['category'], 'nfc_controller')

    def test_stages_cover_nfc_then_other_hardware(self):
        self.assertEqual(stage_for(20)[0], 'nfc')
        self.assertEqual(stage_for(70)[0], 'cameras')
        self.assertEqual(stage_for(130)[0], 'audio')
        self.assertEqual(stage_for(175)[0], 'nfc_retry')


class LiveNFCTests(unittest.IsolatedAsyncioTestCase):
    async def test_overcurrent_blocks_auto_restart_even_with_generic_nfc_error(self):
        class FakeBackend:
            async def devices(self): return [SimpleNamespace(serial='fake')]
            async def scan(self, device, emit, stop):
                controller.quit.set()
                return {'coverage': {'pairing': {'status': 'completed'}, 'live': {'status': 'completed'}},
                        'evidence': [{'source': 'live', 'category': 'nfc_error'}, {'source': 'live', 'category': 'nfc_overcurrent'}]}
        controller = app.Controller(queue.Queue(), FakeBackend()); controller.auto_repair_enabled.set()
        async def forbidden(): raise AssertionError('Do not auto-restart after overcurrent report')
        with patch.object(controller, 'publish', lambda r: None), patch.object(controller, 'repair_workflow', forbidden):
            await controller.run()
        self.assertEqual(controller.auto_repair_attempted, set())

    async def test_backend_retains_nfc_and_no_payment_data(self):
        class Trace:
            def __init__(self, *args): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
            async def syslog(self, **kwargs):
                yield SimpleNamespace(message='NFC controller initialization failed UID=04abcdef123456', filename='nfcd', level=SimpleNamespace(name='ERROR'), timestamp=dt.datetime.now(), label=None)
                await asyncio.sleep(2)
        report = {'coverage': {}, 'evidence': [], 'camera_log': []}
        with patch.object(backend, 'OsTraceService', Trace):
            await backend.PhoneBackend().live(None, report, lambda *x: None, threading.Event(), .1)
        self.assertEqual(report['coverage']['live']['component_failures']['nfc'], 1)
        self.assertEqual(report['evidence'][0]['category'], 'nfc_controller')
        self.assertNotIn('04abcdef123456', json.dumps(report))
        self.assertEqual(len(report['nfc_log']), 1)


if __name__ == '__main__': unittest.main(verbosity=2)
