"""Offline function tests; real Slack SDK transport, loopback HTTP only."""
import importlib.util
import json
import os
from pathlib import Path
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError


def load_function():
    spec = importlib.util.spec_from_file_location(
        "slack_function", Path(__file__).parents[1] / "functions" / "slack.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FunctionTests(unittest.TestCase):
    def test_import_with_only_declared_sdk_dependency(self):
        self.assertTrue(callable(load_function().slack_message))

    def setUp(self):
        self.requests = []
        self.reply = {"ok": True, "ts": "1.0"}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                outer.requests.append((self.path, self.headers,
                    json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
                data = json.dumps(outer.reply).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, format, *args):
                pass

        self.server = HTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.module = load_function()
        self.env = patch.dict(os.environ, {'SLACK_TOKEN': 'offline-fixture',
                                          'SLACK_CHANNEL': 'test-channel'}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.client = WebClient(token='offline-fixture',
            base_url=f'http://127.0.0.1:{self.server.server_port}/',
            timeout=2, retry_handlers=[])
        self.factory = patch.object(self.module, 'WebClient', return_value=self.client)
        self.factory.start()
        self.addCleanup(self.factory.stop)

    def stop_server(self):
        self.server.shutdown()
        self.thread.join(timeout=3)
        self.server.server_close()
        self.assertFalse(self.thread.is_alive())

    def test_api_rejection_propagates_instead_of_reporting_success(self):
        self.reply = {'ok': False, 'error': 'channel_not_found'}
        with self.assertRaises(SlackApiError):
            self.module.slack_message(self.event(), {})
        self.assertEqual(len(self.requests), 1)

    def test_missing_configuration_does_not_send(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(self.module.slack_message(self.event(), {}),
                             'Please specify a slack token and slack channel')
        self.assertEqual(self.requests, [])

    def test_malformed_pod_fails_without_sending(self):
        event = self.event()
        del event['data']['object']['metadata']['name']
        with self.assertRaises(KeyError):
            self.module.slack_message(event, {})
        self.assertEqual(self.requests, [])

    def event(self, kind='ADDED'):
        return {'data': {'type': kind, 'object': {
            'metadata': {'name': 'pod-one', 'namespace': 'default'},
            'spec': {'nodeName': 'worker-one'}}}}

    def test_posts_unchanged_pod_attachments_over_real_sdk_transport(self):
        for kind, color in [('ADDED', '56ff00'), ('MODIFIED', 'f0ff00'),
                            ('DELETED', '#ff0000')]:
            with self.subTest(kind=kind):
                self.module.slack_message(self.event(kind), {})
                self.assertEqual(len(self.requests), 1)
                path, headers, payload = self.requests.pop()
                self.assertEqual(path, '/chat.postMessage')
                self.assertEqual(headers['Authorization'], 'Bearer offline-fixture')
                self.assertEqual(payload['channel'], 'test-channel')
                self.assertEqual(payload['attachments'], [{
                    'title': kind + ' Pod event', 'color': color,
                    'fields': [{'title': 'Name', 'value': 'pod-one'},
                               {'title': 'Namespace', 'value': 'default'},
                               {'title': 'Node', 'value': 'worker-one'}]}])


if __name__ == "__main__":
    unittest.main()
