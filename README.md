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

This is an **events-only** migration. `functions/`, Kubeless, the cluster manifests,
and the published `jaxxstorm/kubernetes-events:latest` image remain legacy and
unchanged. In particular, the Python 3.6 Slack function and its dependency backlog
are **not fixed** by the publisher update. Do not treat the deployment instructions
below as a validated or secure production deployment.

The new dependency closure does not include the old ADAL, PyJWT, RSA, or
cryptography stack. In-cluster service-account authentication and ordinary token,
certificate, or exec-plugin kubeconfigs are the intended paths. Legacy cloud auth
providers are not validated; migrate those kubeconfigs separately. Compatibility
with the historical Kubernetes/Kubeless/NATS manifests still requires operator
validation. No cluster or Slack service is used by the tests.

## Offline validation

From the repository root, in the Python 3.12 environment above:

```sh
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

# Kubeless Function

To run the Kubeless function, use the kubeless CLI and set the environment variables like so:

```
kubeless function deploy slack --runtime python3.6 --handler slack.slack_message --from-file functions/slack.py -n kubeless --env SLACK_TOKEN=<xoxb-token> --env SLACK_CHANNEL=<channel> --dependencies functions/requirements.txt
```
