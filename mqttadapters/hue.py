#!/usr/bin/env python
# -*- coding: utf-8 -*-

from . import ssdp
from .opeco import Client
from xml.etree import ElementTree as ET
import requests
from urllib.parse import urlparse
from phue import Bridge, PhueRegistrationException
import threading
import time
import sys
import logging
import logging.config
from argparse import ArgumentParser
import json
import queue
from .common import (LOG_FORMAT, add_mqtt_arguments, connect_mqtt,
                     create_mqtt_client, get_log_level)

DEFAULT_TOPIC_BASE = 'hue/'

topic_base = DEFAULT_TOPIC_BASE
namespaces = {'upnp': 'urn:schemas-upnp-org:device-1-0'}
logger = logging.getLogger()


def get_topic(udn):
    assert(udn.startswith('uuid:'))
    return topic_base + udn[5:]


def get_light_topic(udn, light_id):
    return '%s/light/%s' % (get_topic(udn), light_id)


def get_error_topic():
    return topic_base + 'error'


class DeviceInfo(object):

    def __init__(self, xml):
        tree = ET.fromstring(xml)
        self.model_name = tree.find('upnp:device/upnp:modelName',
                                    namespaces)
        self.friendly_name = tree.find('upnp:device/upnp:friendlyName',
                                       namespaces)
        self.udn = tree.find('upnp:device/upnp:UDN', namespaces)
        self.urlbase = tree.find('upnp:URLBase', namespaces)
        if self.model_name is not None:
            self.model_name = self.model_name.text
        if self.friendly_name is not None:
            self.friendly_name = self.friendly_name.text
        if self.urlbase is not None:
            self.urlbase = self.urlbase.text
        if self.udn is not None:
            self.udn = self.udn.text

    def __repr__(self):
        return '<DeviceInfo({model_name}, {friendly_name}, {urlbase})>' \
               .format(**self.__dict__)

    def get_ip(self):
        address = urlparse(self.urlbase)
        if address.port in (None, 80):
            return address.hostname
        return address.netloc


class DeviceBrowser(threading.Thread):

    def __init__(self, mqtt_client, interval=10.0, bridge_url=None, opeco=None):
        self.devices = {}
        super(DeviceBrowser, self).__init__()
        self.mqtt_client = mqtt_client
        self.interval = interval
        self.bridge_url = bridge_url
        self.opeco = opeco or Client()
        self.lock = threading.Lock()
        self.in_service = True
        self.daemon = True

    def on_connect(self, client, userdata, flags, reason_code, properties):
        logger.info('MQTT connection: %s', reason_code)
        if reason_code.is_failure:
            return
        client.subscribe(topic_base + '+/light/+/status')

    def on_message(self, client, userdata, msg):
        logger.info('Received: %s, %s' % (msg.topic, msg.payload))
        try:
            topic = msg.topic[len(topic_base):].split('/')
            status = json.loads(msg.payload)
            light_id = topic[2]
            for dev in list(self.devices.values()):
                if msg.topic.startswith(dev['topic'] + '/light/'):
                    dev['bridge'].change(light_id, status)
        except (ValueError):
            logger.error('Unexpected error: %s' % sys.exc_info()[0])
            errorinfo = {'message': 'Error occurred: %s' % sys.exc_info()[0]}
            client.publish(get_error_topic(), payload=json.dumps(errorinfo))

    def inactivate(self):
        with self.lock:
            self.in_service = False

    def run(self):
        while(self._in_service()):
            devices = self._discover_hue()
            logger.debug('Found: %s' % str(devices))
            added = []
            removed = []
            for dev in devices:
                if dev.udn not in self.devices:
                    added.append(dev)
                else:
                    self.devices[dev.udn]['remove'] = 0
            for dev in self.devices.values():
                found = any(x.udn == dev['device'].udn for x in devices)
                if not found:
                    dev['remove'] += 1
                    logger.debug('Not found: %s (count=%d)'
                                 % (dev['device'].udn, dev['remove']))
                    if dev['remove'] > 5:
                        removed.append(dev['device'])
            for d in added:
                self.on_added(d)
                b = HueBridge(self.mqtt_client, d, opeco=self.opeco)
                self.devices[d.udn] = {'remove': 0, 'device': d, 'bridge': b,
                                       'topic': get_topic(d.udn)}
                b.start()
            for d in removed:
                self.on_removed(d)
                self.devices[d.udn]['bridge'].inactivate()
                del self.devices[d.udn]
            time.sleep(self.interval)

    def on_added(self, device):
        logger.info('Added: %s' % device.urlbase)
        host_info = {'status': 'added', 'urlbase': device.urlbase,
                     'udn': device.udn,
                     'topic': {'light': get_topic(device.udn) + '/light'}}
        self.mqtt_client.publish(get_topic(device.udn),
                                 payload=json.dumps(host_info))

    def on_removed(self, device):
        logger.info('Removed: %s' % device.urlbase)
        host_info = {'status': 'removed', 'urlbase': device.urlbase,
                     'udn': device.udn,
                     'topic': {'light': get_topic(device.udn) + '/light'}}
        self.mqtt_client.publish(get_topic(device.udn),
                                 payload=json.dumps(host_info))

    def _in_service(self):
        with self.lock:
            return self.in_service

    def _discover_hue(self):
        if self.bridge_url:
            locations = [self.bridge_url]
        else:
            responses = ssdp.discover('ssdp:discover')
            urn_device = 'urn:schemas-upnp-org:device:basic:1'
            locations = [response.location for response in responses
                         if response.st == urn_device]
        devices = []
        for location in locations:
            resp = requests.get(location, timeout=5)
            dev = DeviceInfo(resp.content)
            if dev.model_name and dev.model_name.startswith('Philips hue bridge'):
                devices.append(dev)
        return devices


