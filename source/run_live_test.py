"""Read-only USB validation. Never invokes payments or device restart."""
import asyncio
import json
from pathlib import Path
import threading
import app
from device_backend import PhoneBackend


async def main():
    backend = PhoneBackend(); devices = await backend.devices()
    if len(devices) != 1:
        print(json.dumps({'status': 'not_run', 'usb_devices': len(devices)}), flush=True)
        return
    def emit(kind, value):
        if kind in ('status', 'stage'):
            print(json.dumps({'event': kind, 'value': value}, ensure_ascii=True), flush=True)
    report = await backend.scan(devices[0], emit, threading.Event(), seconds=65)
    app.DATA_DIR = Path(__file__).resolve().parents[2] / 'outputs' / 'Hardware-NFC-live-test'
    app.DATA_DIR.mkdir(exist_ok=True)
    path = app.save_report(report)
    print(json.dumps({'report': str(path), 'coverage': report['coverage'], 'nfc': report['analysis']['nfc'],
                      'nfc_context_lines': len(report.get('nfc_log', [])),
                      'categories': [(f['category'], f['count']) for f in report['analysis']['findings']]}, ensure_ascii=True), flush=True)


if __name__ == '__main__': asyncio.run(main())
