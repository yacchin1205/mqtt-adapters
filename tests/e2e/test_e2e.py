"""Exercise real adapter processes, MQTT messages and fake device HTTP APIs."""

import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import paho.mqtt.client as mqtt
import requests

from fake_services import FakeHue, FakeRemo


class AdapterE2ETests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.logs = []
        self.messages = queue.Queue()
        broker_executable = shutil.which('mosquitto') or shutil.which('mosquitto', path='/usr/sbin')
        if not broker_executable:
            self.fail('Install Mosquitto 2 or newer to run the E2E suite')
        help_output = subprocess.run([broker_executable, '-h'], capture_output=True, text=True)
        version = re.search(r'mosquitto version (\d+)', help_output.stdout + help_output.stderr)
        self.assertTrue(version and int(version.group(1)) >= 2, 'Mosquitto 2 or newer is required')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            self.port = sock.getsockname()[1]
        # Mosquitto 2+ command-line listeners use anonymous loopback-only mode.
        self.broker, self.broker_log = self.start_process(
            'broker', [broker_executable, '-p', str(self.port), '-v'])
        self.wait_until(self.broker_ready, 'MQTT broker startup')
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id='e2e-controller')
        ready = threading.Event()
        self.client.on_connect = lambda c, u, f, r, p: c.subscribe('e2e/#', qos=1)
        self.client.on_subscribe = lambda c, u, m, r, p: ready.set()
        self.client.on_message = lambda c, u, m: self.messages.put((m.topic, json.loads(m.payload)))
        self.client.connect('127.0.0.1', self.port)
        self.client.loop_start()
        self.addCleanup(self.close_client)
        self.assertTrue(ready.wait(5), 'Controller subscription timed out')

    def close_client(self):
        self.client.disconnect()
        self.client.loop_stop()

    def start_process(self, name, command, env=None):
        path = self.directory / (name + '.log')
        self.logs.append(path)
        with path.open('w') as log:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, env=env)
        self.addCleanup(self.stop_process, process)
        return process, path

    @staticmethod
    def stop_process(process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

    def diagnostics(self):
        return '\n'.join(f'--- {p.name} ---\n{p.read_text(errors="replace")[-4000:]}' for p in self.logs)

    def broker_ready(self):
        try:
            with socket.create_connection(('127.0.0.1', self.port), timeout=0.1):
                return True
        except OSError:
            return False

    def wait_until(self, predicate, description, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.05)
        self.fail(f'Timed out: {description}\n{self.diagnostics()}')

    def start_adapter(self, name, extra_args, extra_env=None):
        # Isolate the subprocess from any real broker or device credentials.
        env = {key: value for key, value in os.environ.items()
               if not key.startswith('MQTT_') and key != 'NATURE_TOKEN'}
        env.update({'HOME': str(self.directory), 'NO_PROXY': '127.0.0.1,localhost',
                    'PYTHONUNBUFFERED': '1'})
        env.update(extra_env or {})
        client_id = 'e2e-' + name
        process, path = self.start_process(name, [
            sys.executable, '-m', 'mqttadapters.' + name,
            '-H', '127.0.0.1', '-p', str(self.port), '--client-id', client_id,
            '-t', 'e2e/' + name + '/', *extra_args,
        ], env=env)
        self.wait_until(lambda: f'Received SUBSCRIBE from {client_id}' in self.broker_log.read_text(),
                        f'{name} subscription')
        self.assertIsNone(process.poll(), path.read_text())

    def publish(self, topic, payload):
        info = self.client.publish(topic, json.dumps(payload), qos=1)
        info.wait_for_publish(timeout=5)
        self.assertTrue(info.is_published(), 'MQTT command not published')

    def expect_message(self, topic, predicate, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                received_topic, value = self.messages.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty:
                break
            if received_topic == topic and predicate(value):
                return value
        self.fail(f'Expected message on {topic}\n{self.diagnostics()}')

    def test_remo_commands_and_error_reporting(self):
        remo = FakeRemo().start()
        self.addCleanup(remo.close)
        self.start_adapter('nature', ['--api-url', remo.url], {'NATURE_TOKEN': remo.token})

        def powers():
            response = requests.get(remo.url + '/1/appliances',
                                    headers={'Authorization': 'Bearer ' + remo.token}, timeout=2)
            response.raise_for_status()
            return {item['id']: item['light']['state']['power']
                    for item in response.json() if item['type'] == 'LIGHT'}

        self.publish('e2e/nature/照明/light', {'button': 'on'})
        self.wait_until(lambda: powers() == {'light-1': 'on', 'light-2': 'off'}, 'targeted Remo command')
        self.publish('e2e/nature/all/light', {'button': 'on'})
        self.wait_until(lambda: powers() == {'light-1': 'on', 'light-2': 'on'}, 'Remo broadcast command')
        self.publish('e2e/nature/照明/light', {'button': 'off'})
        self.wait_until(lambda: powers() == {'light-1': 'off', 'light-2': 'on'}, 'Remo off command')
        self.publish('e2e/nature/照明/light', {'button': 'invalid'})
        self.expect_message('e2e/nature/error', lambda value: 'message' in value)
        self.assertEqual(powers(), {'light-1': 'off', 'light-2': 'on'})

    def test_hue_registration_recovery_with_opeco(self):
        hue = FakeHue().start()
        self.addCleanup(hue.close)
        remo = FakeRemo().start()
        self.addCleanup(remo.close)
        ipc = self.directory / 'ipc'
        path = ipc / 'opeco.sock'
        events = self.directory / 'opeco-events.jsonl'
        answer = self.directory / 'opeco-answer'
        executable = self.directory / 'fake-opeco'
        executable.write_text('#!' + sys.executable + '\n' +
                              Path(__file__).with_name('fake_opeco.py').read_text())
        executable.chmod(0o700)
        env = dict(os.environ, FAKE_OPECO_EVENTS=str(events), FAKE_OPECO_ANSWER=str(answer))
        self.start_process('opeco', [sys.executable, '-m', 'mqttadapters.opeco',
                                     '--socket', str(path), '--opeco', str(executable)], env=env)
        self.wait_until(path.exists, 'opeco socket')
        self.start_adapter('hue', ['--bridge-url', hue.url + '/description.xml'],
                           {'MQTT_OPECO_SOCKET': str(path)})
        self.start_adapter('nature', ['--api-url', remo.url],
                           {'MQTT_OPECO_SOCKET': str(path), 'NATURE_TOKEN': remo.token})
        self.wait_until(lambda: events.exists() and 'リンクボタン' in events.read_text(),
                        'Hue registration request')
        self.wait_until(lambda: 'Nature Remo サービス起動' in events.read_text(), 'Nature startup status')
        self.assertFalse((self.directory / '.python_hue').exists())
        with hue.lock:
            hue.link_pressed = True
        answer.touch()
        topic = f'e2e/hue/{hue.device_id}/light/1/status'
        self.expect_message(topic, lambda value: value.get('on') is False)
        self.publish(topic, {'on': True})
        self.publish('e2e/nature/照明/light', {'button': 'on'})
        self.wait_until(lambda: 'request_close' in events.read_text() and
                        'Hue Fake light' in events.read_text() and
                        'Nature Remo 照明' in events.read_text(), 'request closed and command statuses')
        requests_sent = [json.loads(line) for line in events.read_text().splitlines()
                         if json.loads(line)['name'] == 'request']
        self.assertEqual(len(requests_sent), 1)

    def test_hue_commands_and_state_reporting(self):
        hue = FakeHue().start()
        self.addCleanup(hue.close)
        (self.directory / '.python_hue').write_text(json.dumps({hue.host: {'username': hue.username}}))
        self.start_adapter('hue', ['--bridge-url', hue.url + '/description.xml'])
        topic = f'e2e/hue/{hue.device_id}/light/1/status'
        state_url = f'{hue.url}/api/{hue.username}/lights/1'
        other_url = f'{hue.url}/api/{hue.username}/lights/2'

        def state(url=state_url):
            response = requests.get(url, timeout=2)
            response.raise_for_status()
            return response.json()['state']

        self.expect_message(topic, lambda value: value.get('on') is False)
        self.publish(topic, {'on': True, 'hue': 3000, 'saturation': 150, 'brightness': 200})
        self.wait_until(lambda: state() == {'on': True, 'hue': 3000, 'sat': 150, 'bri': 200},
                        'Hue power/color/brightness command')
        self.assertFalse(state(other_url)['on'])
        self.publish(topic, {'brightness': 100})
        self.wait_until(lambda: state()['bri'] == 100, 'Hue brightness-only command')
        self.publish(topic, {'on': False})
        self.wait_until(lambda: state()['on'] is False, 'Hue off command')
        # A physical light state change is reported by the real adapter through MQTT.
        response = requests.put(state_url + '/state', json={'on': True, 'bri': 77}, timeout=2)
        response.raise_for_status()
        self.expect_message(topic, lambda value: value.get('on') is True and value.get('brightness') == 77)


if __name__ == '__main__':
    unittest.main()
