import asyncio
import datetime as dt
import html
import json
import logging
import os
from pathlib import Path
import queue
import sys
import threading
import time
import traceback
import webbrowser
from analysis_engine import compare_reports

STATUS_LABELS = {'error_observed': 'مؤشر فشل مرصود', 'activity_only': 'نشاط خدمة فقط', 'not_verified': 'لم يُختبر',
                 'telemetry_only': 'بيانات فقط', 'usb_data_connection_only': 'اتصال USB فقط'}


def telemetry_text(report):
    values = []
    battery = report.get('battery') or {}
    if isinstance(battery.get('BatteryCurrentCapacity'), (int, float)):
        values.append(f"شحن البطارية: {battery['BatteryCurrentCapacity']}%")
    if isinstance(battery.get('BatteryIsCharging'), bool):
        values.append('الشحن جارٍ' if battery['BatteryIsCharging'] else 'الشحن غير جارٍ وقت القراءة')
    cycles = (report.get('diagnostics_relay') or {}).get('GasGauge', {}).get('CycleCount')
    if isinstance(cycles, int): values.append(f'دورات بطارية مبلّغ عنها: {cycles}')
    storage = report.get('storage') or {}
    available = storage.get('AmountDataAvailable')
    if isinstance(available, (int, float)): values.append(f'مساحة متاحة مبلّغ عنها: {available / 1e9:.1f} GB')
    return ' • '.join(values) if values else 'لا توجد قراءات بطارية/مساحة متاحة في هذا التقرير.'

APP_DIR = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).parent
DATA_DIR = APP_DIR / 'Reports'
try:
    DATA_DIR.mkdir(exist_ok=True)
except OSError:
    DATA_DIR = Path(os.environ.get('LOCALAPPDATA', os.environ.get('TEMP', '.'))) / 'iPhone-AutoCheck' / 'Reports'
    DATA_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(filename=DATA_DIR / 'app.log', encoding='utf-8', level=logging.WARNING,
                    format='%(asctime)s %(levelname)s %(message)s')


