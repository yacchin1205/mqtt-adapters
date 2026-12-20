#!/usr/bin/env python

from setuptools import setup

setup(name='MQTTAdapter',
      version='0.3.0',
      description='MQTT Adapters for Smart home devices',
      author='Satoshi Yazawa',
      author_email='yazawa@yzwlab.net',
      url='https://github.com/yacchin1205/mqtt-adapters',
      packages=['mqttadapters'],
      python_requires='>=3.9',
      install_requires=['paho-mqtt>=2.0,<3', 'zeroconf>=0.131', 'requests',
                        'phue', 'py-applescript; sys_platform == "darwin"'],
      entry_points={'console_scripts':
                    ['mqtt-irkit=mqttadapters.irkit:main',
                     'mqtt-hue=mqttadapters.hue:main',
                     'mqtt-itunes=mqttadapters.itunes:main',
                     'mqtt-grovepi=mqttadapters.grove:main',
                     'mqtt-nature=mqttadapters.nature:main',
                     'mqtt-opeco=mqttadapters.opeco:main']},
      )
