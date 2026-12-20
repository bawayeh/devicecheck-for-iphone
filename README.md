# DeviceCheck for iPhone

**أداة فحص العتاد و NFC، تعمل مع iPhone**

أداة مجانية ومفتوحة المصدر لنظام **Windows 10/11 x64**. توصّل الآيفون بكابل USB، فتجمع الأداة تلقائيًا بيانات الجهاز وسجلاته وتعرض جدولًا واضحًا لحالة العتاد: NFC، والكاميرا الأمامية والخلفية، وFace ID/TrueDepth، وWi-Fi، وBluetooth، والمودم، وGPS، والصوت، والشاشة، والحساسات، والبطارية، والتخزين، والشحن. لا تحتاج إدخال أي نتيجة يدويًا.

A free, open-source Windows tool that reads an iPhone over USB and builds an evidence-based hardware report (NFC, cameras, Face ID/TrueDepth, radios, battery, storage…) from the phone's own diagnostics and system logs. No jailbreak, no data wipe.

> الاسم السابق: iPhone Hardware & NFC Check · الإصدار الحالي: **4** · مبني على مكتبة [pymobiledevice3](https://github.com/doronz88/pymobiledevice3) · الترخيص: **GPL-3.0**

---

## لقطات الشاشة · Screenshots

> اللقطات من **الإصدار 8** (قيد التطوير)، وفيه المعالج الذكي وسجل الفحوصات وواجهة ثنائية اللغة. الشيفرة المنشورة حاليًا في هذا المستودع هي **الإصدار 4**.
>
> Screenshots are from **version 8** (in development). The source currently published here is **version 4**.

| لوحة التحكم (عربي) | أثناء الفحص |
|---|---|
| ![Dashboard - Arabic](screenshots/dashboard-ar.png) | ![Scanning](screenshots/scanning-en.png) |
| **المعالج الذكي: الحكم وخطوة الإصلاح التالية** | **سجل الفحوصات ومؤشر الصحة** |
| ![Smart Wizard](screenshots/wizard-en.png) | ![Scan history](screenshots/history-en.png) |

## المميزات

- **رصد تلقائي**: يبدأ الفحص عند توصيل الآيفون وفتح قفله، ويجمع الأدلة لمدة 180 ثانية.
- **جدول عتاد صادق**: يوضح كل صف ما تحقق فعلًا (بيانات فقط، نشاط خدمة، مؤشر فشل، اتصال USB فقط، لم يُختبر). لا يعرض «سليم» لمجرد عدم ظهور أخطاء.
- **تحليل NFC مفصّل**: يفصل بين أخطاء متحكم NFC، ورسالة `TxLDO OverCurrent`، والعنصر الآمن، وعدم استجابة الوسم، والصلاحيات، ورسائل الدفع. لا يعدّ رفض البطاقة عطلًا في الهوائي.
- **البطارية والتخزين**: نسبة الشحن، والحالة، وعدد الدورات، والمساحة المتاحة (إذا أتاحها iOS).
- **إعادة تشغيل اختيارية ثم مقارنة**: يرسل أمر إعادة تشغيل عاديًا، ثم يعيد الفحص ويقارن النتيجتين. لا يمسح بيانات ولا يغيّر أي إعدادات.
- **خصوصية**: التحليل محلي بالكامل ولا يُرفع شيء. تُحجب معرّفات NFC وأرقام البطاقات (PAN) وAPDU وUID قبل الحفظ.

## ما لا تفعله الأداة (حدود مهمة)

- لا تقيس التيار أو الهوائي (RF) كهربائيًا، ولا تُجري اختبار Face ID المعتمد من Apple.
- لا تُصلح قطعة تالفة عبر USB، ولا تُجري تفليشًا أو Restore أو معايرة، ولا تعدّل العنصر الآمن أو إعدادات NFC.
- التصنيف قواعد استدلالية على سجلات النظام، وليس تشخيصًا معتمدًا. راجع [docs/VALIDATION.txt](docs/VALIDATION.txt).

## التشغيل (للمستخدم)

1. ثبّت **Apple Devices** من متجر مايكروسوفت: https://apps.microsoft.com/detail/9np83lwlpz9k
2. حمّل النسخة الجاهزة من صفحة **Releases**، وفك الضغط كاملًا.
3. شغّل `iPhone-Hardware-NFC-4.exe` مع إبقاء مجلد `_internal` بجواره.
4. وصّل الآيفون بكابل بيانات، وافتح القفل، ووافق على «الوثوق بهذا الكمبيوتر».
5. اتبع المراحل على الشاشة. لمرحلة NFC، قرّب أعلى الهاتف من ملصق NFC يعمل.

إذا ظهر خطأ `usbmuxd`، افتح Apple Devices وانتظر قليلًا ثم أعد توصيل الهاتف.

التقارير تُحفظ في مجلد `Reports` بجوار البرنامج، أو في `%LOCALAPPDATA%\iPhone-AutoCheck\Reports`. **راجع التقرير قبل مشاركته**، لأن السجلات قد تحتوي بيانات خاصة.

## البناء من المصدر (للمطورين)

المتطلبات: Windows x64، و[uv](https://docs.astral.sh/uv/)، وPython 3.12.

```bat
cd source
build.cmd
```

يُنشئ السكربت بيئة افتراضية، ويثبّت الإصدارات المقفلة من `requirements-lock.txt`، ويشغّل الاختبارات (36 اختبارًا)، ثم يبني الملف التنفيذي بـ PyInstaller في `dist\`.

تشغيل الاختبارات فقط:

```bash
cd source
pip install -r requirements-lock.txt
python -m unittest discover -s . -p "test_*.py" -v
```

## هيكل المشروع

| الملف | الوظيفة |
|---|---|
| `source/app.py` | واجهة Tkinter، ومراقبة توصيل الأجهزة، وعرض التقرير |
| `source/device_backend.py` | الاتصال بالآيفون عبر usbmux/lockdown، وقراءة diagnostics وos_trace، وإعادة التشغيل |
| `source/analysis_engine.py` | تصنيف رسائل السجل، وحجب البيانات الحساسة، ومقارنة التقارير |
| `source/phases.py` | مراحل الفحص التي يجريها المستخدم على الهاتف |
| `source/test_*.py` | اختبارات المنطق والمحاكاة |
| `source/run_live_test.py` | فحص سريع على جهاز حقيقي متصل |
| `docs/SOURCES.txt` | المراجع: pymobiledevice3، وصفحات دعم Apple، ووثائق NXP |
| `docs/VALIDATION.txt` | ما تم التحقق منه وحدود التحقق |

## المساهمة

نرحّب بالمشاكل (Issues) وطلبات الدمج. إذا أرسلت سجلًا أو تقريرًا، **احذف منه المعرّفات الشخصية** أولًا (الرقم التسلسلي، وUDID، وIMEI).

## الترخيص

[GPL-3.0](LICENSE.txt).

الأداة مستقلة، وغير تابعة لشركة Apple ولا معتمدة أو مدعومة منها. iPhone وiOS وFace ID علامات تجارية لشركة Apple Inc. مسجلة في الولايات المتحدة ودول أخرى، وتُذكر هنا فقط لبيان التوافق.

This project is not affiliated with, endorsed or sponsored by Apple Inc. iPhone, iOS and Face ID are trademarks of Apple Inc., registered in the U.S. and other countries, used here only to describe compatibility.

---

تطوير: **Mohammad Albawayeh**