def save_report(report):
    stem = dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    path = DATA_DIR / f'iPhone-{stem}.html'
    (DATA_DIR / f'iPhone-{stem}.json').write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    esc = lambda x: html.escape(str(x))
    findings = ''.join(f'<section><h2>{esc(f["title"])} ({f["count"]})</h2><p>{esc(f["interpretation"])}</p>' + ''.join(
        f'<pre>{esc(e.get("time", ""))} | {esc(e["source"])}\n{esc(e["message"])}</pre>' for e in f['examples']) + '</section>' for f in report['analysis']['findings'])
    components = report['analysis'].get('components', {})
    component_rows = ''.join(f'<tr><td>{esc(c["title"])}</td><td>{esc(STATUS_LABELS.get(c["status"], c["status"]))}</td><td>{c["evidence_count"]}</td><td>{esc(c["explanation"])} {esc(c.get("required_test", ""))}</td></tr>' for c in components.values())
    component_html = '<section><h2>تغطية العتاد: ليس اختبار سلامة شاملًا</h2><table><tr><th>المكوّن</th><th>ما تحقق</th><th>رسائل فشل</th><th>التفسير والاختبار المطلوب</th></tr>'+component_rows+'</table></section>'
    nfc_html = '<section><h2>NFC</h2><p>'+esc(report['analysis'].get('nfc', {}).get('suspected_cause', 'لا توجد بيانات.'))+'</p><p>اختبار RF/الهوائي: لم يُنفذ. إضافة البطاقة ليست اختبار اتصال لاسلكي. لا يُنفذ البرنامج دفعًا.</p><pre>'+esc(json.dumps(report.get('nfc_log', []), ensure_ascii=False, indent=2))+'</pre></section>'
    intervention = ''
    if report.get('intervention'):
        intervention = '<section><h2>محاولة الاستعادة البرمجية والمقارنة</h2><pre>'+esc(json.dumps(report['intervention'], ensure_ascii=False, indent=2))+'</pre></section>'
    document = f'''<!doctype html><html lang="ar" dir="rtl"><meta charset="utf-8"><title>تقرير عتاد الآيفون وNFC</title>
<style>body{{font:17px Segoe UI,sans-serif;max-width:1000px;margin:40px auto;padding:24px;background:#f4f7fb;color:#13253c}}section{{padding:20px;background:white;margin:18px 0;border-radius:12px}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;direction:ltr;text-align:left;font-size:13px}}h1{{color:#1458ae}}</style>
<style>table{{width:100%;border-collapse:collapse;font-size:14px}}th,td{{padding:10px;border:1px solid #d1ddeb;text-align:right}}th{{background:#e2ecfa}}</style>
<h1>iPhone Hardware & NFC Check 4</h1><p>{esc(report['started'])}</p><section><h2>{esc(report['analysis']['conclusion'])}</h2>
<p>السبب الجذري: غير محسوم. تصنيف الرسائل آلي واستدلالي؛ لا يثبت تلف قطعة بعينها.</p>
<p>تفسير NFC: {esc(report['analysis'].get('suspected_cause', ''))}</p><p>الجهاز: {esc(report['device'])}</p><p>{esc(telemetry_text(report))}</p><p>هذه القراءات ليست اختبار سعة بطارية أو سلامة تخزين.</p></section>{component_html}{nfc_html}{intervention}{findings}
<section><h2>تغطية الفحص والأخطاء</h2><pre>{esc(json.dumps(report['coverage'], ensure_ascii=False, indent=2))}</pre></section>
<section><h2>حدود النتيجة</h2><p>{esc(' • '.join(report['limits']))}</p><p>لا يجري البرنامج مسحًا أو تفليشًا أو إصلاح عتاد أو معايرة. إعادة التشغيل إجراء اختياري من الزر فقط. السجلات قد تتضمن بيانات خاصة؛ راجعها قبل مشاركتها.</p></section>
<section><h2>سياق سجلات العتاد المحفوظ</h2><pre>{esc(json.dumps(report['camera_log'], ensure_ascii=False, indent=2))}</pre></section>
<p><a href="https://support.apple.com/en-us/101965">فحوص Apple الرسمية</a> · <a href="https://github.com/doronz88/pymobiledevice3">مكتبة الاتصال</a></p></html>'''
    path.write_text(document, encoding='utf-8')
    return path


