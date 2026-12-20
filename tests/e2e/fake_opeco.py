"""A minimal stdio MCP server for the local integration test."""
import json
import os
import sys
from pathlib import Path


events = Path(os.environ['FAKE_OPECO_EVENTS'])
answer = Path(os.environ['FAKE_OPECO_ANSWER'])

for line in sys.stdin:
    message = json.loads(line)
    if 'id' not in message:
        continue
    if message['method'] == 'initialize':
        result = {'protocolVersion': '2025-03-26', 'capabilities': {'tools': {}},
                  'serverInfo': {'name': 'fake-opeco', 'version': '1'}}
    else:
        name = message['params']['name']
        args = message['params']['arguments']
        with events.open('a') as stream:
            stream.write(json.dumps({'name': name, 'arguments': args}, ensure_ascii=False) + '\n')
        data = {}
        if name == 'session_create':
            data = {'session_id': 'session', 'device_group_count': 1}
        elif name == 'request':
            data = {'request_id': 'registration', 'choices': [
                {'id': 'yes', 'label': '対応した'}, {'id': 'no', 'label': 'キャンセル'}]}
        elif name == 'request_close':
            data = {'closed': True}
        elif name == 'status':
            data = {'delivered': True}
        if name != 'session_create' and answer.exists():
            answer.unlink()
            data['responses'] = [{'type': 'response', 'requestId': 'registration', 'optionId': 'yes'}]
        result = {'structuredContent': data, 'content': []}
    print(json.dumps({'jsonrpc': '2.0', 'id': message['id'], 'result': result}), flush=True)
