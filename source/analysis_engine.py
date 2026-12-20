"""Hardware log triage. Presence, telemetry, and functional tests are distinct."""
from collections import Counter, OrderedDict, deque
import re

FACE = re.compile(r'face[ _-]?id|truedepth|pearl', re.I)
FRONT = re.compile(r'front[ _-]?(?:facing[ _-]?)?camera|front[ _-]?facing|FrontWide|FrontPearl', re.I)
NFC = re.compile(r'\bnfc\b|\bnfcd\b|nearfield|\bNDEF\b|NFCC|NFCController|AppleNFC|CoreNFC', re.I)
CAMERA = re.compile(r'camera|appleh\d+cam|avcapture|figcapture|captureSession|ISP|FrontWide|FrontPearl', re.I)
NOISE = re.compile(r'_osStateData|unavailablereasons|GetLuxInfo|Incoming query from client|API has been deprecated|Setting .*timeout|timeout (?:to|is|=)|timeout\s*[:=]\s*\d+|state transition timeout|reset attention lost timeout|report.*(?:analyticsd|statistics)|Audit:.*would reject|not an error|ADJasperColorInFieldCalibration|Jasper Calibration|ToF-Color infield calibration|Notifications disabled|SupportedPropertiesDictionary|no face (?:detected|found)|face not (?:detected|found)|match (?:failed|failure)|AVHaptic|AVAudioSessionNotification|CA Event|app_launch_measurement|CoreMotion\.plist|SecTaskLoadEntitlements|camera-button-location|Failed to retrieve signing ID|SelfTriggerDetector.*(?:speaker is inactive|speaker volume is low)|Live symbol reads cannot be performed when haptics are inactive|fetching current digital mode', re.I)
FAILURE = re.compile(r'\bfail(?:ed|ure|s)?\b|\berror\b|\bfatal\b|timed out|timeout (?:error|expired|waiting)|due to (?:a )?timeout|\b(?:tag|reader).*timeout\b|\bcrash(?:ed)?\b|\bfault\b|cannot|unable|denied|declined|not allowed|not (?:responding|detected|available)|\b(?:controller|sensor|camera|device|hardware)\b.{0,30}\b(?:unavailable|disabled)\b', re.I)

COMPONENTS = {
    'nfc': ('NFC والاتصال اللاتلامسي', 'تحتاج تجربة وسم NFC معروف يعمل. لا يعني قبول إضافة بطاقة أن الهوائي أو الدفع اللاتلامسي سليم.'),
    'front_camera': ('الكاميرا الأمامية', 'تجربة التصوير الأمامي على الهاتف واختبار Apple لجودة الصورة.'),
    'rear_camera': ('الكاميرا الخلفية', 'تجربة العدسات الخلفية واختبار Apple لجودة الصورة.'),
    'faceid_truedepth': ('Face ID / TrueDepth', 'اختبار Face ID الرسمي؛ لا تُجرى معايرة أو مطابقة وجه من الكمبيوتر.'),
    'camera_unspecified': ('مسار الكاميرا العام', 'رسائل الكاميرا التي لا تحدد العدسة؛ أرقام القنوات لا تعيّن عدسة دون خريطة موثقة.'),
    'wifi': ('Wi-Fi', 'اختبار الاتصال والبيانات على الهاتف؛ تسجيل خدمة Wi-Fi ليس اختبار راديو.'),
    'bluetooth': ('Bluetooth', 'تجربة ملحق معروف يعمل؛ لا يثبت وجود الخدمة سلامة الهوائي.'),
    'cellular': ('الشبكة الخلوية والمودم', 'اختبار الشبكة قد يتأثر بالشريحة والمشغّل والتغطية، وليس المودم وحده.'),
    'gps': ('GPS وتحديد الموقع', 'اختبار موقع في مكان مكشوف؛ دقة الموقع ليست قياسًا لجميع الحساسات.'),
    'audio': ('السماعات والميكروفونات', 'تشغيل صوت وتسجيل قصير على الهاتف؛ البرنامج لا يسجّل صوتك أو يقيّم جودته.'),
    'display_touch': ('الشاشة واللمس', 'اختبار ألوان ولمس Apple الرسمي؛ لا يُستنتج غياب بكسل تالف من السجل.'),
    'buttons_haptics': ('الأزرار والاهتزاز', 'تجربة الأزرار والاهتزاز على الهاتف؛ لا يضغطها البرنامج عن بعد.'),
    'sensors': ('الحركة والقرب والحساسات', 'الاستشعار يتطلب حركة/تغطية/قياسًا وظيفيًا؛ لا توجد نتيجة سلامة تلقائية لكل حساس.'),
    'battery': ('البطارية والطاقة', 'بيانات البطارية المتاحة ليست اختبار حمل أو قياس السعة الفعلية.'),
    'storage': ('التخزين', 'المساحة المتاحة ليست اختبار قطاعات أو سلامة NAND.'),
    'usb_charging': ('USB والشحن', 'اتصال البيانات عبر USB لا يختبر سرعة الشحن أو الشحن اللاسلكي.'),
    'thermal': ('الحرارة', 'قد يتأثر التشغيل بالحرارة؛ لا نستنتج تلف قطعة من رسالة حرارية وحدها.'),
    'other_hardware': ('بقية مكونات اللوحة وLiDAR والشحن اللاسلكي', 'لم يُنفذ اختبار مستقل لكل شريحة أو هوائي أو دائرة؛ تحتاج أدوات وقياسات وفحوصًا مخصصة.'),
}