class Controller:
    def __init__(self, events, backend=None):
        self.events = events
        self.stop = threading.Event()
        self.rescan = threading.Event()
        self.quit = threading.Event()
        self.backend = backend
        self.repair_requested = threading.Event()
        self.latest_device = None
        self.latest_report = None
        self.auto_repair_enabled = threading.Event()
        self.auto_repair_attempted = set()

    def emit(self, kind, value):
        self.events.put((kind, value))

    def publish(self, report):
        try:
            path = save_report(report)
            self.emit('report', (report, path))
        except Exception:
            logging.exception('Report saving failed')
            self.emit('status', 'تعذر حفظ التقرير. التفاصيل في app.log.')

    async def repair_workflow(self, reconnect_timeout=180, poll_interval=.5):
        """Run only after explicit button confirmation; never retry the restart request."""
        device, before = self.latest_device, self.latest_report
        if device is None or before is None or before.get('coverage', {}).get('pairing', {}).get('status') != 'completed':
            self.emit('status', 'يلزم فحص ناجح للاتصال بالآيفون أولًا قبل طلب إعادة التشغيل.')
            return
        self.stop.clear()
        self.emit('scan_start', None)
        action = {'action': 'restart', 'repair_verified': False, 'baseline_report_time': before['started']}
        try:
            devices = await self.backend.devices()
            if len(devices) != 1 or devices[0].serial != device.serial:
                raise RuntimeError('يجب توصيل آيفون واحد فقط، وهو الجهاز نفسه الذي فُحص.')
            self.emit('status', 'إرسال طلب إعادة تشغيل واحد إلى الآيفون. احفظ أي عمل جارٍ على الهاتف.')
            action.update(await self.backend.restart_device(device))
            self.emit('stage', {'phase': 'reboot', 'instruction': 'انتظار إعادة تشغيل الآيفون. عند عودته أدخل رمز القفل على الهاتف أولًا، ثم اتبع مراحل الفحص.'})
            deadline = time.monotonic() + reconnect_timeout
            detached = False
            next_scan = 0
            while time.monotonic() < deadline and not self.quit.is_set() and not self.stop.is_set():
                try:
                    connected = await self.backend.devices()
                except Exception:
                    # Losing the Windows daemon is not proof the iPhone rebooted.
                    connected = None
                if connected is not None:
                    same = next((d for d in connected if d.serial == device.serial), None)
                    if same is None:
                        detached = True
                    elif detached and time.monotonic() >= next_scan:
                        action.update(usb_detach_observed=True, usb_reconnect_observed=True)
                        after = await self.backend.scan(same, self.emit, self.stop)
                        action['comparison'] = compare_reports(before, after)
                        after['intervention'] = dict(action)
                        self.publish(after)
                        if after.get('coverage', {}).get('pairing', {}).get('status') == 'completed':
                            self.latest_report = after
                            return
                        self.emit('status', 'عاد اتصال USB لكن الفحص يحتاج فتح قفل الهاتف/الوثوق. ستُعاد محاولة القراءة، دون تكرار إعادة التشغيل.')
                        next_scan = time.monotonic() + 15
                await asyncio.sleep(poll_interval)
            action.update(status='cancelled' if self.stop.is_set() or self.quit.is_set() else 'reconnect_not_verified', usb_detach_observed=detached)
            action['note'] = 'لم يكتمل التحقق بعد الإجراء. افتح قفل الهاتف وأعد الفحص؛ لم يُثبت إصلاح العطل.'
        except Exception as exc:
            action.update(status='failed', error=f'{type(exc).__name__}: {exc}', note='لم يُثبت الإصلاح. لا يُعاد إرسال طلب التشغيل تلقائيًا.')
        finally:
            self.emit('scan_end', None)
        # Save even a failed/cancelled intervention, without relabelling old logs as new.
        result = {**before, 'intervention': action, 'started': dt.datetime.now().astimezone().isoformat(), 'finished': dt.datetime.now().astimezone().isoformat(),
                  'evidence': [], 'camera_log': [], 'coverage': {'intervention': {'status': action['status']}},
                  'analysis': {'conclusion': action.get('note', 'لم يُثبت الإصلاح.'), 'findings': [], 'root_cause': 'undetermined'}}
        self.publish(result)

    async def run(self):
        if self.backend is None:
            from device_backend import PhoneBackend
            self.backend = PhoneBackend()
        completed = set()
        retry_at = {}
        last_error = ''
        while not self.quit.is_set():
            try:
                if self.repair_requested.is_set():
                    self.repair_requested.clear()
                    await self.repair_workflow()
                devices = await self.backend.devices()
                last_error = ''
                present = {d.serial for d in devices}
                completed.intersection_update(present)
                retry_at = {k: v for k, v in retry_at.items() if k in present}
                if self.rescan.is_set():
                    completed.clear(); retry_at.clear(); self.rescan.clear()
                if not devices:
                    self.emit('status', 'بانتظار الآيفون عبر USB… افتح قفله واستخدم كابل بيانات. البرنامج يراقب الاتصال تلقائيًا.')
                for device in devices:
                    if device.serial in completed or time.monotonic() < retry_at.get(device.serial, 0):
                        continue
                    self.stop.clear()
                    self.emit('scan_start', None)
                    report = await self.backend.scan(device, self.emit, self.stop)
                    self.latest_device, self.latest_report = device, report
                    self.publish(report)
                    self.emit('scan_end', None)
                    if report['coverage'].get('connection', {}).get('status') == 'failed':
                        retry_at[device.serial] = time.monotonic() + 15
                    else:
                        completed.add(device.serial)
                        actionable = any(e.get('source') == 'live' and e.get('category') in {
                            'capture_start_failure', 'camera_unavailable', 'faceid_error', 'faceid_hardware_signal', 'sensor_path', 'session', 'nfc_controller', 'nfc_error'
                        } for e in report.get('evidence', []))
                        overcurrent = any(e.get('category') == 'nfc_overcurrent' for e in report.get('evidence', []))
                        if (self.auto_repair_enabled.is_set() and actionable and not self.stop.is_set()
                                and not overcurrent
                                and report.get('coverage', {}).get('live', {}).get('status') == 'completed'
                                and device.serial not in self.auto_repair_attempted):
                            self.auto_repair_attempted.add(device.serial)
                            await self.repair_workflow()
                    if self.quit.is_set():
                        break
            except Exception as exc:
                error = f'{type(exc).__name__}: {exc}'
                if error != last_error:
                    logging.warning('USB detection: %s', error)
                    self.emit('connection_error', error)
                    last_error = error
            for _ in range(30):
                if self.quit.is_set() or self.rescan.is_set() or self.repair_requested.is_set():
                    break
                await asyncio.sleep(0.1)

    def start(self):
        def target():
            try:
                asyncio.run(self.run())
            except Exception:
                logging.exception('Worker stopped')
                self.emit('fatal', traceback.format_exc())
        threading.Thread(target=target, daemon=True).start()


