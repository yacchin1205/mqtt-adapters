#!/usr/bin/env python
# -*- coding: utf-8 -*-

import os
import time
import sys
import requests
import logging
import logging.config
import json
from argparse import ArgumentParser
from .opeco import Client
from .common import (LOG_FORMAT, add_mqtt_arguments, connect_mqtt,
                     create_mqtt_client, get_log_level)

DEFAULT_TOPIC_BASE = 'nature/'

topic_base = DEFAULT_TOPIC_BASE
logger = logging.getLogger()

NATURE_API_URL = 'https://api.nature.global'


class NatureAppliance:
    def __init__(self, appliance):
        self.appliance = appliance

    def get_light_topic(self):
        if self.appliance['type'] != 'LIGHT':
            return None
        name = self.appliance['nickname']
        return get_topic(name) + '/light'

    def post(self, command):
        id = self.appliance['id']
        logger.info('Post: {} <- {}'.format(id, command))
        assert 'button' in command
        res = requests.post(
            '{}/1/appliances/{}/light?button={}'.format(
                NATURE_API_URL,
                id,
                command['button'],
            ),
            headers=_nature_request_headers(),
            timeout=10,
        )
        res.raise_for_status()

def get_topic(name):
    return topic_base + name

def _nature_request_headers():
    token = os.environ['NATURE_TOKEN']
    return {
        'accept': 'application/json',
        'authorization': 'Bearer {}'.format(token),
    }

def get_nature_appliances():
    res = requests.get(
        '{}/1/appliances'.format(NATURE_API_URL),
        headers=_nature_request_headers(),
        timeout=10,
    )
    res.raise_for_status()
    return [NatureAppliance(a) for a in res.json()]

def get_error_topic():
    return topic_base + 'error'

def nature_on_connect(client, userdata, flags, reason_code, properties):
    logger.info('MQTT connection: %s', reason_code)
    if reason_code.is_failure:
        return
    client.subscribe(topic_base + '+/light')

def nature_on_message(client, userdata, msg, opeco=None):
    try:
        logger.info('Received: %s, %s' % (msg.topic, msg.payload))
        command = json.loads(msg.payload)
        assert(msg.topic.startswith(topic_base))
        topic_sub = msg.topic[len(topic_base):]
        assert(topic_sub.endswith('/light'))
        to = topic_sub[:-len('/light')]
        appliances = get_nature_appliances()
        for host in appliances:
            light_topic = host.get_light_topic()
            if light_topic is not None and (to == 'all' or light_topic == msg.topic):
                host.post(command)
                if opeco is not None:
                    opeco.status(f"Nature Remo {host.appliance['nickname']}: {command['button']}")
    except (ValueError, IOError, AssertionError, KeyError, TypeError):
        logger.error('Unexpected error: %s' % sys.exc_info()[0])
        errorinfo = {'message': 'Error occurred: %s' % sys.exc_info()[0]}
        client.publish(get_error_topic(), payload=json.dumps(errorinfo))
        if opeco is not None:
            opeco.status('Nature Remo 制御エラー')


def main():
    global topic_base, NATURE_API_URL
    desc = '%s [Args] [Options]\nDetailed options -h or --help' % __file__
    parser = ArgumentParser(description=desc)
    add_mqtt_arguments(parser, topic_default=DEFAULT_TOPIC_BASE)
    parser.add_argument('--api-url', default=NATURE_API_URL,
                        help='Nature API base URL')

    args = parser.parse_args()

    topic_base = args.topic
    NATURE_API_URL = args.api_url.rstrip('/')

    logging.basicConfig(level=get_log_level(args), format=LOG_FORMAT)

    assert 'NATURE_TOKEN' in os.environ

    mqtt_client = create_mqtt_client(args)
    mqtt_client.on_connect = nature_on_connect
    opeco = Client()

    def on_message(client, userdata, msg):
        nature_on_message(client, userdata, msg, opeco=opeco)

    mqtt_client.on_message = on_message
    connect_mqtt(args, mqtt_client)
    opeco.status('Nature Remo サービス起動')
    try:
        mqtt_client.loop_forever()
    except KeyboardInterrupt:
        pass

if __name__ == '__main__':
    main()