def semantic_text(message):
    # Objective-C method labels such as _copyProperty:requireSupported:error: are not error reports.
    text = re.sub(r'[-+]\[[^\]]+\]', ' ', message)
    text = re.sub(r'\b\w+(?::\w+)+:', ' ', text)
    text = re.sub(r'\berror\s*[:=]\s*(?:\(null\)|null|nil|0x0\b|0\b)', ' ', text, flags=re.I)
    return text


def component_for(message, process=''):
    scope = message+' '+process
    if NFC.search(scope) or re.fullmatch(r'nfcd|nfcacd|nfservicesd|nearfieldd', process, re.I): return 'nfc'
    if FACE.search(scope): return 'faceid_truedepth'
    if FRONT.search(message): return 'front_camera'
    if re.search(r'BackWide|BackTele|BackUltra|rear camera|back camera|PortTypeBack', message, re.I): return 'rear_camera'
    if CAMERA.search(scope) or re.fullmatch(r'Camera|cameracaptured|camerad|appleh\d+camerad', process, re.I): return 'camera_unspecified'
    routes = [
        ('wifi', r'\bwi-?fi\b|\bwifid\b|AppleBCMWLAN|IO80211|airportd'),
        ('bluetooth', r'bluetooth|\bbluetoothd\b|BlueTool|AppleBluetooth'),
        ('cellular', r'baseband|CommCenter|AppleCellular|cellular modem|modem (?:crash|error|fail)'),
        ('gps', r'\bGPS\b|\bGNSS\b|AppleGPS'),
        ('audio', r'\bmicrophone\b|speaker|AppleH\d+Audio|\baudiomxd\b|\bmediaserverd\b|\bcoreaudiod\b'),
        ('display_touch', r'AppleMultitouch|multitouch|touchscreen|display panel|IOMobileFramebuffer|backlight'),
        ('buttons_haptics', r'physical button|volume button|power button|haptic|taptic'),
        ('sensors', r'accelerometer|gyroscope|proximity sensor|barometer|AppleSPU|sensord|\bLiDAR\b'),
        ('battery', r'AppleSmartBattery|IOPMPowerSource|gasgauge|battery|powerd'),
        ('storage', r'\bNAND\b|NVMe|ANS2|ANS3|storage controller'),
        ('usb_charging', r'USB controller|USB data|charging|charger|AppleUSB|IOUSB'),
        ('thermal', r'overheat|thermal|temperature sensor')]
    for target, pattern in routes:
        if re.search(pattern, scope, re.I): return target
    return None


def relevant(message, process=''):
    if NOISE.search(message): return False
    if process.lower() in ('locationd', 'symptomsd', 'runningboardd'):
        return bool(re.search(r'GPS|GNSS', message, re.I))
    return component_for(message, process) is not None


