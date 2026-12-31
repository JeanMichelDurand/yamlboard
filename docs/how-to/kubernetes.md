---
title: "Kubernetes: run several replicas of the board"
description: "Run two or more yamlboard replicas behind a load balancer: a Kubernetes example with sticky sessions, health checks, a read-only file system and secrets, and what a reader sees when a replica stops."
---

# Run several replicas on Kubernetes

[`examples/kubernetes`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/kubernetes) runs two replicas
of [the image](docker.md) behind an Ingress, on a sample report that needs no database. It is written for Traefik.

```bash
kubectl apply -k examples/kubernetes
```

Before that, change in `board.yaml` the host name (`board.example.com`, three places), and create the certificate's
secret, unless your cluster makes it:

```bash
kubectl create secret tls yamlboard-tls --cert=tls.crt --key=tls.key
```

## Sticky sessions

A reader's session (their filters, their page) lives in the memory of one replica. When a connection drops, the page
reconnects by itself and finds its session, provided it comes back to **the same replica**, within Streamlit's two
minutes. So the load balancer must send a reader always to the same replica. The example asks Traefik for a cookie,
`yamlboard_replica`, by annotations of the Service. The cookie is `secure`: without `https` the browser does not send
it back, and readers change replica.

With another load balancer, turn on its own cookie affinity, and let WebSockets through. Only Traefik was tried.
Affinity by the reader's IP address puts all the readers behind one company proxy on one replica.

## Secrets

Both are optional, and the pods read them when they start. From 1.11, a password can also be [a mounted
file](../concepts/datasources.md#secrets-from-files): changed, it applies from the next query, without a restart.

The variables that `datasources.yml` names as `${VAR}`:

```bash
kubectl create secret generic yamlboard-env --from-literal=PGPASSWORD=...
```

The [sign-in](../concepts/sign-in.md) providers, with `access.yml` in the reports:

```bash
kubectl create secret generic yamlboard-signin --from-file=secrets.toml=.streamlit/secrets.toml
```

Every replica must have the same `cookie_secret`, as it does here: it signs the cookie that says who the reader is.
After changing a secret, restart the pods: `kubectl rollout restart deployment/yamlboard`.

## Your reports

List your files in `kustomization.yaml`: they become a ConfigMap, and a changed file starts new pods. A ConfigMap holds
1 MiB at most, and no subfolders. For more, build an image of your own and remove the `reports` volume and its mount:

```dockerfile
FROM ghcr.io/jeanmicheldurand/yamlboard:1.16.0
COPY reports /reports
```

Or [deploy the reports from Git](deploy.md) to object storage or a database, and start the board on that address
(`args: [run, "s3://BUCKET/NAME", --server.address=0.0.0.0]`): a merged change then needs no image and no new pod. Each replica
takes it by itself, within 30 seconds or so.

## The other choices

| In the example | Why |
|---|---|
| `readOnlyRootFilesystem`, no capability, uid 10001 | The board writes only to `/tmp`, a volume of the pod. A large Excel download [takes room there](export.md#how-many-rows) while it is made |
| `YAMLBOARD_LOG_DIR=-` | The run log goes to [standard output](run-log.md#in-a-container-standard-output-only), for `kubectl logs`; needs 1.10.0 |
| `STREAMLIT_BROWSER_SERVER_ADDRESS` | The address printed at start; without it, Streamlit asks an outside service for the machine's public address |
| Probes on `/_stcore/health` | It says that the server answers, not that a database does: a database that is down must not restart the board |
| `maxUnavailable: 0`, `PodDisruptionBudget` | One replica always answers during an update, or while a node is emptied |
| `resources` | A starting point, not a measure of your reports: see [Load of one replica](../reference/load.md) |

- Each replica has its own result cache: the same query can run once per replica.
- To watch the replicas with Prometheus or Datadog, see [Docker and Kubernetes](metrics.md#docker-and-kubernetes).
- Run [`yamlboard alert`](alerts.md) once, in a CronJob, not in the replicas.

## When a replica stops

Its readers move to another replica. What they chose is kept (tried with a view turned on by hand), because the browser
holds it too; the query runs again. The chart stays on screen meanwhile, but clicks wait.

Measured on 2026-12-30 with this example on one node of k3s 1.34 and Traefik 3.3, by deleting pods and by
`kubectl rollout restart`: the page was disconnected for 17 to 18 seconds in five tries, and for 2 seconds in one. In
the long case, traced once, the page retried at once, while Traefik still knew the pod that had gone; one request then
hung until the page gave it up. Update the board when few people read it.

## What was tested

- In CI, for each change: two replicas behind Traefik, with the same restrictions (`tests/replicas`). Readers who
  reconnect find their session; without the cookie they lose it; the readers of a stopped replica go on with the other.
  The manifests are checked against Kubernetes' schemas.
- By hand: the example as it is, on k3s 1.34, in a browser.
- Not tested: sign-in across replicas, several nodes, other load balancers.
