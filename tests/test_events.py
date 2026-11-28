"""Offline tests: no Kubernetes credentials, cluster, or Slack required."""
import os
import subprocess
import sys
import unittest


class ImportTests(unittest.TestCase):
    def test_import_does_not_parse_cli_or_load_cluster_configuration(self):
        env = dict(os.environ, KUBECONFIG="/nonexistent/offline-test")
        result = subprocess.run(
            [sys.executable, "-c", "import events.main", "--unknown-option"],
            env=env, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


    def test_missing_address_is_failure_without_loading_credentials(self):
        env = dict(os.environ, KUBECONFIG='/nonexistent/offline-test')
        env.pop('NATS_ADDRESS', None)
        result = subprocess.run([sys.executable, 'events/main.py'], env=env,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertIn('No NATS cluster specified', result.stderr)
        self.assertNotIn('Invalid kube-config', result.stderr)

    def test_incluster_configuration_preserves_environment_and_cli_options(self):
        from unittest.mock import patch
        from events import main
        with patch.dict(os.environ, {'NATS_ADDRESS': 'nats://example.invalid:4222'}), \
                patch.object(sys, 'argv', ['main.py', '--in-cluster', '--output-events', '--connect-timeout', '3']), \
                patch.object(main.config, 'load_incluster_config') as incluster, \
                patch.object(main.config, 'load_kube_config') as local, \
                patch.object(main.client, 'CoreV1Api') as api:
            args, actual = main.configure()
            incluster.assert_called_once_with()
            local.assert_not_called()
            self.assertIs(actual, api.return_value)
            self.assertEqual(args.nats_address, 'nats://example.invalid:4222')
            self.assertEqual(args.conn_timeout, 3)
            self.assertTrue(args.enable_output)


class WatchTests(unittest.TestCase):
    def test_idle_timeout_resumes_from_last_resource_version(self):
        import threading
        from types import SimpleNamespace
        from unittest.mock import Mock
        from urllib3.exceptions import ReadTimeoutError
        from events import main

        watcher = Mock(resource_version='42')
        watcher.stream.side_effect = [ReadTimeoutError(None, None, 'idle'), iter([{'type': 'ADDED'}])]
        api = SimpleNamespace(list_pod_for_all_namespaces=object())
        self.assertEqual(list(main.pod_events(api, watcher, threading.Event())), [{'type': 'ADDED'}])
        self.assertEqual(watcher.stream.call_count, 2)
        self.assertEqual(watcher.stream.call_args.kwargs['resource_version'], '42')


class PublisherTests(unittest.IsolatedAsyncioTestCase):
    async def test_idle_watch_does_not_block_nats_heartbeat(self):
        import asyncio
        import threading
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from events import main

        heartbeat = threading.Event()
        responsive = []

        def stream():
            responsive.append(heartbeat.wait(0.5))
            return
            yield

        args = SimpleNamespace(nats_address='localhost:4222', conn_timeout=1,
                               conn_attempts=0, conn_wait=0, enable_output=False)
        with patch.object(main, 'NATS', return_value=AsyncMock()), patch.object(main.watch, 'Watch') as factory:
            factory.return_value.stream.return_value = stream()
            asyncio.get_running_loop().call_later(0.05, heartbeat.set)
            await main.run(args, SimpleNamespace(list_pod_for_all_namespaces=object()))
        self.assertEqual(responsive, [True], 'blocking Kubernetes watch starved the asyncio loop')

    async def test_cancellation_waits_for_watch_worker_before_closing_generator(self):
        import asyncio
        import threading
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from events import main

        entered = threading.Event()
        release = threading.Event()
        stopped = []
        def stream():
            try:
                entered.set()
                release.wait(2)
                yield None
            finally:
                stopped.append(True)

        nc = AsyncMock()
        args = SimpleNamespace(nats_address='localhost:4222', conn_timeout=1,
                               conn_attempts=0, conn_wait=0, enable_output=False)
        with patch.object(main, 'NATS', return_value=nc), patch.object(main.watch, 'Watch') as factory:
            factory.return_value.stream.return_value = stream()
            factory.return_value.stop.side_effect = release.set
            task = asyncio.create_task(main.run(args, SimpleNamespace(list_pod_for_all_namespaces=object())))
            self.assertTrue(await asyncio.to_thread(entered.wait, 1))
            task.cancel()
            try:
                with self.assertRaises(asyncio.CancelledError):
                    await task
            finally:
                release.set()
        self.assertEqual(stopped, [True])
        nc.close.assert_awaited_once()

    async def test_publish_failure_closes_watch_generator_and_nats(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from events import main

        stopped = []
        def stream():
            try:
                yield {'type': 'ADDED', 'raw_object': {}, 'object': SimpleNamespace(kind='Pod', metadata=SimpleNamespace(name='p'))}
            finally:
                stopped.append(True)

        events = stream()
        nc = AsyncMock()
        nc.publish.side_effect = RuntimeError('publish failed')
        args = SimpleNamespace(nats_address='localhost:4222', conn_timeout=1,
                               conn_attempts=0, conn_wait=0, enable_output=False)
        with patch.object(main, 'NATS', return_value=nc), patch.object(main.watch, 'Watch') as factory:
            factory.return_value.stream.return_value = events
            with self.assertRaisesRegex(RuntimeError, 'publish failed'):
                await main.run(args, SimpleNamespace(list_pod_for_all_namespaces=object()))
            factory.return_value.stop.assert_called_once()
        nc.close.assert_awaited_once()
        self.assertEqual(stopped, [True])

    async def test_real_nats_client_publishes_original_wire_payload_and_closes(self):
        import asyncio
        import json
        from types import SimpleNamespace
        from unittest.mock import patch
        from events import main

        messages = []
        closed = asyncio.Event()

        async def broker(reader, writer):
            writer.write(b'INFO {"server_id":"offline","version":"1.4.0","proto":1,"max_payload":1048576}\r\n')
            await writer.drain()
            try:
                while line := await reader.readline():
                    if line == b"PING\r\n":
                        writer.write(b"PONG\r\n")
                        await writer.drain()
                    elif line.startswith(b"PUB "):
                        _, subject, length = line.split()
                        payload = await reader.readexactly(int(length) + 2)
                        messages.append((subject, json.loads(payload[:-2])))
            finally:
                writer.close()
                await writer.wait_closed()
                closed.set()

        server = await asyncio.start_server(broker, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        raw = {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": "test-pod", "namespace": "default"}, "spec": {"containers": [], "nodeName": "node-1"}}
        requests = []

        async def kubernetes_api(reader, writer):
            requests.append(await reader.readuntil(b'\r\n\r\n'))
            body = ''.join(json.dumps({'type': kind, 'object': raw}) + '\n' for kind in ('ADDED', 'MODIFIED', 'DELETED')).encode()
            writer.write(b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: ' + str(len(body)).encode() + b'\r\n\r\n' + body)
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        http = await asyncio.start_server(kubernetes_api, '127.0.0.1', 0)
        configuration = main.client.Configuration()
        configuration.host = f'http://127.0.0.1:{http.sockets[0].getsockname()[1]}'
        configuration.proxy = None
        args = SimpleNamespace(nats_address=f"nats://127.0.0.1:{port}", conn_timeout=1, conn_attempts=0, conn_wait=0, enable_output=False)
        try:
            with main.client.ApiClient(configuration) as api_client:
                await asyncio.wait_for(main.run(args, main.client.CoreV1Api(api_client)), 5)
            await asyncio.wait_for(closed.wait(), 2)
            self.assertEqual(messages, [(b"k8s_events", {"type": kind, "object": raw}) for kind in ('ADDED', 'MODIFIED', 'DELETED')])
            self.assertEqual(len(requests), 1)
            self.assertIn(b'/api/v1/pods?', requests[0])
            self.assertIn(b'watch=true', requests[0])
        finally:
            http.close()
            await http.wait_closed()
            server.close()
            await server.wait_closed()


if __name__ == "__main__":
    unittest.main()