def classify(message, level='', process=''):
    if not relevant(message, process): return None
    text = semantic_text(message)
    if re.search(r'\bno (?:camera )?(?:error|failure|fault)s?\b|\berrors?\s*[:=]\s*0\b|\b(?:ret|err)\s*=\s*0x?0\b', text, re.I): return None
    if not FAILURE.search(text): return None
    component = component_for(message, process)
    if component == 'nfc':
        if re.search(r'TxLDO.*OverCurrent|TX.?LDO.*over.?current|over.?current.*TX.?LDO', text, re.I): return 'nfc_overcurrent'
        if re.search(r'issuer|card declined|provision|payment declined|account|merchant', text, re.I): return 'nfc_payment_app'
        if re.search(r'permission|entitlement|not authorized|access denied|restricted|not allowed', text, re.I): return 'nfc_permission'
        if re.search(r'(?:controller|NFCC|NCI|firmware|transport|hardware).*(?:fail|error|not responding|unavailable)|(?:fail|error).*(?:controller|NFCC|NCI|firmware|transport)', text, re.I): return 'nfc_controller'
        if re.search(r'secure element|\beSE\b|\bSE communication', text, re.I): return 'nfc_secure_element'
        if re.search(r'tag.*(?:timeout|timed out|not responding|not detected|connection lost)|(?:timeout|timed out).*(?:tag|reader)|no tag', text, re.I): return 'nfc_rf_session'
        if re.search(r'user cancel|cancelled by user|session invalidat.*cancel', text, re.I): return None
        return 'nfc_error'
    if component == 'faceid_truedepth':
        if re.search(r'kTCC|TCC authorization|identity to kTCCService', text, re.I): return 'faceid_access'
        if re.search(r'finish repair|calibration (?:failed|incomplete|missing)|configuration incomplete', text, re.I): return 'faceid_configuration'
        if re.search(r'hardware|sensor.*(?:failed|not responding|not detected)|i2c|projector|flood illuminator|safety.*disabled', text, re.I): return 'faceid_hardware_signal'
        return 'faceid_error'
    if component in ('front_camera', 'rear_camera', 'camera_unspecified'):
        if not re.search(r'camera|capture|FrontWide|FrontPearl|graph start|session.*(?:runtime|start|commit)|sensor|I2C|ISP|GetCameraConfig', text, re.I): return None
        if re.search(r'i2c|sensor.*(?:not responding|not detected)|(?:sensor|device).*communication.*(?:fail|error)|hardware error', text, re.I): return 'sensor_path'
        if re.search(r'0xE00002C0|-536870208|capture device is empty|no such device|Failed to find device Front', text, re.I): return 'camera_unavailable'
        if re.search(r'-16401|Graph start failed|session could not be started|failed to (?:start|commit)|Cannot Record', text, re.I): return 'capture_start_failure'
        if re.search(r'thermal|overheat|system pressure', text, re.I): return 'pressure'
        if re.search(r'permission denied|not authorized|access denied', text, re.I): return 'access'
        if re.search(r'already used by another process|session.*busy|device.*in use', text, re.I): return 'session'
        if re.search(r'finish repair|calibration (?:failed|incomplete|missing)', text, re.I): return 'camera_configuration'
        return 'camera_error'
    if component == 'cellular' and re.search(r'NETWORK_NOT_READY|no service|not registered|SIM.*(?:missing|not present)', text, re.I): return 'cellular_network'
    if component == 'thermal' and not re.search(r'overheat|over.?temperature|sensor|controller|critical|shutdown', text, re.I): return None
    return component+'_error'


