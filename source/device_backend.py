import asyncio
import datetime as dt
import hashlib
import json
import posixpath
import re
import time

from pymobiledevice3.usbmux import list_devices
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.afc import AfcService
from pymobiledevice3.services.diagnostics import DiagnosticsService
from pymobiledevice3.services.os_trace import OsTraceService, OsActivityStreamFlag
from pymobiledevice3.services.syslog import SyslogService
from analysis_engine import relevant, classify, summarize, EvidenceBuffer, component_for, redact_nfc
from phases import stage_for


def error_text(exc):
    return f'{type(exc).__name__}: {exc}'[:1200]


def safe_value(value):
    """Keep scalar diagnostics, removing identifiers, addresses and binary blobs."""
    if isinstance(value, dict):
        return {str(k): safe_value(v) for k, v in value.items()
                if not re.search(r'serial|udid|unique|imei|meid|address|macaddr|nonce|cert|token', str(k), re.I)}
    if isinstance(value, (list, tuple)):
        return [safe_value(x) for x in value[:100]]
    if isinstance(value, bytes):
        return f'<binary {len(value)} bytes omitted>'
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


class PhoneBackend:
    async def devices(self):
        devices = await asyncio.wait_for(list_devices(), 6)
        return [d for d in devices if d.is_usb]

    async def scan(self, device, emit, stop, seconds=180):
        report = {'version': '4.0', 'started': dt.datetime.now().astimezone().isoformat(),
                  'device': {}, 'coverage': {}, 'evidence': [], 'camera_log': [], 'crash_reports': [],
                  'limits': ['هذه لوحة مؤشرات للعتاد بالسجلات والبيانات المتاحة؛ لا تنفذ اختبارًا وظيفيًا لكل قطعة.',
                             'NFC: لا ينفذ الكمبيوتر اختبار RF/هوائي أو دفعًا، ولا يقرأ بطاقات أو مفاتيح العنصر الآمن.',
                             'تحتاج تجربة القراءة والكاميرا والصوت واللمس إلى تفاعل على الهاتف؛ تُقرأ الأدلة تلقائيًا.',
                             'الرقم أو القناة في سجل الكاميرا لا يحدد الأمامية دون خريطة موثقة لهذا الموديل.',
                             'الإجراء البرمجي المتاح هو إعادة التشغيل ثم إعادة الفحص، دون ضمان إصلاح عطل عتاد أو معايرة.',
                             'قراءة السجلات لا تساوي فحص Apple المعتمد ولا تثبت السبب الجذري.',
                             'قد تخفي iOS رسائل خاصة أو تمنع بعض الخدمات.',
                             'تقارير الأعطال المتاحة فقط، آخر 7 أيام، حتى 20 ملفًا؛ دون نقل أو حذف تقارير الهاتف.']}
        # Pseudonym avoids placing raw device identifiers in reports.
        report['device']['local_id'] = hashlib.sha256(device.serial.encode()).hexdigest()[:10]
        emit('status', 'تم رصد جهاز USB. افتح قفل الآيفون واقبل «الوثوق بهذا الكمبيوتر» إذا ظهر.')
        lockdown = None
        try:
            lockdown = await asyncio.wait_for(create_using_usbmux(serial=device.serial, connection_type='USB', pair_timeout=15), 25)
            if lockdown.all_values.get('DeviceClass') != 'iPhone':
                raise ValueError('الجهاز المتصل ليس iPhone؛ لن تُجمع سجلاته.')
            report['device'].update({k: lockdown.all_values.get(k) for k in ('ProductType', 'ProductVersion', 'BuildVersion', 'DeviceClass')})
            report['coverage']['pairing'] = {'status': 'completed'}
            report['coverage']['front_camera_functional_test'] = {'status': 'not_run', 'reason': 'لا يوجد في التكامل الحالي اختبار صورة معتمد يُشغّل من USB؛ تُقرأ أدلة السجل تلقائيًا.'}
            report['coverage']['faceid_functional_test'] = {'status': 'not_run', 'reason': 'لا يُنفذ اختبار Face ID الرسمي أو معايرة TrueDepth عبر واجهات المكتبة المستخدمة.'}
            report['coverage']['nfc_functional_test'] = {'status': 'not_run', 'reason': 'يُرصد nfcd/CoreNFC وخطأ المتحكم/جلسة القراءة إن توفر. لا يوجد اختبار هوائي أو محاكاة وسم أو دفع عبر USB في هذا التكامل.'}
            report['coverage']['other_hardware_functional_tests'] = {'status': 'not_run', 'reason': 'الشاشة واللمس والصوت والأزرار والراديو والحساسات تحتاج اختبارًا وظيفيًا؛ لا تُعد بيانات الخدمة شهادة سلامة.'}
            emit('device', report['device'])
            try:
                epoch = await asyncio.wait_for(lockdown.get_value(key='TimeIntervalSince1970'), 5)
                if isinstance(epoch, (int, float)):
                    report['device_clock_offset_seconds'] = float(epoch) - time.time()
            except Exception:
                pass
            if stop.is_set():
                raise asyncio.CancelledError()
            for key, domain in [('storage', 'com.apple.disk_usage'), ('battery', 'com.apple.mobile.battery')]:
                try:
                    value = await asyncio.wait_for(lockdown.get_value(domain=domain), 8)
                    report[key] = safe_value(value)
                    report['coverage'][key] = {'status': 'completed' if value else 'no_data'}
                except Exception as exc:
                    report['coverage'][key] = {'status': 'unavailable', 'error': error_text(exc)}
            emit('status', 'قراءة التشخيص المتاح وتقارير الأعطال تلقائيًا…')
            try:
                async with asyncio.timeout(12):
                    async with DiagnosticsService(lockdown) as diagnostic:
                        result = await diagnostic.info('All')
                        report['diagnostics_relay'] = safe_value(result)
                        report['coverage']['diagnostics'] = {'status': 'completed' if result else 'no_data', 'note': 'هذه بيانات diagnostics_relay وليست MRI أو اختبار جودة الكاميرا.'}
                        try:
                            power = await asyncio.wait_for(diagnostic.get_battery(), 6)
                            report['battery_power_telemetry'] = safe_value(power)
                            report['coverage']['battery_power_telemetry'] = {'status': 'completed' if power else 'no_data', 'note': 'بيانات طاقة فقط؛ لا يُستنتج منها اختبار سعة أو حمل.'}
                        except Exception as exc:
                            report['coverage']['battery_power_telemetry'] = {'status': 'unavailable', 'error': error_text(exc)}
            except Exception as exc:
                report['coverage']['diagnostics'] = {'status': 'unavailable', 'error': error_text(exc)}
            try:
                await asyncio.wait_for(self.crashes(lockdown, report), 30)
            except Exception as exc:
                report['coverage']['crashes'] = {'status': 'partial_or_unavailable', 'error': error_text(exc)}
            if stop.is_set():
                raise asyncio.CancelledError()
            emit('status', f'بدأ الرصد الموجّه لمدة {seconds} ثانية. اتبع الخطوات على الهاتف؛ النتائج تُقرأ تلقائيًا.')
            await self.live(lockdown, report, emit, stop, seconds)
        except asyncio.CancelledError:
            report['coverage']['scan'] = {'status': 'cancelled'}
        except Exception as exc:
            report['coverage']['connection'] = {'status': 'failed', 'error': error_text(exc)}
            emit('status', 'تعذر الوصول للهاتف. افتح قفله واقبل الوثوق. سيُعاد الاتصال تلقائيًا إذا لم ينجح الاقتران.')
        finally:
            if lockdown is not None:
                try:
                    await asyncio.wait_for(lockdown.close(), 3)
                except Exception:
                    pass
        report['analysis'] = summarize(report['evidence'], report['coverage'], report.get('evidence_counts'))
        report['finished'] = dt.datetime.now().astimezone().isoformat()
        return report

    async def crashes(self, lockdown, report):
        # Do not use crash mover / flush; do not erase files. Reading only.
        async with AfcService(lockdown, service_name='com.apple.crashreportcopymobile') as afc:
            candidates = []
            cutoff = dt.datetime.now() - dt.timedelta(days=7)
            for folder in ('/', '/Retired'):
                try:
                    names = await afc.listdir(folder)
                except Exception:
                    if folder == '/':
                        raise
                    continue
                for name in names[:2500]:
                    if not re.search(r'camera|cameracaptured|mediaserverd|panic-full|biometrickit|pearl|coreauthd|nfcd|nfcacd|wifid|bluetoothd|CommCenter|audiomxd', name, re.I):
                        continue
                    if not re.search(r'\.(ips|crash|panic)$', name, re.I):
                        continue
                    path = posixpath.join(folder, posixpath.basename(name))
                    try:
                        stat = await afc.stat(path)
                        if stat.get('st_ifmt') != 'S_IFREG' or stat['st_size'] > 4 * 1024 * 1024:
                            continue
                        modified = stat['st_mtime']
                        if modified >= cutoff:
                            candidates.append((modified, path))
                    except Exception:
                        continue
            for modified, path in sorted(candidates, reverse=True)[:20]:
                text = (await afc.get_file_contents(path)).decode('utf-8', errors='replace')
                lines = text.splitlines()
                # A crash in a different process may list camera frameworks: never count that as a camera crash.
                header = {}
                try:
                    header = json.loads(lines[0])
                except (ValueError, IndexError):
                    pass
                process = header.get('app_name') or header.get('name') or ''
                if not process:
                    match = re.search(r'^Process:\s*([^\[\r\n]+)', text, re.M)
                    process = match.group(1).strip() if match else ''
                meta = {'file': posixpath.basename(path), 'modified': modified.isoformat(), 'process': process,
                        'timestamp': header.get('timestamp'), 'bug_type': header.get('bug_type')}
                report['crash_reports'].append(meta)
                if re.fullmatch(r'Camera|cameracaptured|camerad|AppleCameraAssistant', process, re.I):
                    report['evidence'].append({'category': 'camera_crash', 'source': 'historical_crash',
                                               'time': header.get('timestamp') or modified.isoformat(),
                                               'message': f"{process}: {posixpath.basename(path)}; bug_type={header.get('bug_type', 'unknown')}"})
                elif re.fullmatch(r'biometrickitd|pearld', process, re.I):
                    report['evidence'].append({'category': 'faceid_crash', 'component': 'faceid_truedepth', 'source': 'historical_crash',
                                               'time': header.get('timestamp') or modified.isoformat(),
                                               'message': f"{process}: {posixpath.basename(path)}; bug_type={header.get('bug_type', 'unknown')}"})
                elif process.lower() in ('nfcd', 'nfcacd', 'wifid', 'bluetoothd', 'commcenter', 'audiomxd', 'mediaserverd'):
                    component = component_for('', process)
                    if component:
                        report['evidence'].append({'category': component+'_error', 'component': component, 'source': 'historical_crash',
                                                   'time': header.get('timestamp') or modified.isoformat(),
                                                   'message': f'تقرير انهيار سابق للخدمة {process}: '+posixpath.basename(path)})
                # Only explicit panicString, not an incidental driver in a stack trace.
                panic = re.search(r'"panicString"\s*:\s*"((?:\\.|[^"\\])*)"', text)
                if panic:
                    snippet = panic.group(1)[:16000].replace('\\n', '\n')
                    for line in snippet.splitlines():
                        category = classify(line)
                        if category:
                            component = component_for(line)
                            report['evidence'].append({'category': category, 'component': component, 'source': 'historical_panic', 'time': modified.isoformat(), 'message': redact_nfc(line) if component == 'nfc' else line[:1500]})
            report['coverage']['crashes'] = {'status': 'completed', 'files_read': len(report['crash_reports']),
                                             'note': 'قراءة الملفات المتاحة المطابقة خلال 7 أيام. لا يعني خلو القائمة عدم وقوع عطل؛ لم يُستخدم crash mover.'}

    async def live(self, lockdown, report, emit, stop, seconds):
        deadline = time.monotonic() + seconds
        count = 0
        camera_count = 0
        buffer = EvidenceBuffer()
        capture_start = time.time() + report.get('device_clock_offset_seconds', 0)
        stale = 0
        progress_last = None
        phase_last = None
        report['coverage']['live'] = {'status': 'starting', 'requested_seconds': seconds, 'received': 0}

        def handle(message, process='', level='', timestamp='', subsystem=''):
            nonlocal count, camera_count, stale
            count += 1
            if timestamp:
                try:
                    if dt.datetime.fromisoformat(timestamp).timestamp() < capture_start - 1:
                        stale += 1
                        return
                except ValueError:
                    pass
            if not relevant(message+' '+subsystem, process):
                return
            camera_count += 1
            record = {'source': 'live', 'time': timestamp, 'process': process, 'level': level, 'message': message[:3000],
                      'phase': phase_last or 'starting', 'subsystem': subsystem}
            evidence = buffer.add(record)
            if evidence is not None:
                emit('evidence', evidence)

        async def consume(service, modern):
            nonlocal count, progress_last, phase_last
            async with service:
                iterator = service.syslog(stream_flags=int(OsActivityStreamFlag.PROMISCUOUS | OsActivityStreamFlag.INFO | OsActivityStreamFlag.NO_SENSITIVE)) if modern else service.watch()
                # Poll a pending read without cancelling it every second.
                pending = asyncio.create_task(anext(iterator))
                try:
                    while time.monotonic() < deadline and not stop.is_set():
                        done, _ = await asyncio.wait({pending}, timeout=min(1, max(0.01, deadline-time.monotonic())))
                        if pending in done:
                            entry = pending.result()
                            if modern:
                                label = getattr(entry, 'label', None)
                                subsystem = getattr(label, 'subsystem', '') if label else ''
                                handle(entry.message, posixpath.basename(entry.filename), entry.level.name, entry.timestamp.isoformat(), subsystem)
                            else:
                                line = entry.decode('utf-8', errors='replace') if isinstance(entry, bytes) else str(entry)
                                handle(line, timestamp=dt.datetime.now().astimezone().isoformat())
                            pending = asyncio.create_task(anext(iterator))
                        remaining = max(0, int(deadline-time.monotonic()))
                        if remaining != progress_last:
                            emit('progress', {'remaining': remaining, 'total': seconds})
                            progress_last = remaining
                        elapsed = seconds - remaining
                        phase, instruction = stage_for(elapsed)
                        if phase != phase_last:
                            emit('stage', {'phase': phase, 'instruction': instruction})
                            phase_last = phase
                finally:
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
                    await iterator.aclose()
        method = 'os_trace'
        try:
            await consume(OsTraceService(lockdown), True)
        except Exception as exc:
            report['coverage']['live']['os_trace_error'] = error_text(exc)
            if count or stop.is_set() or time.monotonic() >= deadline:
                report['coverage']['live'].update(status='interrupted', error=error_text(exc))
            else:
                method = 'syslog_relay'
                try:
                    await consume(SyslogService(lockdown), False)
                except Exception as fallback:
                    report['coverage']['live'].update(status='unavailable', error=error_text(fallback))
        if report['coverage']['live']['status'] == 'starting':
            report['coverage']['live']['status'] = 'cancelled' if stop.is_set() else ('completed' if count else 'no_data')
        report['evidence'].extend(buffer.items.values())
        report['evidence_counts'] = dict(buffer.counts)
        report['camera_log'] = list(buffer.context)
        report['nfc_log'] = list(buffer.nfc_context)
        report['coverage']['live'].update(method=method, received=count, camera_lines=camera_count,
                                        captured_camera_lines=len(report['camera_log']),
                                        discarded_pre_capture=stale, distinct_evidence_retained=len(buffer.items),
                                        component_failures=dict(buffer.component_counts),
                                        component_activity=dict(buffer.activity_counts), nfc_events=dict(buffer.nfc_events),
                                        distinct_evidence_evicted=buffer.evicted, retention='آخر 900 سطر سياق و150 سطر NFC مستقل، و1200 فشل مميز مع أولوية الاحتفاظ بأدلة NFC. تبقى التعدادات الكاملة.',
                                        note='المراحل إرشادات تجربة على الهاتف؛ لا تعني تنفيذ اختبار وظيفي معتمد أو اجتياز العتاد.')

    async def restart_device(self, device):
        """One supported restart request. Never reset settings, erase, or alter Face ID."""
        lockdown = await asyncio.wait_for(create_using_usbmux(serial=device.serial, connection_type='USB', pair_timeout=10), 20)
        try:
            if lockdown.all_values.get('DeviceClass') != 'iPhone':
                raise ValueError('الجهاز ليس آيفونًا.')
            async with asyncio.timeout(12):
                async with DiagnosticsService(lockdown) as diagnostic:
                    await diagnostic.restart()
            return {'action': 'restart', 'status': 'request_accepted', 'time': dt.datetime.now().astimezone().isoformat(),
                    'note': 'قُبل الطلب؛ لا تُعد هذه نتيجة إصلاح. يلزم رصد انقطاع الاتصال وعودته ثم إعادة الفحص.'}
        finally:
            await asyncio.wait_for(lockdown.close(), 3)