class HueBridge(threading.Thread):

    def __init__(self, mqtt_client, device, interval=1.0, opeco=None):
        super(HueBridge, self).__init__()
        self.mqtt_client = mqtt_client
        self.device = device
        self.opeco = opeco or Client()
        self.interval = interval
        self.actions = queue.Queue()
        self.lock = threading.Lock()
        self.in_service = True

    def inactivate(self):
        with self.lock:
            self.in_service = False

    def change(self, light_id, status):
        logger.info('Reserved: %s, %s' % (self.device.udn, light_id))
        self.actions.put({'id': light_id, 'status': status})

    def run(self):
        while self._in_service():
            try:
                b = Bridge(self.device.get_ip())
                b.connect()
                break
            except PhueRegistrationException:
                logger.warning('Press the Hue Bridge link button and retry')
                self.opeco.status(f'Hue Bridge 操作待ち: {self.device.udn}')
                if not self.opeco.wait_registration(self.device.udn, self._in_service):
                    return
        else:
            return
        self.opeco.clear(self.device.udn)
        self.opeco.status(f'Hue Bridge 接続成功: {self.device.udn}')
        logger.info('Connected to Hue bridge')
        lights = {}
        next_action = None
        while(self._in_service()):
            if next_action:
                logger.info('Changing... %s' % str(next_action))
                light_id = next_action['id']
                next_status = next_action['status']
                if light_id in lights \
                   and lights[light_id]['last_status'] != next_status:
                    logger.info('Change: %s, %s' % (light_id, next_status))
                    if lights[light_id]['last_status'] is None:
                        lights[light_id]['last_status'] = {}
                    last_status = lights[light_id]['last_status']
                    light = lights[light_id]['device']
                    if next_status.get('on'):
                        last_status['on'] = next_status['on']
                        light.on = next_status['on']
                    if 'hue' in next_status:
                        last_status['hue'] = next_status['hue']
                        light.hue = next_status['hue']
                    if 'saturation' in next_status:
                        last_status['saturation'] = next_status['saturation']
                        light.saturation = next_status['saturation']
                    if 'brightness' in next_status:
                        last_status['brightness'] = next_status['brightness']
                        light.brightness = next_status['brightness']
                    if 'on' in next_status and \
                       last_status.get('on') != next_status['on']:
                        last_status['on'] = next_status['on']
                        light.on = next_status['on']
                    self.opeco.status(f'Hue {light.name}: {next_status}')
                else:
                    logger.info('Ignored: %s, %s' % (light_id, next_status))
            logger.debug('Retrieving status of lights...')
            current = {}
            added = []
            removed = []
            try:
                for l in b.lights:
                    current[b.get_light_id_by_name(l.name)] = l
                for lid, light in current.items():
                    if lid not in lights:
                        added.append(lid)
                for lid, light in lights.items():
                    if lid not in current:
                        removed.append(lid)
                for lid in added:
                    lights[lid] = {'device': current[lid], 'last_status': None}
                    msg = {'id': lid, 'action': 'added',
                           'name': current[lid].name,
                           'topic': {'light': get_light_topic(self.device.udn,
                                                              lid)}}
                    self.mqtt_client.publish(get_light_topic(self.device.udn,
                                                             lid),
                                             payload=json.dumps(msg))
                for lid in removed:
                    old = lights[lid]['device']
                    del lights[lid]
                    msg = {'id': lid, 'action': 'removed', 'name': old.name,
                           'topic': {'light': get_light_topic(self.device.udn,
                                                              lid)}}
                    self.mqtt_client.publish(get_light_topic(self.device.udn,
                                                             lid),
                                             payload=json.dumps(msg))
                for lid, light_entry in lights.items():
                    light = light_entry['device']
                    status = {'on': light.on, 'saturation': light.saturation,
                              'hue': light.hue, 'brightness': light.brightness}
                    if status != light_entry['last_status']:
                        logger.debug('%s: status=%s' %
                                     (light.name, str(status)))
                        light_entry['last_status'] = status
                        topic = '%s/status' % get_light_topic(self.device.udn,
                                                              lid)
                        self.mqtt_client.publish(topic,
                                                 payload=json.dumps(status))
            except:
                logger.warning('Unexpected error: %s' % sys.exc_info()[0])

            logger.debug('Retrieving finished')
            try:
                next_action = self.actions.get(True, self.interval)
            except queue.Empty:
                next_action = None

    def _in_service(self):
        with self.lock:
            return self.in_service


def main():
    desc = '%s [Args] [Options]\nDetailed options -h or --help' % __file__
    parser = ArgumentParser(description=desc)
    add_mqtt_arguments(parser, topic_default=DEFAULT_TOPIC_BASE)
    parser.add_argument('--bridge-url', help='Hue bridge description URL; defaults to SSDP discovery')

    args = parser.parse_args()

    global topic_base
    topic_base = args.topic

    logging.basicConfig(level=get_log_level(args), format=LOG_FORMAT)

    mqtt_client = create_mqtt_client(args)
    opeco = Client()
    browser = DeviceBrowser(mqtt_client, bridge_url=args.bridge_url, opeco=opeco)
    mqtt_client.on_connect = browser.on_connect
    mqtt_client.on_message = browser.on_message
    connect_mqtt(args, mqtt_client)

    opeco.status('Hue サービス起動')
    browser.start()

    try:
        mqtt_client.loop_forever()
    except KeyboardInterrupt:
        pass
    finally:
        browser.inactivate()

if __name__ == '__main__':
    main()