DESCRIPTIONS = {
    'nfc_overcurrent': ('NFC: رسالة تيار زائد في مسار TxLDO', 'نص السجل يذكر TxLDO OverCurrent صراحة. مؤشر على مسار تغذية الإرسال/حمايته، لا قياس كهربائي مستقل ولا تحديد لقطعة أو سبب قصر. يلزم فحص فني، ولا تُعطّل الحماية من البرنامج.'),
    'nfc_controller': ('NFC: فشل متحكم/برنامج تشغيل أو اتصال داخلي', 'رُصد خطأ صريح في مسار المتحكم. قد يكون تشغيلًا أو عتادًا؛ لا يحدد الهوائي أو الشريحة التالفة دون اختبار متخصص.'),
    'nfc_rf_session': ('NFC: تعذر اتصال بالوسم/القارئ أو انتهاء المهلة', 'قد يكون الوسم غير مدعوم أو بعيدًا أو لم يُقدَّم أثناء المهلة. لا يثبت تلف الهوائي أو NFC.'),
    'nfc_secure_element': ('NFC: خطأ متعلق بالعنصر الآمن', 'يحتاج سياقًا وفحصًا رسميًا؛ لا يقرأ البرنامج بطاقات الدفع أو مفاتيحها ولا يعدّل العنصر الآمن.'),
    'nfc_permission': ('NFC: قيود أو صلاحيات تطبيق', 'مؤشر وصول برمجي، وليس إثبات عطل NFC المادي. لا يغيّر البرنامج إعدادات الأمان.'),
    'nfc_payment_app': ('الدفع: رسالة تطبيق/بطاقة وليست تشخيص عتاد', 'رفض البطاقة أو توفيرها أو المصادقة لا يثبت عطل NFC. إضافة البطاقة لا تختبر الاتصال اللاسلكي.'),
    'nfc_error': ('NFC: رسالة فشل تحتاج تفسيرًا', 'السجل لا يكفي لتحديد الشريحة أو الهوائي؛ راجع سياق جلسة القراءة وتجربة وسم معروف يعمل.'),
    'faceid_access': ('Face ID: خطأ صلاحيات تطبيق/خدمة', 'خطأ TCC لا يثبت تلف TrueDepth ولا فشل فحص Face ID الوظيفي.'),
    'cellular_network': ('الشبكة الخلوية: حالة اتصال/شبكة غير جاهزة', 'قد ترتبط بالشريحة أو المشغّل أو التغطية أو توقيت بدء الخدمة؛ لا تثبت تلف المودم.'),
    'faceid_configuration': ('Face ID: رسالة صريحة عن إنهاء إصلاح/معايرة', 'تحقق من سجل القطع والصيانة على الهاتف؛ لا تُستنتج الحاجة إلى Repair Assistant من معايرة صور دورية.'),
    'faceid_hardware_signal': ('TrueDepth: مؤشر فشل في مسار حساس', 'يحتاج اختبار Apple وفحص فني لتحديد الوحدة أو التوصيلات. لا يتجاوز البرنامج تعطيل الحماية.'),
    'faceid_error': ('TrueDepth / Face ID: تعذر تشغيل أو إتاحة', 'يفصل التقرير دليل جهاز TrueDepth عن نتيجة اختبار Face ID نفسه؛ لم يُنفذ اختبار المطابقة المعتمد.'),
    'camera_unavailable': ('الكاميرا: جهاز تصوير غير متاح', 'يثبت تعذر توفير جهاز التصوير للطلب، لا القطعة المسببة. FrontWide/FrontPearl دليل صريح على المسار الأمامي.'),
    'capture_start_failure': ('الكاميرا: فشل بدء جلسة التصوير', 'تكرر فشل تشغيل التصوير لا يحدد إن كان السبب iOS أو قطعة أو توصيلًا.'),
    'sensor_path': ('الكاميرا: فشل اتصال حساس', 'الحساس أو الموصل أو اللوحة أو برنامج التشغيل احتمالات؛ لا تُحدد قطعة بالاسم من الرمز فقط.'),
    'pressure': ('الكاميرا: ضغط حراري/موارد', 'قد يمنع التشغيل مؤقتًا دون تلف قطعة.'),
    'access': ('الكاميرا: رفض وصول', 'راجع صلاحيات التطبيق؛ هذه ليست نتيجة سلامة أو تلف العتاد.'),
    'session': ('الكاميرا: تعارض استخدام', 'قد تساعد إعادة تشغيل واحدة على تعليق مؤقت، دون ضمان الإصلاح.'),
    'camera_configuration': ('الكاميرا: رسالة صريحة عن معايرة/إنهاء إصلاح', 'راجع سجل القطع والصيانة. تُستبعد رسائل Jasper InFieldCalibration من هذا الاستنتاج.'),
    'camera_error': ('الكاميرا: رسالة فشل', 'تحتاج تفسيرًا بالسياق؛ لا تعادل فحص جودة الصورة.'),
    'camera_crash': ('تقرير انهيار سابق للكاميرا', 'ليس اختبارًا حيًا ولا تشخيصًا للسبب الجذري.'),
    'faceid_crash': ('تقرير انهيار سابق لخدمة البيومتري', 'لا يثبت تلف TrueDepth؛ راجع التوقيت.'),
}
for _component, (_title, _limit) in COMPONENTS.items():
    DESCRIPTIONS.setdefault(_component+'_error', (_title+': مؤشر فشل في السجل', _limit+' لا يحدد السجل قطعة تالفة بمفرده.'))


def redact_nfc(message):
    text = re.sub(r'\b(?:APDU|payload|PAN|DPAN|FPAN|credential|cardnumber|tagUID|tagID|AID|UID|token|identifier|serial)\s*[:=].*', '[معرفات/بيانات NFC محجوبة]', message, flags=re.I)
    text = re.sub(r'https?://\S+', '[URL محجوب]', text)
    text = re.sub(r'\b(?:[0-9a-f]{12,}|(?:\d[ -]?){12,19})\b', '[معرف محجوب]', text, flags=re.I)
    return text[:1800]


