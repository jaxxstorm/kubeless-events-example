#!/usr/bin/env python
"""Publish Kubernetes pod watch events to the existing k8s_events subject."""
import argparse
import asyncio
from contextlib import suppress
import json
import logging
import os
import threading

from urllib3.exceptions import ReadTimeoutError

from kubernetes import client, config, watch
from nats.aio.client import Client as NATS

logger = logging.getLogger(__name__)


def configure():
    parser = argparse.ArgumentParser()
    parser.add_argument('--in-cluster', help='use in cluster kubernetes config', action='store_true')
    parser.add_argument('-a', '--nats-address', help='address of nats cluster', default=os.environ.get('NATS_ADDRESS'))
    parser.add_argument('-d', '--debug', help='enable debug logging', action='store_true')
    parser.add_argument('--output-events', help='output all events to stdout', action='store_true', dest='enable_output')
    parser.add_argument('--connect-timeout', help='NATS connect timeout (s)', type=int, default=10, dest='conn_timeout')
    parser.add_argument('--max-reconnect-attempts', type=int, default=1, dest='conn_attempts')
    parser.add_argument('--reconnect-time-wait', type=int, default=10, dest='conn_wait')
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO)
    if not args.nats_address:
        parser.error('No NATS cluster specified')
    if args.in_cluster:
        config.load_incluster_config()
    else:
        config.load_kube_config()
    return args, client.CoreV1Api()


def pod_events(api, watcher, stopped):
    """Bound idle reads without losing the watch cursor on reconnect."""
    while not stopped.is_set():
        try:
            yield from watcher.stream(
                api.list_pod_for_all_namespaces,
                resource_version=watcher.resource_version,
                _request_timeout=(5, 10),
            )
            return
        except ReadTimeoutError:
            # An idle cluster is not a failed publisher. Other errors propagate.
            continue


async def run(args, api):
    nc = NATS()
    watcher = watch.Watch()
    events = None
    pending = None
    stopped = threading.Event()
    try:
        await nc.connect(
            servers=[args.nats_address], connect_timeout=args.conn_timeout,
            max_reconnect_attempts=args.conn_attempts, reconnect_time_wait=args.conn_wait,
        )
        events = pod_events(api, watcher, stopped)
        end = object()
        while True:
            # Kubernetes' synchronous watch must not starve NATS heartbeat I/O.
            # Shield the worker so cancellation can join it before closing its generator.
            pending = asyncio.create_task(asyncio.to_thread(next, events, end))
            event = await asyncio.shield(pending)
            if event is end:
                break
            logger.info('Event: %s %s %s', event['type'], event['object'].kind, event['object'].metadata.name)
            message = json.dumps({'type': event['type'], 'object': event['raw_object']})
            if args.enable_output:
                print(message)
            await nc.publish('k8s_events', message.encode('utf-8'))
        await nc.flush()
    finally:
        stopped.set()
        watcher.stop()
        try:
            if pending is not None:
                with suppress(Exception):
                    await pending
            if events is not None:
                close = getattr(events, 'close', None)
                if close is not None:
                    close()
        finally:
            await nc.close()


if __name__ == '__main__':
    try:
        arguments, api = configure()
        asyncio.run(run(arguments, api))
    except KeyboardInterrupt:
        logger.info('keyboard shutdown')
