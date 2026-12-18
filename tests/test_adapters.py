import argparse
import json
import ssl
import unittest
from unittest import mock

from mqttadapters import common, grove, hue, irkit, nature, ssdp


class MQTTConfigurationTests(unittest.TestCase):
    def parse(self, *args):
        parser = argparse.ArgumentParser()
        common.add_mqtt_arguments(parser, 'test/')
        return parser.parse_args(args)

    def test_default_connection(self):
        with mock.patch.dict('os.environ', {}, clear=True):
            args = self.parse()
        client = mock.Mock()
        common.connect_mqtt(args, client)
        client.connect.assert_called_once_with('localhost', 1883)
        client.tls_set_context.assert_not_called()

    def test_mutual_tls_configuration(self):
        with mock.patch.dict('os.environ', {
            'MQTT_HOST': 'broker.example', 'MQTT_PORT': '8883',
            'MQTT_CA_FILE': 'ca.pem', 'MQTT_CERT_FILE': 'cert.pem',
            'MQTT_KEY_FILE': 'key.pem', 'MQTT_CLIENT_ID': 'example-nature',
        }, clear=True):
            args = self.parse()
        client = mock.Mock()
        with mock.patch('ssl.create_default_context') as create_context:
            common.connect_mqtt(args, client)
        create_context.assert_called_once_with(cafile='ca.pem')
        context = create_context.return_value
        context.load_cert_chain.assert_called_once_with('cert.pem', 'key.pem')
        self.assertEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)
        client.tls_set_context.assert_called_once_with(context)
        client.connect.assert_called_once_with('broker.example', 8883)
        self.assertEqual(common.create_mqtt_client(args)._client_id, b'example-nature')

    def test_incomplete_certificate_is_rejected(self):
        with mock.patch.dict('os.environ', {}, clear=True):
            args = self.parse('--certfile', 'cert.pem')
        with self.assertRaises(ValueError):
            common.connect_mqtt(args, mock.Mock())


class AdapterTests(unittest.TestCase):
    def test_unicode_topic_names(self):
        self.assertEqual(nature.get_topic('照明'), 'nature/照明')
        self.assertEqual(grove.get_topic('device.local'), 'grovepi/device')
        self.assertEqual(irkit.get_messages_topic('device.local'), 'irkit/device/messages')
        self.assertEqual(hue.get_light_topic('uuid:example', 1), 'hue/example/light/1')

    def test_nature_routes_unicode_command(self):
        light = nature.NatureAppliance({'type': 'LIGHT', 'nickname': '照明'})
        other = nature.NatureAppliance({'type': 'LIGHT', 'nickname': '別の照明'})
        client = mock.Mock()
        msg = mock.Mock(topic='nature/照明/light', payload=b'{"button":"on"}')
        with mock.patch.object(nature, 'get_nature_appliances', return_value=[light, other]), \
             mock.patch.object(light, 'post') as target, mock.patch.object(other, 'post') as ignored:
            nature.nature_on_message(client, None, msg)
        target.assert_called_once_with({'button': 'on'})
        ignored.assert_not_called()

    def test_hue_command_preserves_light_id(self):
        browser = hue.DeviceBrowser(mock.Mock())
        bridge = mock.Mock()
        browser.devices['uuid:example'] = {'topic': 'hue/example', 'bridge': bridge}
        msg = mock.Mock(topic='hue/example/light/3/status', payload=json.dumps({'on': False}).encode())
        browser.on_message(mock.Mock(), None, msg)
        bridge.change.assert_called_once_with('3', {'on': False})

    def test_ssdp_parses_udp_bytes(self):
        response = ssdp.SSDPResponse(b'HTTP/1.1 200 OK\r\nLOCATION: http://example.test/\r\nUSN: uuid:example\r\nST: upnp:rootdevice\r\nCACHE-CONTROL: max-age=120\r\n\r\n')
        self.assertEqual(response.location, 'http://example.test/')
        self.assertEqual(response.cache, '120')


if __name__ == '__main__':
    unittest.main()
