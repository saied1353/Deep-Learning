"""Local pilot server; Python 3.10+. Run: python app.py (hardware-free demo)."""
import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from pathlib import Path
import secrets
import socket
import threading
import time
from urllib.parse import urlparse, parse_qs

from queue_core import Queue, QueueError

ROOT = Path(__file__).resolve().parent


class Application:
    def __init__(self, data, demo=True, config=None):
        self.demo = demo
        self.data = Path(data)
        self.data.mkdir(parents=True, exist_ok=True)
        self.config = config or {}
        self.queue = Queue(self.data/'queue.sqlite3', demo=demo)
        self.queue.recover()
        self.issue_lock = threading.Lock()

    def issue(self, request_id):
        # Keep physical printing in issuance order; DB transaction reserves the ID first.
        with self.issue_lock:
            ticket, created = self.queue.reserve_ticket(request_id)
            if not created:
                return {'ticket': ticket, 'duplicate_request': True, 'paper_printed': False}
            try:
                if self.demo:
                    receipt = f"ACCOUNTS OFFICE\nTOKEN {ticket['number']}\nBatch {ticket['batch']}\nTicket ID {ticket['id']}\n"
                    spool = self.data/'receipts'
                    spool.mkdir(exist_ok=True)
                    (spool/f"ticket-{ticket['id']}.txt").write_text(receipt, encoding='utf-8')
                    detail = 'Demo receipt saved; no physical printing'
                else:
                    printer = self.config.get('printer', {})
                    if not printer.get('host'):
                        raise QueueError('Configure a compatible network ESC/POS printer first')
                    # ASCII avoids unsupported Bengali fonts in thermal printer firmware.
                    receipt = (b'\x1b@\x1ba\x01' + b'ACCOUNTS OFFICE\n\n' + b'\x1d!\x11'
                               + f"{ticket['number']}\n".encode('ascii') + b'\x1d!\x00'
                               + f"Batch {ticket['batch']}\nTicket {ticket['id']}\nWatch the desk display\n\n\n".encode('ascii'))
                    if printer.get('cut', False):
                        receipt += b'\x1dV\x00'
                    with socket.create_connection((printer['host'], int(printer.get('port', 9100))), timeout=5) as conn:
                        conn.sendall(receipt)
                    detail = 'ESC/POS bytes sent; paper delivery is not confirmed by this adapter'
                self.queue.finish_print(ticket['id'], True, detail)
                ticket['status'] = 'issued'
                return {'ticket': ticket, 'duplicate_request': False, 'paper_printed': False,
                        'print_mode': 'demo' if self.demo else 'sent_unconfirmed'}
            except (OSError, QueueError) as exc:
                self.queue.finish_print(ticket['id'], False, type(exc).__name__)
                ticket['status'] = 'print_error'
                return {'ticket': ticket, 'error': 'Print failed or uncertain. Ask support before taking another slip.'}


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass  # Do not log tokens or camera credentials.

        def output(self, code, body, mime='application/json; charset=utf-8'):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            self.end_headers()
            self.wfile.write(body)

        def authorized(self, role):
            if app.demo:
                return self.client_address[0] in ('127.0.0.1', '::1')
            offered = self.headers.get('Authorization', '').removeprefix('Bearer ')
            expected = app.config.get('keys', {}).get(role, '')
            return bool(expected and offered and hmac.compare_digest(offered, expected))

        def do_GET(self):
            route = urlparse(self.path).path
            if route in ('/api/state', '/api/admin/state'):
                private = route == '/api/admin/state'
                if private and not self.authorized('admin'):
                    return self.output(401, {'error': 'Enter the admin pairing key'})
                state = app.queue.snapshot(private=private)
                state['print_mode'] = 'demo' if app.demo else 'network_escpos'
                return self.output(200, state)
            files = {'/': 'index.html', '/kiosk': 'index.html', '/board': 'index.html',
                     '/desk': 'index.html', '/admin': 'index.html', '/app.js': 'app.js', '/style.css': 'style.css'}
            if route not in files:
                return self.output(404, {'error': 'Not found'})
            path = ROOT/'web'/files[route]
            mime = {'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css'}[path.suffix]
            self.output(200, path.read_bytes(), mime+'; charset=utf-8')

        def do_POST(self):
            route = urlparse(self.path).path
            roles = {'/api/issue': 'kiosk', '/api/display': 'display', '/api/heartbeat': 'camera',
                     '/api/camera': 'camera', '/api/camera/fault': 'camera',
                     '/api/admin/action': 'admin', '/api/demo/events': 'admin'}
            if route not in roles:
                return self.output(404, {'error': 'Not found'})
            origin = self.headers.get('Origin')
            if origin and urlparse(origin).netloc != self.headers.get('Host'):
                return self.output(403, {'error': 'Cross-origin request rejected'})
            if not self.authorized(roles[route]):
                return self.output(401, {'error': f"Enter the {roles[route]} pairing key"})
            if self.headers.get_content_type() != 'application/json':
                return self.output(415, {'error': 'Use application/json'})
            try:
                length = int(self.headers.get('Content-Length', 0))
                if not 0 < length <= 16384:
                    return self.output(413, {'error': 'Invalid request size'})
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise QueueError('Expected a JSON object')
                q = app.queue
                if route == '/api/issue':
                    return self.output(200, app.issue(data.get('request_id')))
                if route == '/api/display':
                    q.display_ack(int(data['desk_id']), data.get('call_id'))
                elif route == '/api/heartbeat':
                    q.heartbeat(int(data['desk_id']))
                elif route == '/api/camera/fault':
                    q.camera_fault(int(data['desk_id']))
                elif route in ('/api/camera', '/api/demo/events'):
                    if route == '/api/demo/events' and not app.demo:
                        return self.output(403, {'error': 'Simulation is disabled in pilot mode'})
                    q.sensor(data['events'])
                elif route == '/api/admin/action':
                    q.admin(data['action'], data.get('desk_id'), data.get('ticket_id'), data.get('call_id'))
                return self.output(200, {'ok': True})
            except (QueueError, ValueError, KeyError, TypeError) as exc:
                return self.output(400, {'error': str(exc)})
            except Exception:
                logging.exception('Request failed')
                return self.output(500, {'error': 'Server error; retry the same request, or contact support'})

    return Handler


