"""Optional local notification service, the sole reader of opeco responses."""
import argparse
import json
import logging
import os
from pathlib import Path
import queue
import select
import socket
import socketserver
import subprocess
import threading
import time
import uuid

logger = logging.getLogger(__name__)


class MCP:
    def __init__(self, executable):
        self.process = subprocess.Popen([executable, '--no-browser', 'mcp'],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        bufsize=0)
        self.buffer = b''
        self.sequence = 0
        try:
            self.rpc('initialize', {'protocolVersion': '2025-03-26',
                                    'capabilities': {},
                                    'clientInfo': {'name': 'mqtt-adapters', 'version': '1'}})
            self.send({'method': 'notifications/initialized'})
        except Exception:
            self.close()
            raise

    def send(self, message):
        self.process.stdin.write(json.dumps({'jsonrpc': '2.0', **message}).encode() + b'\n')

    def rpc(self, method, params):
        self.sequence += 1
        self.send({'id': self.sequence, 'method': method, 'params': params})
        deadline = time.monotonic() + 15
        while True:
            while b'\n' not in self.buffer:
                remaining = max(0, deadline - time.monotonic())
                if not select.select([self.process.stdout], [], [], remaining)[0]:
                    raise TimeoutError('opeco MCP timed out')
                data = os.read(self.process.stdout.fileno(), 65536)
                if not data:
                    raise OSError('opeco MCP exited')
                self.buffer += data
            line, self.buffer = self.buffer.split(b'\n', 1)
            result = json.loads(line)
            if result.get('id') == self.sequence:
                if 'error' in result:
                    raise RuntimeError('opeco RPC failed')
                return result['result']

    def call(self, name, **arguments):
        result = self.rpc('tools/call', {'name': name, 'arguments': arguments})
        if result.get('isError'):
            raise RuntimeError('opeco tool failed: ' + name)
        return result['structuredContent']

    def close(self):
        self.process.terminate()
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.process.stdin.close()
        self.process.stdout.close()


class Session:
    def __init__(self, mcp, title, state_path=None):
        self.mcp = mcp
        self.title = title
        self.session_id = None
        self.paired = False
        self.pending = {}
        self.state_path = state_path
        if state_path and state_path.exists():
            state = json.loads(state_path.read_text())
            self.session_id = state['session_id']
            self.pending = state['pending']

    def save(self):
        if self.state_path:
            temporary = self.state_path.with_suffix('.tmp')
            temporary.write_text(json.dumps({'session_id': self.session_id,
                                             'pending': self.pending}))
            temporary.replace(self.state_path)

    def connect(self):
        result = self.mcp.call('session_create', title=self.title)
        if self.session_id != result['session_id']:
            self.pending.clear()
        self.session_id = result['session_id']
        self.paired = result['device_group_count'] > 0
        self.save()
        return result

    def call(self, name, **kwargs):
        result = self.mcp.call(name, session_id=self.session_id, **kwargs)
        return result

    def responses(self, result):
        for response in result.get('responses') or []:
            for pending in self.pending.values():
                if (response.get('type') == 'response' and
                        response.get('requestId') == pending['id'] and
                        pending['choice'] is None):
                    pending['choice'] = pending['options'].get(response.get('optionId'))
                    self.save()

    def handle(self, event):
        if not self.paired:
            return {'ready': False}
        kind = event['kind']
        if kind == 'status':
            self.responses(self.call('status', status=event['message']))
        elif kind == 'registration':
            key = event['bridge']
            pending = self.pending.get(key)
            if pending and pending['choice'] is not None and pending['attempt'] != event['attempt']:
                self.close_request(key)
            if key not in self.pending:
                result = self.call('request', prompt=event['message'],
                                   options=['対応した', 'キャンセル'])
                self.pending[key] = {'id': result['request_id'], 'choice': None,
                                     'attempt': event['attempt'],
                                     'options': {c['id']: c['label'] for c in result['choices']}}
                self.save()
                self.responses(result)
            pending = self.pending[key]
            choice = pending['choice']
            if pending['attempt'] != event['attempt']:
                pending['attempt'] = event['attempt']
                self.save()
            return {'ready': True, 'choice': choice}
        elif kind == 'clear':
            self.close_request(event['bridge'])
        return {'ready': True}

    def close_request(self, key):
        pending = self.pending.get(key)
        if pending:
            self.responses(self.call('request_close', request_id=pending['id']))
            del self.pending[key]
            self.save()

    def poll(self):
        if self.paired and self.pending:
            self.responses(self.call('responses_wait', timeout_seconds=1))


