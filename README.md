# MQTT Adapters for Smart home devices

Adapters for Philips Hue, IRKit, Nature Remo, GrovePi sensors and iTunes. The adapters use Python 3 and MQTT 3.1.1, including mutual TLS connections to AWS IoT Core.

# How to install

```
python3 -m venv .venv
. .venv/bin/activate
python -m pip install git+https://github.com/yacchin1205/mqtt-adapters.git
```

# How to use with...

## Philips Hue

Use `mqtt-hue` command with parameters about the MQTT broker which you can use, like below

```
mqtt-hue -H lite.mqtt.shiguredo.jp -p 1883 -u username -P password -t username/hue/
```

At first, it will say the error message *The link button has not been pressed in the last 30 seconds*.
If you get the error, press the link button of your Hue, and restart the process.

`mqtt-hue` discovers your Hues on the network automatically, you can monitor and change lights via topics (ex. `username/hue/#`).

## IRKit

Use `mqtt-irkit` command the same as Hue...

```
mqtt-irkit -H lite.mqtt.shiguredo.jp -p 1883 -u username -P password -t username/irkit/
```

`mqtt-irkit` discovers your IRKits on the network automatically, you can monitor and send IR commands via topics.


## MQTT authentication and AWS IoT Core

All adapters accept the same broker options. Create an active AWS IoT client
certificate and attach an IoT policy that permits the required client ID and
MQTT topics. Keep the certificate, private key and CA certificate in local files.
Use a unique MQTT client ID for each adapter, even when they run on one device.

```sh
export MQTT_HOST='<account-specific-iot-endpoint>'
export MQTT_PORT=8883
export MQTT_CA_FILE='/path/to/AmazonRootCA1.pem'
export MQTT_CERT_FILE='/path/to/device-certificate.pem'
export MQTT_KEY_FILE='/path/to/device-private-key.pem'

mqtt-hue --client-id example-hue -t home/hue/
mqtt-nature --client-id example-nature -t home/nature/
```

Each command is a long-running process. Run them in separate terminals or under
an appropriate service manager. The corresponding CLI arguments are `--host`,
`--port`, `--cafile`, `--certfile`, `--keyfile`, and `--client-id`.
`MQTT_USERNAME` and `MQTT_PASSWORD` are also supported for brokers using
username/password authentication. TLS connections verify the server certificate
and require TLS 1.2 or newer.

## Nature Remo

Set `NATURE_TOKEN` in the process environment to your Nature API access token.
The adapter subscribes to `<topic-prefix><appliance-nickname>/light` and accepts
JSON commands such as `{"button": "on"}`. The appliance nickname may contain
Unicode characters.

## GrovePi and iTunes

The GrovePi adapter requires a Python 3 compatible `grovepi` module and a
connected GrovePi board. Use `--device-name` to retain a stable MQTT topic name
when moving to a different host. The iTunes adapter requires macOS with iTunes
and the AppleScript dependency.

## Development

Run the unit tests with `python -m unittest discover -s tests`.