def main():
    import tkinter as tk
    from tkinter import ttk, messagebox
    root = tk.Tk()
    root.title('iPhone Hardware & NFC Check 4')
    root.geometry('1120x850'); root.minsize(960, 760)
    root.configure(bg='#eff4fa')
    style = ttk.Style(); style.theme_use('clam')
    style.configure('TButton', font=('Segoe UI', 11), padding=10)
    style.configure('TNotebook.Tab', font=('Segoe UI', 11), padding=(14, 8))
    top = tk.Frame(root, bg='#17395f', padx=22, pady=16); top.pack(fill='x')
    tk.Label(top, text='iPhone Hardware & NFC Check 4', font=('Segoe UI', 23, 'bold'), bg='#17395f', fg='white').pack(anchor='e')
    tk.Label(top, text='مؤشرات العتاد • قسم NFC مستقل • تغطية الفحص وحدوده لكل مكوّن', font=('Segoe UI', 12), bg='#17395f', fg='#d9eaff').pack(anchor='e')
    status = tk.StringVar(value='جارٍ بدء مراقبة USB…')
    tk.Label(root, textvariable=status, wraplength=960, justify='right', anchor='e', font=('Segoe UI', 12), bg='#eff4fa', padx=20, pady=12).pack(fill='x')
    device_label = tk.StringVar(value='وصّل هاتفك وافتح قفله. قد يلزم قبول «الوثوق بهذا الكمبيوتر» مرة واحدة.')
    tk.Label(root, textvariable=device_label, anchor='e', font=('Segoe UI', 11), bg='#eff4fa', padx=20).pack(fill='x')
    stage = tk.StringVar(value='تُجمع الأدلة تلقائيًا؛ تجربة NFC والعتاد الوظيفية تتم على الهاتف.')
    tk.Label(root, textvariable=stage, wraplength=1000, justify='right', anchor='e', font=('Segoe UI', 12, 'bold'), bg='#e0edff', padx=20, pady=12).pack(fill='x')
    bar = ttk.Progressbar(root, maximum=180, mode='determinate'); bar.pack(fill='x', padx=20, pady=12)
    buttons = tk.Frame(root, bg='#eff4fa'); buttons.pack(fill='x', padx=20)
    events = queue.Queue(); controller = Controller(events)
    current = {'path': None, 'busy': False}
    def rescan():
        if current['busy']:
            return
        controller.rescan.set(); status.set('جارٍ إعادة البحث…')
    rescan_button = ttk.Button(buttons, text='إعادة الفحص', command=rescan); rescan_button.pack(side='right', padx=4)
    ttk.Button(buttons, text='إيقاف الرصد الحالي', command=controller.stop.set).pack(side='right', padx=4)
    ttk.Button(buttons, text='مجلد التقارير', command=lambda: os.startfile(DATA_DIR)).pack(side='left', padx=4)
    def open_report():
        if current['path']:
            webbrowser.open(current['path'].as_uri())
        else:
            messagebox.showinfo('التقرير', 'سيُحفظ التقرير تلقائيًا بعد الفحص. لا يوجد تقرير بعد.')
    ttk.Button(buttons, text='فتح آخر تقرير', command=open_report).pack(side='left', padx=4)
    repair_row = tk.Frame(root, bg='#eff4fa'); repair_row.pack(fill='x', padx=20, pady=(8, 0))
    def repair():
        if current['busy']:
            return
        if messagebox.askyesno('محاولة استعادة برمجية', 'سيُرسل طلب إعادة تشغيل واحد إلى الآيفون، ثم يُعاد الفحص تلقائيًا بعد عودته.\nاحفظ عملك على الهاتف. لا يُمسح الهاتف ولا تُغيّر إعدادات Face ID.\nهذا الإجراء قد يساعد تعليقًا مؤقتًا، لكنه لا يصلح حساسًا تالفًا أو يُجري معايرة.\nبعد التشغيل أدخل رمز القفل على الهاتف أولًا.\n\nهل تريد بدء إعادة التشغيل وإعادة الفحص؟'):
            current['busy'] = True; repair_button.configure(state='disabled'); rescan_button.configure(state='disabled')
            controller.repair_requested.set()
    repair_button = ttk.Button(repair_row, text='محاولة استعادة برمجية: إعادة تشغيل وفحص', command=repair, state='disabled')
    repair_button.pack(side='right')
    ttk.Button(repair_row, text='دليل معايرة Repair Assistant', command=lambda: webbrowser.open('https://support.apple.com/en-us/120579')).pack(side='left')
    automatic = tk.BooleanVar(value=False)
    def toggle_automatic():
        if automatic.get():
            if not messagebox.askyesno('تفعيل محاولة الاستعادة التلقائية', 'بعد الفحص قد يعيد البرنامج تشغيل الآيفون مرة واحدة إذا رصد فشلًا صريحًا، ثم يعيد الفحص. احفظ عملك على الهاتف.\nلا يُجري معايرة ولا يصلح قطعة تالفة. يلزم فتح قفل الهاتف بعد التشغيل.\n\nهل تفعّل المحاولة التلقائية لهذه الجلسة؟'):
                automatic.set(False)
                return
            controller.auto_repair_enabled.set()
            if not current['busy']:
                controller.rescan.set()
        else:
            controller.auto_repair_enabled.clear()
    tk.Checkbutton(root, text='محاولة استعادة تلقائية واحدة عند رصد فشل — يعيد تشغيل الآيفون', variable=automatic,
                   command=toggle_automatic, bg='#eff4fa', font=('Segoe UI', 11), anchor='e').pack(fill='x', padx=20, pady=(6, 0))
    tabs = ttk.Notebook(root); tabs.pack(fill='both', expand=True, padx=20, pady=12)
    def textbox(title):
        frame = tk.Frame(tabs); tabs.add(frame, text=title)
        scrollbar = ttk.Scrollbar(frame); scrollbar.pack(side='left', fill='y')
        text = tk.Text(frame, wrap='word', font=('Segoe UI', 11), padx=16, pady=12, yscrollcommand=scrollbar.set)
        text.tag_configure('rtl', justify='right'); text.pack(fill='both', expand=True)
        scrollbar.configure(command=text.yview)
        return text
    result_box = textbox('النتيجة')
    hardware_frame = tk.Frame(tabs); tabs.add(hardware_frame, text='تغطية العتاد')
    hardware_scroll = ttk.Scrollbar(hardware_frame); hardware_scroll.pack(side='left', fill='y')
    hardware_table = ttk.Treeview(hardware_frame, columns=('component', 'coverage', 'errors'), show='headings', yscrollcommand=hardware_scroll.set)
    for key, heading, width in [('component', 'المكوّن', 320), ('coverage', 'ما تحقق فعلًا', 360), ('errors', 'رسائل فشل مرصودة', 180)]:
        hardware_table.heading(key, text=heading); hardware_table.column(key, width=width, anchor='e')
    hardware_table.pack(fill='both', expand=True); hardware_scroll.configure(command=hardware_table.yview)
    nfc_box = textbox('NFC')
    log_box = textbox('الأدلة المباشرة')
    help_box = textbox('التشغيل وحدود الفحص')
    def replace(box, text):
        box.configure(state='normal'); box.delete('1.0', 'end'); box.insert('end', text, 'rtl'); box.configure(state='disabled')
    replace(result_box, 'يبدأ جمع مؤشرات العتاد وNFC تلقائيًا عند الاتصال.\n\nكل مكوّن يظهر كبيانات فقط أو نشاط خدمة أو مؤشر فشل أو لم يُختبر. لا يعني غياب الأخطاء أن القطعة سليمة.\n\nاتبع المراحل على الهاتف خلال 180 ثانية، ثم راجع تبويب NFC وتغطية العتاد. زر الاستعادة الاختياري يعيد تشغيل الهاتف فقط ثم يعيد الفحص، دون مسح.')
    replace(nfc_box, 'NFC: نجاح إضافة بطاقة لا يختبر الهوائي أو الاتصال بالقارئ.\n\nجهّز ملصق NFC/NDEF معروفًا يعمل، وجرّب قراءته أثناء مرحلة NFC. كثير من بطاقات الدخول لا تعمل كوسم NFC قابل للقراءة على الآيفون.\n\nستُفصل أخطاء المتحكم عن المهلة/عدم استجابة الوسم وعن صلاحيات التطبيق ورسائل الدفع. لا يُنفذ البرنامج معاملة دفع ولا يقرأ بطاقاتك أو مفاتيحها.\n\nتعطل Face ID لا يثبت تعطل NFC؛ المصادقة مرحلة منفصلة، ويمكن لوسائل الدفع المدعومة استخدام رمز القفل حسب شروطها.')
    replace(log_box, 'ستظهر هنا رسائل فشل مرتبطة بالعتاد مع المكوّن والمصدر.\n')
    replace(help_box, '''1. شغّل البرنامج ثم وصّل الآيفون بكابل بيانات مباشرة بالكمبيوتر.
2. افتح قفل الهاتف واقبل «الوثوق». يبدأ جمع البيانات تلقائيًا.
3. اتبع مراحل الرصد (180 ثانية): NFC، الكاميرات وFace ID، الاتصالات والصوت، الشاشة والأزرار والحساسات، ثم إعادة NFC. لا تُدخل نتائج؛ تُقرأ السجلات تلقائيًا.
4. راجع النتيجة وتغطية الفحص، ثم افتح التقرير المحفوظ تلقائيًا.

إذا لم يعمل الاتصال: ثبّت Apple Devices من Microsoft Store أو iTunes من موقع Apple لتوفير خدمة Apple Mobile Device والتعريفات، ثم أعد توصيل الهاتف. لا تحتاج تثبيت Python أو تشغيل PowerShell.

القدرات: بيانات البطارية والطاقة والتخزين المتاحة، وتقارير وسجلات NFC والكاميرات وTrueDepth وWi-Fi وBluetooth والمودم وGPS والصوت والشاشة واللمس والأزرار والحساسات والشحن والحرارة عند توفرها. هذه بيانات ومؤشرات وليست اختبارات سلامة كهربائية لكل مكوّن.

NFC: يُرصد nfcd/CoreNFC عبر السجل، ولا يُشغّل اختبار RF/الهوائي أو العنصر الآمن من USB. البطاقة المضافة قد تكون سليمة بينما يفشل الاتصال بالقارئ، وقد تفشل المصادقة أو البطاقة رغم سلامة NFC. لا يلزم إجراء عملية دفع لاختبار الجمع. لا يُحتفظ بمعرفات NFC الطويلة أو APDU/payload في التقرير.

التفسير استدلالي وليس تشخيصًا معتمدًا: أخطاء الحساس لا تعيّن قطعة تالفة، وانهيار تطبيق لا يثبت أن السبب برمجي وحده. لا يوجد فحص صورة أو قياس كهربائي ولا إصلاح عتاد عبر الكابل. إذا لم يظهر السبب تُكتب «غير محسوم».

محاولة الاستعادة البرمجية: زر اختياري يرسل إعادة تشغيل واحدة ويقرأ السجل مجددًا بعد رجوع USB وفتح القفل. يمكن تفعيل مربع المحاولة التلقائية لهذه الجلسة؛ عند رصد فشل حي صريح يطلب إعادة تشغيل واحدة لكل جهاز، دون تكرار تلقائي. تعرض المقارنة ما تكرر وما لم يتكرر، ولا تعلن نجاح الإصلاح دون اختبار. لا يوجد تفليش أو مسح أو تعديل لإعدادات Face ID أو تجاوز لحمايته. المعايرة عبر Repair Assistant الرسمي على الهاتف فقط.

خصوصية: كل التحليل محلي. لا تُرفع السجلات ولا تُنسخ الصور أو الرسائل أو قوالب الوجه أو محتويات Wallet. راجع التقرير قبل مشاركته.

عند الإغلاق يُوقف البرنامج المراقبة. لا تُثبت خدمة تعمل في الخلفية. بعد إعادة التوصيل يبدأ فحص جديد تلقائيًا. يمكن إعادة الفحص بالزر.

المراجع في SOURCES.txt. تفاصيل أخطاء التشغيل في Reports/app.log. البرنامج مستقل عن Apple.''')
    bottom = tk.Frame(root, bg='#eff4fa'); bottom.pack(fill='x', padx=20, pady=(0, 12))
    ttk.Button(bottom, text='فحوص Apple الرسمية', command=lambda: webbrowser.open('https://support.apple.com/en-us/101965')).pack(side='right')
    ttk.Button(bottom, text='Apple Devices — Microsoft Store', command=lambda: webbrowser.open('https://apps.microsoft.com/detail/9np83lwlpz9k')).pack(side='left')
    def ui_exception(exc_type, value, tb):
        logging.error('UI error', exc_info=(exc_type, value, tb))
        messagebox.showerror('خطأ', f'حدث خطأ: {value}\nالتفاصيل في {DATA_DIR / "app.log"}')
    root.report_callback_exception = ui_exception
    def drain():
        try:
            while True:
                kind, value = events.get_nowait()
                if kind == 'status':
                    status.set(value)
                elif kind == 'connection_error':
                    status.set('خدمة اتصال Apple غير متاحة. ثبّت Apple Devices / iTunes ثم أعد التوصيل؛ ستُعاد المحاولة تلقائيًا.')
                    replace(result_box, 'لم يبدأ فحص الهاتف.\n\nخطأ الاتصال:\n'+value+'\n\nهذه مشكلة وصول من الكمبيوتر، وليست دليلًا على تلف كاميرا الهاتف.')
                elif kind == 'device':
                    device_label.set(f"{value.get('ProductType')}  |  iOS {value.get('ProductVersion')}  |  USB")
                elif kind == 'scan_start':
                    current['busy'] = True; rescan_button.configure(state='disabled'); bar['value'] = 0
                    repair_button.configure(state='disabled')
                    hardware_table.delete(*hardware_table.get_children())
                    replace(nfc_box, 'جارٍ رصد NFC. قرّب وسمًا معروفًا يعمل عندما تظهر مرحلة NFC. عدم ظهور رسالة لا يثبت السلامة.')
                    replace(log_box, 'جارٍ جمع الأدلة…\n'); replace(result_box, 'الفحص جارٍ. تُقرأ النتائج تلقائيًا.\nقد يطلب الآيفون فتح القفل وقبول الوثوق.')
                elif kind == 'scan_end':
                    current['busy'] = False; rescan_button.configure(state='normal')
                    paired = (controller.latest_report or {}).get('coverage', {}).get('pairing', {}).get('status') == 'completed'
                    repair_button.configure(state='normal' if paired else 'disabled')
                elif kind == 'progress':
                    bar['maximum'] = value['total']; bar['value'] = value['total'] - value['remaining']
                elif kind == 'stage':
                    stage.set(value['instruction'])
                elif kind == 'evidence':
                    log_box.configure(state='normal'); log_box.insert('end', f"\n{value.get('time', '')}\n{value['message']}\n"); log_box.see('end'); log_box.configure(state='disabled')
                elif kind == 'report':
                    report, path = value; current['path'] = path
                    lines = [report['analysis']['conclusion'], '', report['analysis'].get('suspected_cause', ''), '', telemetry_text(report), '', 'السبب الجذري: غير محسوم حتى تأكيد الأدلة.', '']
                    hardware_table.delete(*hardware_table.get_children())
                    for key, component in report['analysis'].get('components', {}).items():
                        hardware_table.insert('', 'end', iid=key, values=(component['title'], STATUS_LABELS.get(component['status'], component['status']), component['evidence_count']))
                    nfc_lines = [report['analysis'].get('nfc', {}).get('suspected_cause', 'لا توجد بيانات كافية.'), '', 'اختبار الهوائي/RF: لم يُنفذ. إضافة بطاقة لا تعني نجاح الاتصال اللاسلكي.', '']
                    for finding in report['analysis']['findings']:
                        if finding['category'].startswith('nfc'):
                            nfc_lines += [finding['title'], finding['interpretation']]
                            nfc_lines += [e['message'] for e in finding['examples']]
                    nfc_lines += ['', 'سياق NFC المحفوظ (مع حجب البيانات):', json.dumps(report.get('nfc_log', []), ensure_ascii=False, indent=2)]
                    replace(nfc_box, '\n'.join(nfc_lines))
                    if report.get('intervention'):
                        lines += ['محاولة الاستعادة البرمجية:', json.dumps(report['intervention'], ensure_ascii=False, indent=2), '']
                    for finding in report['analysis']['findings']:
                        lines += [f"• {finding['title']} ({finding['count']})", finding['interpretation'], '']
                    lines += ['تغطية الفحص:', json.dumps(report['coverage'], ensure_ascii=False, indent=2), '', 'حُفظ التقرير: '+str(path)]
                    replace(result_box, '\n'.join(lines)); tabs.select(0)
                    if report['coverage'].get('connection', {}).get('status') == 'failed':
                        status.set('تعذر الوصول للآيفون. افتح قفله واقبل الوثوق؛ ستُعاد المحاولة تلقائيًا خلال 15 ثانية.')
                    else:
                        status.set('انتهى جمع البيانات وحُفظ التقرير تلقائيًا. افتح النتيجة؛ إعادة التوصيل تبدأ فحصًا جديدًا.')
                elif kind == 'fatal':
                    status.set('توقفت مراقبة USB بسبب خطأ. أعد تشغيل البرنامج؛ التفاصيل محفوظة.')
                    replace(result_box, value)
        except queue.Empty:
            pass
        root.after(150, drain)
    def close():
        controller.quit.set(); controller.stop.set(); root.destroy()
    root.protocol('WM_DELETE_WINDOW', close)
    if '--gui-smoke' in sys.argv:
        from analysis_engine import summarize
        smoke_report = {'started': 'اختبار واجهة ببيانات اصطناعية', 'device': {}, 'coverage': {}, 'evidence': [], 'camera_log': [], 'nfc_log': [], 'limits': []}
        smoke_report['analysis'] = summarize([], {})
        events.put(('report', (smoke_report, DATA_DIR / 'synthetic-ui-test.html')))
        root.after(1800, close)
    else:
        controller.start()
    root.after(150, drain); root.mainloop()


if __name__ == '__main__':
    try:
        if '--probe' in sys.argv:
            from device_backend import PhoneBackend
            try:
                devices = asyncio.run(PhoneBackend().devices())
                output = {'backend_imports': 'ok', 'usb_devices': len(devices)}
            except Exception as exc:
                output = {'backend_imports': 'ok', 'connection': 'unavailable', 'error': f'{type(exc).__name__}: {exc}'}
            target = Path(sys.argv[sys.argv.index('--probe') + 1])
            target.write_text(json.dumps(output, indent=2), encoding='utf-8')
        else:
            main()
    except Exception:
        logging.exception('Startup failure')
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, 'تعذر بدء البرنامج. التفاصيل في:\n'+str(DATA_DIR / 'app.log')+'\n\n'+traceback.format_exc()[-1800:], 'iPhone AutoCheck — خطأ تشغيل', 0x10)
