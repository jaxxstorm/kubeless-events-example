#!/usr/bin/env python
"""Python 3.12 Slack handler; historical Kubeless deployment is not validated."""
import json
import os

from slack_sdk import WebClient


# Preserve the historical pod-event attachment colors.
color = {'DELETED': '#ff0000', 'MODIFIED': 'f0ff00', 'ADDED': '56ff00'}


def slack_message(event, context):
    slack_token = os.environ.get('SLACK_TOKEN')
    slack_channel = os.environ.get('SLACK_CHANNEL')
    if slack_token is None or slack_channel is None:
        msg = 'Please specify a slack token and slack channel'
        print(msg)
        return msg

    sc = WebClient(token=slack_token)
    # SDK/API failures propagate so the caller does not mistake failure for success.
    sc.chat_postMessage(
        channel=slack_channel,
        text=event['data']['type'] + ' Pod event',
        attachments=[{
            'title': event['data']['type'] + ' Pod event',
            'color': color[event['data']['type']],
            'fields': [
                {'title': 'Name',
                 'value': event['data']['object']['metadata']['name']},
                {'title': 'Namespace',
                 'value': event['data']['object']['metadata']['namespace']},
                {'title': 'Node',
                 'value': event['data']['object']['spec']['nodeName']},
            ],
        }],
    )
    print(json.dumps(event))
