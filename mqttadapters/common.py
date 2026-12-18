import logging
import os
import ssl

import paho.mqtt.client as mqtt

LOG_FORMAT = '%(asctime)-15s %(levelname)s %(message)s'


def add_mqtt_arguments(parser, topic_default):
    parser.add_argument('-H', '--host', default=os.getenv('MQTT_HOST', 'localhost'),
                        help='hostname of MQTT broker')
    parser.add_argument('-p', '--port', type=int, default=os.getenv('MQTT_PORT', '1883'),
                        help='port of MQTT broker')
    parser.add_argument('-u', '--username', default=os.getenv('MQTT_USERNAME'),
                        help='username for the broker')
    parser.add_argument('-P', '--password', default=os.getenv('MQTT_PASSWORD'),
                        help='password for the broker (prefer MQTT_PASSWORD)')
    parser.add_argument('--client-id', default=os.getenv('MQTT_CLIENT_ID'),
                        help='unique MQTT client ID')
    parser.add_argument('--cafile', default=os.getenv('MQTT_CA_FILE'),
                        help='path to a file of CA certificates')
    parser.add_argument('--certfile', default=os.getenv('MQTT_CERT_FILE'),
                        help='path to a client certificate (PEM)')
    parser.add_argument('--keyfile', default=os.getenv('MQTT_KEY_FILE'),
                        help='path to a client private key (PEM)')
    parser.add_argument('-t', '--topic', default=topic_default,
                        help='Base topic name (default: {})'.format(topic_default))
    parser.add_argument('-v', dest='log_debug', action='store_true',
                        help='verbose mode (log level=debug)')
    parser.add_argument('-q', dest='log_warn', action='store_true',
                        help='quiet mode (log level=warn)')


def create_mqtt_client(args):
    return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                       client_id=args.client_id or '',
                       protocol=mqtt.MQTTv311)


def connect_mqtt(args, client):
    if bool(args.certfile) != bool(args.keyfile):
        raise ValueError('Both client certificate and private key are required')
    if args.username is not None:
        client.username_pw_set(args.username, args.password)
    if args.cafile or args.certfile:
        context = ssl.create_default_context(cafile=args.cafile)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        if args.certfile:
            context.load_cert_chain(args.certfile, args.keyfile)
        client.tls_set_context(context)
    client.connect(args.host, args.port)


def get_log_level(args):
    if args.log_debug:
        return logging.DEBUG
    elif args.log_warn:
        return logging.WARN
    else:
        return logging.INFO
