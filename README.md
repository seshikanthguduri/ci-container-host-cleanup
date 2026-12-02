# CI container-host cleanup: close out finished jobs before they starve the host

A from-scratch reference implementation of the pattern, built for learning and
demonstration. It recreates, in generic form, a pattern used on shared CI
container hosts; it contains no employer's configuration, counts, or code.

Assisted-by: Muse

## The problem

CI jobs run as containers on shared Linux hosts. When a job finishes, its pod
— and any helper or daemon containers the job started — is often left behind.
A leftover pod keeps holding the memory and CPU it reserved. Hosts get more
memory, the fleet runs more concurrent containers, and still the leftovers add
up until the kernel starts killing live jobs: exit code 137, `OOMKilled`.

The failure looks like a memory problem, and raising host memory only delays
it. The root cause is lifecycle: finished work is never closed out, so host
capacity leaks away one finished job at a time, and the backlog of requeued
jobs grows behind it.

## The pattern

Close out finished work automatically, on a schedule, with strict safety
rules:

1. **Terminal-state only.** A pod is eligible only when it is in a terminal
   phase (`Succeeded`/`Failed`) *and every container in it has terminated*.
   A finished main container with a still-running helper does not qualify.
   Cleanup can therefore never kill live work.
2. **Age gate.** A pod must have been finished for a minimum time
   (15 minutes by default) so logs and metrics can still be collected and a
   human can inspect a just-finished job.
3. **Opt-in scope.** Only pods carrying the label `ci.example.com/job` are
   managed. Everything else on the cluster is out of scope by construction.
4. **No overlapping runs.** The CronJob uses `concurrencyPolicy: Forbid`;
   the selection logic is idempotent, so a missed run is harmless.
5. **The cleaner cleans itself.** `ttlSecondsAfterFinished` garbage-collects
   each cleanup Job shortly after it completes — the same lifecycle rule,
   applied to the tool itself.
6. **Dry-run by default.** The entrypoint deletes nothing unless
   `--no-dry-run` is passed explicitly.

Result: host memory and CPU are returned to the pool after every job, no
manual intervention, and no residual state from one job leaks into the next
job that lands on the same host.

## Architecture

```
            ┌─────────────────────────────┐
 schedule   │  CronJob (every 15 min)     │  concurrencyPolicy: Forbid
 ─────────► │  ttlSecondsAfterFinished    │
            └──────────────┬──────────────┘
                           │ runs
                           ▼
            ┌─────────────────────────────┐      list (label-scoped)
            │  run_cleanup.py             │ ───────────────────────►  K8s API
            │   └─ select.py (pure        │      delete (selected)
            │       policy, unit-tested)  │ ───────────────────────►  K8s API
            └─────────────────────────────┘
              ServiceAccount: list + delete pods only (see manifests/rbac.yaml)
```

* `cleanup/select.py` — the policy as pure functions over pod dicts shaped
  like `kubectl get pods -o json` items. This is the part worth testing, and
  the part worth reusing.
* `cleanup/run_cleanup.py` — thin kubectl wrapper: list, select, delete.
* `manifests/` — the CronJob and least-privilege RBAC.
* `Dockerfile` — Python + kubectl image for the CronJob.

## Run the tests

```console
$ python3.12 -m venv .venv && .venv/bin/pip install pytest
$ .venv/bin/python -m pytest
```

The suite runs entirely offline against sample pod states: terminal vs.
running pods, a still-running sidecar, the min-age gate, the opt-in label,
namespace filtering, and already-deleting pods.

## Try the selection logic without a cluster

```python
from cleanup.select import select_pods_for_cleanup
pods = [...]  # items from `kubectl get pods -o json`
to_delete = select_pods_for_cleanup(pods, min_age_seconds=900)
```

## Alternatives, and how to choose

| Approach | What it does | Choose it when |
|---|---|---|
| **This pattern** (scheduled terminal-state cleanup) | Closes out finished job pods by policy | Leftover *pods/helpers* are the leak; you need an age gate and an opt-in scope that TTL alone can't express |
| `ttlSecondsAfterFinished` on Jobs | The controller deletes a Job (and its pods) N seconds after it finishes | Your CI creates one Job per run and a fixed TTL per Job is enough — simpler, prefer this first if it fits |
| Kubelet/container-runtime GC + node-pressure eviction | Reclaims disk/images and evicts under pressure | The pressure is disk or image bloat, not live-but-finished pods holding reservations |
| Runner-native cleanup (e.g., CI agent removes its own containers) | The agent that started the container removes it | You control the runner end to end; weaker when jobs can kill the agent itself |
| Bigger hosts / more memory | Raises the ceiling | A stopgap only — it delays the 137s; it does not fix the lifecycle leak |

Rule of thumb: prefer the platform's built-in TTL when it covers you. Reach
for a scheduled policy job when cleanup needs judgment — terminal-state
checks across all containers, a grace window, label scoping — rather than a
single timer.

## License

MIT — see `LICENSE`.