def fingerprint(item):
    text = re.sub(r'0x[0-9a-fA-F]{8,}', '<address>', item['message'])
    text = re.sub(r'\b(?:pid|PID)[=: ]+\d+', 'pid=<id>', text)
    text = re.sub(r'\(id=\d+', '(id=<id>', text)
    return item.get('category', '')+'|'+item.get('component', '')+'|'+item.get('process', '')+'|'+text


class EvidenceBuffer:
    def __init__(self, limit=1200, context_limit=900):
        self.items = OrderedDict(); self.context = deque(maxlen=context_limit)
        self.nfc_context = deque(maxlen=150); self.counts = Counter(); self.component_counts = Counter()
        self.activity_counts = Counter(); self.nfc_events = Counter(); self.limit = limit; self.evicted = 0

    def add(self, record):
        scope_message = record['message']+' '+record.get('subsystem', '')
        component = component_for(scope_message, record.get('process', ''))
        if component is None: return None
        category = classify(scope_message, record.get('level', ''), record.get('process', ''))
        self.activity_counts[component] += 1
        if component == 'nfc':
            # An observation, not a certified RF test or a successful payment.
            if re.search(r'\b(?:NDEF|tag)\b.*\b(?:read completed|read success|read succeeded|detected|discovered)\b', record['message'], re.I):
                self.nfc_events['tag_activity'] += 1
            if re.search(r'card (?:added|provisioned)|provisioning (?:complete|success)', record['message'], re.I):
                self.nfc_events['provisioning_only'] += 1
            record = {**record, 'message': redact_nfc(record['message'])}
            self.nfc_context.append(record)
        self.context.append(record)
        if not category: return None
        related = ['front_camera'] if component == 'faceid_truedepth' and re.search(r'BuiltInTrueDepthCamera|FrontPearl', record['message'], re.I) else []
        item = {**record, 'category': category, 'component': component, 'related_components': related}
        self.counts[category] += 1; self.component_counts[component] += 1
        for target in related: self.component_counts[target] += 1
        key = fingerprint(item)
        if key in self.items:
            existing = self.items[key]; existing['occurrences'] += 1; existing['last_time'] = record['time']; self.items.move_to_end(key)
            return None
        item.update(occurrences=1, first_time=record['time'], last_time=record['time']); self.items[key] = item
        if len(self.items) > self.limit:
            distribution = Counter(e['component'] for e in self.items.values())
            candidates = {k: v for k, v in distribution.items() if k != 'nfc'} or distribution
            most = max(candidates, key=candidates.get)
            victim = next(k for k, v in self.items.items() if v['component'] == most)
            self.items.pop(victim); self.evicted += 1
        return item


