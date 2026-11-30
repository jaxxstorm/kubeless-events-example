# kubeless-events-example

A repo containing examples of how to manage kubernetes events with kubeless

This repo is designed to accompany [this]() blog post, explaining the thought process and how it works

# Running Locally

The events pipeline can be run locally, assuming you have a NATS cluster deployed to your cluster:

```
kubectl port-forward svc/nats-cluster 4222:4222 -n nats-io
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r events/requirements.txt
python events/main.py -a nats://localhost:4222
```

# Event publisher migration (draft)

The standalone `events/` publisher now targets **Python 3.12**, uses `nats-py`
instead of `asyncio-nats-client`, and pins a fresh Kubernetes client dependency
closure. The subject `k8s_events` and JSON shape `{type, object}` are unchanged.
Kubernetes watch reads run outside the asyncio event loop so idle watches do not
block NATS heartbeats. Read timeouts resume from the last watch resource version;
other watch/publish failures propagate rather than leaving an orphaned task.

The standalone `events/` publisher and `functions/` handler now target Python 3.12.
The Slack handler uses `slack_sdk` rather than the obsolete `slackclient` and
removes the unrelated copied Kubernetes/NATS/auth dependency stack. Kubeless,
cluster manifests, and the published `jaxxstorm/kubernetes-events:latest` image
remain legacy and unchanged. This is **not** a validated production deployment;
Python 3.6 is no longer the supported local function runtime.

The new dependency closure does not include the old ADAL, PyJWT, RSA, or
cryptography stack. In-cluster service-account authentication and ordinary token,
certificate, or exec-plugin kubeconfigs are the intended paths. Legacy cloud auth
providers are not validated; migrate those kubeconfigs separately. Compatibility
with the historical Kubernetes/Kubeless/NATS manifests still requires operator
validation. No cluster or Slack service is used by the tests.

## Offline validation

From the repository root, in the Python 3.12 environment above:

```sh
python -m pip install -r functions/requirements.txt
python -m pip check
python -m unittest discover -s tests -v
```

Tests exercise the actual Kubernetes watch deserializer and NATS client against
loopback HTTP/NATS protocol fixtures, including the unchanged pod message payload.
Additional tests cover idle-loop responsiveness, watch cursor retry, import safety,
publish failure cleanup, and cancellation while a watch read is in progress.
These fixtures are not a real Kubernetes/NATS cluster compatibility test.

`events/requirements.in` records the direct dependencies; `requirements.txt`
records the complete resolved Python 3.12 environment. When updating, resolve the
inputs in an **empty** environment, freeze that environment, then clean-install,
test, and audit the resulting pinned requirements. Do not freeze a development
environment containing unrelated tools.

# Docker Image

Build the migrated publisher locally with:

```sh
docker build -t kubeless-events:local events
```

The historical published image `jaxxstorm/kubernetes-events:latest` and the image
reference in `manifests/events.yaml` have **not** been updated. Building locally
does not publish or deploy the migration.

# Slack function migration (draft)

`functions/slack.py` preserves the `slack_message(event, context)` entry point,
`SLACK_TOKEN` / `SLACK_CHANNEL` configuration, and pod-event attachment fields and
colors. It now calls the synchronous Slack SDK `chat_postMessage` method and uses
stdlib JSON for the already-JSON event. Slack API failures now propagate rather
than being swallowed; caller retry/idempotency policy requires operator review.

`functions/requirements.txt` is the complete **one-package** Python 3.12 closure:
`slack_sdk==3.48.0`, without optional extras. The handler does not use Kubernetes,
NATS, cloud authentication, PyYAML, requests/urllib3 or certifi. Removing that copied
stack covers the dependency requests #3, #7, #9, #11, #12 and #15 by removal, not
by claiming their old minimum-version bumps are sufficient. TLS uses the Python
stdlib/system trust store; OS trust and runtime patching remain operator duties.

Validate the function alone in an empty Python 3.12 environment:

```sh
python -m pip install -r functions/requirements.txt
python -m pip check
python -m unittest discover -s tests -p 'test_functions.py' -v
```

Tests exercise the installed SDK against loopback HTTP only, including all three
pod-event attachments, missing configuration, malformed input, and Slack API
rejection. They do not send Slack messages or validate real tokens/scopes,
workspaces, network/TLS delivery, or the historical Kubeless adapter.

The old deployment command selected `--runtime python3.6` on Kubeless
`v1.0.0-alpha.8`; it is **not a supported deployment path for this migration**.
No replacement deploy command is provided until an operator selects and validates
a Python 3.12-capable function runtime. No manifests or infrastructure are changed.