def main():
    parser = argparse.ArgumentParser(description='Five-desk accounts queue: local demo or hardware pilot')
    parser.add_argument('--pilot', action='store_true')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8080)
    parser.add_argument('--data', type=Path, default=ROOT/'data')
    parser.add_argument('--config', type=Path, default=ROOT/'local-config.json')
    parser.add_argument('--init-config', action='store_true')
    args = parser.parse_args()
    if args.init_config:
        config = {'keys': {role: secrets.token_urlsafe(32) for role in ('admin', 'kiosk', 'display', 'camera')},
                  'printer': {'host': '', 'port': 9100, 'cut': False}}
        with args.config.open('x', encoding='utf-8') as handle:
            json.dump(config, handle, indent=2)
        args.config.chmod(0o600)
        print('Created local-config.json. Keep its pairing keys private; configure the printer host.')
        return
    if not args.pilot and args.host not in ('127.0.0.1', 'localhost'):
        parser.error('Demo is loopback-only. Use --pilot with pairing keys for an isolated LAN pilot.')
    if args.pilot and not args.config.exists():
        parser.error('Run python app.py --init-config first, then configure local-config.json')
    config = json.loads(args.config.read_text()) if args.pilot else {}
    if args.pilot and any(not config.get('keys', {}).get(r) for r in ('admin','kiosk','display','camera')):
        parser.error('All four pairing keys are required')
    app = Application(args.data, demo=not args.pilot, config=config)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(app))
    stop = threading.Event()
    def scheduler():
        while not stop.wait(0.25):
            try:
                app.queue.tick()
            except Exception:
                logging.exception('Scheduler failed; it will retry')
    worker = threading.Thread(target=scheduler, daemon=True)
    worker.start()
    print(f"Open http://{args.host}:{args.port} — {'HARDWARE PILOT' if args.pilot else 'DEMO (no camera or printer required)'}")
    print('Press Ctrl+C to stop. The queue is saved automatically.')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
        worker.join(timeout=3)


if __name__ == '__main__':
    main()