class Client:
    def __init__(self, path=None):
        self.path = path or os.environ.get('MQTT_OPECO_SOCKET')
        self.events = queue.Queue(maxsize=100)
        if self.path:
            threading.Thread(target=self.run, daemon=True).start()

    def send(self, event):
        if not self.path:
            return {}
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(20)
                connection.connect(self.path)
                connection.sendall(json.dumps(event).encode() + b'\n')
                with connection.makefile('rb') as stream:
                    return json.loads(stream.readline())
        except (OSError, ValueError):
            logger.debug('opeco service unavailable')
            return {}

    def enqueue(self, event):
        if self.path:
            try:
                self.events.put_nowait(event)
            except queue.Full:
                logger.warning('opeco event queue full')

    def status(self, message):
        self.enqueue({'kind': 'status', 'message': message})

    def clear(self, bridge):
        self.enqueue({'kind': 'clear', 'bridge': bridge})

    def run(self):
        while True:
            self.send(self.events.get())

    def wait_registration(self, bridge, active):
        if not self.path:
            return False
        event = {'kind': 'registration', 'bridge': bridge,
                 'attempt': uuid.uuid4().hex,
                 'message': f'Hue Bridge ({bridge}) のリンクボタンを押してください。'}
        while active():
            result = self.send(event)
            if result.get('choice') == '対応した':
                return True
            if result.get('choice') == 'キャンセル':
                self.clear(bridge)
                return False
            time.sleep(2)
        return False


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(3)
        try:
            event = json.loads(self.rfile.readline(16384))
            result = self.server.session.handle(event)
            self.wfile.write(json.dumps(result).encode() + b'\n')
        except (OSError, ValueError, KeyError, RuntimeError):
            logger.warning('Could not process opeco event')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--socket', required=True, type=Path)
    parser.add_argument('--opeco', default='opeco')
    parser.add_argument('--title', default='mqtt-adapters')
    parser.add_argument('--pair', action='store_true', help='Display the one-time pairing link in a private terminal')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    # Keep the socket private; it allows local callers to send notifications.
    os.umask(0o077)
    args.socket.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if args.socket.parent.stat().st_mode & 0o077:
        parser.error('socket directory must be private (0700)')
    if args.socket.exists():
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            try:
                probe.connect(str(args.socket))
            except ConnectionRefusedError:
                args.socket.unlink()
            else:
                parser.error('opeco service is already running')
    if args.pair and not os.isatty(1):
        parser.error('--pair requires a private interactive terminal')
    mcp = MCP(args.opeco)
    try:
        session = Session(mcp, args.title, args.socket.parent / 'requests.json')
        result = session.connect()
        if not session.paired:
            if not args.pair:
                logger.error('No paired opeco session. Run mqtt-opeco --pair interactively.')
                return
            # A one-shot pairing link is a secret; display only in the private terminal.
            print('Pair opeco in your browser:', result['pairing_url'], flush=True)
            while not session.paired:
                try:
                    result = session.call('session_wait_for_device', timeout_seconds=5)
                    session.paired = result['device_group_count'] > 0
                except RuntimeError:
                    continue
        with socketserver.UnixStreamServer(str(args.socket), Handler) as server:
            server.session = session
            server.timeout = 0.5
            try:
                while True:
                    server.handle_request()
                    try:
                        session.poll()
                    except RuntimeError:
                        logger.warning('Could not receive opeco responses')
            finally:
                args.socket.unlink(missing_ok=True)
    except KeyboardInterrupt:
        pass
    finally:
        mcp.close()


if __name__ == '__main__':
    main()
