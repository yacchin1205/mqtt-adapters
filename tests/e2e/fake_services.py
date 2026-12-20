"""HTTP test doubles for the device APIs used by the MQTT adapters."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit


class FakeHTTPService:
    def __init__(self, handler):
        self.lock = threading.Lock()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        self.server.service = self
        self.host = f'127.0.0.1:{self.server.server_port}'
        self.url = f'http://{self.host}'
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


class APIHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    @property
    def service(self):
        return self.server.service

    def send_body(self, data, content_type, status=200):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, value, status=200):
        self.send_body(json.dumps(value).encode(), 'application/json', status)

    def read_json(self):
        return json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))))


class RemoHandler(APIHandler):
    def authorized(self):
        if self.headers.get('Authorization') == 'Bearer ' + self.service.token:
            return True
        self.send_json({'error': 'unauthorized'}, 401)
        return False

    def do_GET(self):
        if not self.authorized():
            return
        if self.path == '/1/appliances':
            with self.service.lock:
                self.send_json(list(self.service.appliances.values()))
        else:
            self.send_json({'error': 'not found'}, 404)

    def do_POST(self):
        if not self.authorized():
            return
        path = urlsplit(self.path)
        parts = path.path.strip('/').split('/')
        button = parse_qs(path.query).get('button', [None])[0]
        if len(parts) != 4 or parts[:2] != ['1', 'appliances'] or parts[3] != 'light':
            self.send_json({'error': 'not found'}, 404)
            return
        with self.service.lock:
            appliance = self.service.appliances.get(parts[2])
            if appliance is None or appliance['type'] != 'LIGHT' or button not in ('on', 'off'):
                self.send_json({'error': 'invalid command'}, 400)
                return
            appliance['light']['state']['power'] = button
            self.send_json(appliance['light']['state'])


class FakeRemo(FakeHTTPService):
    token = 'fake-remo-token'

    def __init__(self):
        self.appliances = {
            'light-1': {'id': 'light-1', 'type': 'LIGHT', 'nickname': '照明',
                        'light': {'state': {'power': 'off'}}},
            'light-2': {'id': 'light-2', 'type': 'LIGHT', 'nickname': '別の照明',
                        'light': {'state': {'power': 'off'}}},
            'ac-1': {'id': 'ac-1', 'type': 'AC', 'nickname': 'エアコン'},
        }
        super().__init__(RemoHandler)


class HueHandler(APIHandler):
    def do_POST(self):
        if self.path != '/api':
            self.send_json({'error': 'not found'}, 404)
            return
        self.read_json()
        with self.service.lock:
            if self.service.link_pressed:
                self.send_json([{'success': {'username': self.service.username}}])
            else:
                self.send_json([{'error': {'type': 101, 'description': 'link button not pressed'}}])

    def do_GET(self):
        if self.path == '/description.xml':
            xml = f'''<?xml version="1.0"?>
<root xmlns="urn:schemas-upnp-org:device-1-0">
  <URLBase>{self.service.url}/</URLBase>
  <device>
    <modelName>Philips hue bridge 2015</modelName>
    <friendlyName>FakeHue</friendlyName>
    <UDN>uuid:{self.service.device_id}</UDN>
  </device>
</root>'''
            self.send_body(xml.encode(), 'application/xml')
            return
        parts = self.path.strip('/').split('/')
        if parts[:2] != ['api', self.service.username]:
            self.send_json([{'error': {'description': 'unauthorized user'}}], 403)
            return
        with self.service.lock:
            if len(parts) == 3 and parts[2] == 'lights':
                self.send_json(self.service.lights)
            elif len(parts) == 4 and parts[2] == 'lights' and parts[3] in self.service.lights:
                self.send_json(self.service.lights[parts[3]])
            else:
                self.send_json({'error': 'not found'}, 404)

    def do_PUT(self):
        parts = self.path.strip('/').split('/')
        if len(parts) != 5 or parts[:3] != ['api', self.service.username, 'lights'] or parts[4] != 'state':
            self.send_json({'error': 'not found'}, 404)
            return
        data = self.read_json()
        with self.service.lock:
            light = self.service.lights.get(parts[3])
            if light is None or not set(data) <= set(light['state']):
                self.send_json([{'error': {'description': 'invalid command'}}], 400)
                return
            light['state'].update(data)
            self.send_json([{'success': {f'/lights/{parts[3]}/state/{key}': value}}
                            for key, value in data.items()])


class FakeHue(FakeHTTPService):
    username = 'fake-hue-user'
    device_id = 'fake-hue-bridge'

    def __init__(self):
        self.link_pressed = False
        self.lights = {
            '1': {'name': 'Fake light', 'state': {'on': False, 'hue': 1000, 'sat': 100, 'bri': 120}},
            '2': {'name': 'Other light', 'state': {'on': False, 'hue': 2000, 'sat': 100, 'bri': 120}},
        }
        super().__init__(HueHandler)
