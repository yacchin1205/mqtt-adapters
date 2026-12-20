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


### End-to-end tests

The E2E suite starts a dedicated Mosquitto broker on loopback, real adapter
processes and two HTTP services (`FakeRemo` and `FakeHue`). It exercises MQTT
commands, device state changes, Unicode appliance names and API error reporting
without real devices, cloud credentials or an AWS account.

Install Mosquitto 2 or newer (for example, `sudo apt install mosquitto` on Debian), then run:

```sh
python -m pip install .
python -m unittest discover -s tests/e2e -v
```

The adapters support `mqtt-nature --api-url http://127.0.0.1:PORT` and
`mqtt-hue --bridge-url http://127.0.0.1:PORT/description.xml` for explicit device
API endpoints. The default Nature API URL and Hue SSDP discovery are retained.
The E2E suite uses the explicit Hue description URL to avoid depending on
multicast availability; SSDP response parsing is covered by the unit suite.

## Optional opeco.link integration

Hue and Nature Remo can share one [opeco-link](https://github.com/yacchin1205/opeco-link)
session. `mqtt-opeco` owns the session and receives all responses, while the
adapters send device events over a private Unix socket. The adapters continue
to control devices when the local notification service is unavailable.

Install an `opeco` binary with MCP and shared-session support (ARM64 on a
64-bit Raspberry Pi), and run the following as the same Unix user as the
adapters. Create a private directory for persistent opeco session state:

```sh
install -d -m 700 "$HOME/.local/state/mqtt-adapters/opeco" "$HOME/.local/state/mqtt-adapters/ipc"
install -d -m 700 "$HOME/.opeco"
```

Set `session_dir` in `~/.opeco/config.json` to the absolute path of the `opeco`
directory created above, preserving other existing settings. Use a dedicated
service user if other applications already use a shared opeco session.
Session state contains private credentials and should stay on that device.

Start `mqtt-opeco` interactively to pair with a device. Open the one-time link
shown in the private terminal, finish pairing, then stop it with Ctrl-C.

```sh
mqtt-opeco --socket "$HOME/.local/state/mqtt-adapters/ipc/opeco.sock" --pair
```

For normal operation, run `mqtt-opeco` with the same socket path and without
`--pair` (for example under Supervisor). Set this environment variable for both
`mqtt-hue` and `mqtt-nature` before starting them:

```sh
export MQTT_OPECO_SOCKET="$HOME/.local/state/mqtt-adapters/ipc/opeco.sock"
```

Startup and successful light commands update the session status. If Hue requires
registration, an actionable request prompts the user to press the bridge's link
button. Selecting `対応した` retries the failed bridge connection, and
`キャンセル` stops that attempt until the Hue adapter is restarted. A successful
connection closes the outstanding request. Without `MQTT_OPECO_SOCKET`, the
usual manual restart workflow remains available. Session expiration and relay
limits still apply; pair again when the session expires.