def summarize(evidence, coverage, counts=None):
    grouped = {}
    for item in evidence:
        g = grouped.setdefault(item['category'], {'count': 0, 'examples': []}); g['count'] += item.get('occurrences', 1)
        if len(g['examples']) < 5: g['examples'].append(item)
    for key, count in (counts or {}).items(): grouped.setdefault(key, {'count': count, 'examples': []})
    findings = []
    for key, g in grouped.items():
        title, interpretation = DESCRIPTIONS.get(key, ('رسالة فشل غير محددة', 'لا تحدد قطعة تالفة.'))
        findings.append({'category': key, 'title': title, 'interpretation': interpretation, **g, 'count': (counts or {}).get(key, g['count'])})
    findings.sort(key=lambda f: (0 if f['category'].startswith('nfc') else 1, f['category']))
    live = coverage.get('live', {}); components = {}
    for target, (title, limit) in COMPONENTS.items():
        matches = [e for e in evidence if e.get('source') == 'live' and (e.get('component') == target or target in e.get('related_components', []))]
        count = live.get('component_failures', {}).get(target, sum(e.get('occurrences', 1) for e in matches))
        observed = live.get('component_activity', {}).get(target, 0)
        status = 'error_observed' if count else ('activity_only' if observed else 'not_verified')
        explanation = 'رُصدت رسائل فشل مرتبطة بهذا المسار، وليست حكمًا بتلفه.' if count else ('رُصد نشاط خدمة/سجل فقط؛ لا يثبت سلامة العتاد.' if observed else 'لم تتوفر أدلة وظيفية كافية. لم يُختبر.')
        if target in ('battery', 'storage') and coverage.get(target, {}).get('status') == 'completed' and not count:
            status = 'telemetry_only'; explanation = 'قُرئت بيانات متاحة فقط؛ لا يوجد اختبار إجهاد أو سلامة شامل.'
        if target == 'usb_charging' and coverage.get('pairing', {}).get('status') == 'completed' and not count:
            status = 'usb_data_connection_only'; explanation = 'نجح اتصال بيانات USB؛ بقية وظائف الشحن لم تُختبر.'
        components[target] = {'title': title, 'status': status, 'evidence_count': count, 'activity_lines': observed,
                              'explanation': explanation, 'functional_test': 'not_run', 'required_test': limit}
    nfc_categories = {e['category'] for e in evidence if e.get('source') == 'live' and e['category'].startswith('nfc')}
    if 'nfc_overcurrent' in nfc_categories: nfc_cause = 'رُصدت رسالة TxLDO OverCurrent: مؤشر خطأ في مسار تغذية إرسال NFC أو حمايته. لا يحدد السجل القطعة المسببة؛ يلزم فحص فني ولا يوجد إصلاح لهذا المسار عبر USB في البرنامج.'
    elif 'nfc_controller' in nfc_categories: nfc_cause = 'مؤشر فشل في مسار المتحكم/اتصاله أو برنامجه؛ لا يكفي لتحديد الهوائي أو الشريحة.'
    elif 'nfc_secure_element' in nfc_categories: nfc_cause = 'خطأ مرتبط بالعنصر الآمن؛ يلزم فحص رسمي، وليس تشخيص هوائي.'
    elif 'nfc_permission' in nfc_categories: nfc_cause = 'قيود وصول تطبيق NFC مرصودة؛ لم يثبت عطل مادي.'
    elif 'nfc_rf_session' in nfc_categories: nfc_cause = 'لم تكتمل جلسة مع وسم/قارئ؛ التوافق والمسافة والتوقيت والعتاد احتمالات.'
    elif nfc_categories: nfc_cause = 'رسائل NFC/دفع موجودة، لكن السبب الجذري غير محسوم.'
    else: nfc_cause = 'لا توجد أدلة كافية لتحديد سبب NFC. عدم ظهور الأخطاء لا يعني أنه يعمل.'
    if findings: conclusion = 'رُصدت مؤشرات فشل؛ راجع كل مكوّن وتغطية فحصه. لا توجد شهادة سلامة لكل العتاد.'
    elif live.get('status') == 'completed': conclusion = 'لم تُرصد رسائل فشل مطابقة؛ هذا لا يثبت سلامة العتاد ولا إصلاحه.'
    else: conclusion = 'البيانات غير كافية؛ رصد السجل لم يكتمل أو لم تتوفر رسائل.'
    return {'conclusion': conclusion, 'findings': findings, 'components': components, 'suspected_cause': nfc_cause,
            'nfc': {'suspected_cause': nfc_cause, 'functional_test': 'not_run', 'antenna_test': 'not_run',
                    'events': live.get('nfc_events', {}), 'note': 'إضافة بطاقة أو نجاح المصادقة ليس اختبارًا للهوائي. لا ينفذ البرنامج معاملة دفع.'},
            'root_cause': 'undetermined', 'apple_functional_tests': 'not_run'}


def compare_reports(before, after):
    if not before.get('device', {}).get('local_id') or before.get('device', {}).get('local_id') != after.get('device', {}).get('local_id'):
        return {'status': 'not_comparable', 'conclusion': 'لا يوجد تطابق مؤكد للجهاز.'}
    if after.get('coverage', {}).get('live', {}).get('status') != 'completed':
        return {'status': 'not_comparable', 'conclusion': 'لم يكتمل الرصد بعد الإجراء؛ لا يمكن تقييم النتيجة.'}
    old = {e['category'] for e in before.get('evidence', []) if e.get('source') == 'live'}
    new = {e['category'] for e in after.get('evidence', []) if e.get('source') == 'live'}
    message = 'رُصدت مؤشرات فشل بعد إعادة التشغيل؛ لم يثبت الإصلاح.' if new else 'لم تتكرر رسائل الفشل خلال الرصد. يلزم اختبار وظيفي؛ لا يُعلن نجاح الإصلاح من غياب الرسائل.'
    return {'status': 'errors_persist' if new else 'no_error_observed_not_verified', 'persistent_categories': sorted(old & new),
            'new_categories': sorted(new-old), 'no_longer_observed': sorted(old-new), 'conclusion': message, 'repair_verified': False}
