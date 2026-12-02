"""Selection logic: which pods on a shared CI container host are safe to close out.

The pattern this implements:

* CI jobs run as pods on shared hosts. A job that has finished but whose pod
  (and any helper/daemon containers it started) is left behind keeps holding
  host memory and CPU. Enough leftovers and the next jobs on the host get
  OOM-killed (exit code 137) even though the host was sized generously.
* Cleanup must be *terminal-state only*: a pod is eligible only when every
  container in it has terminated. Running, pending, or unknown pods are
  never touched, so cleanup can never kill live work.
* Cleanup is *idempotent and age-gated*: a pod must have been finished for
  at least ``min_age_seconds`` before it is selected, so log/metric shippers
  and humans still get a window to inspect a just-finished job.
* Only pods that opt in via a label are managed, so unrelated workloads on
  the same cluster are out of scope by construction.

The functions here are pure: they take pod objects shaped like the items of
``kubectl get pods -o json`` and return the subset to delete. That keeps the
policy unit-testable without a cluster.
"""

from __future__ import annotations

from datetime import datetime, timezone

TERMINAL_PHASES = frozenset({"Succeeded", "Failed"})
CI_LABEL = "ci.example.com/job"


def _parse_ts(value: str) -> datetime:
    """Parse a Kubernetes RFC3339 timestamp into an aware datetime."""
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def finished_at(pod: dict) -> datetime | None:
    """Return when the pod's last container terminated, or None.

    A pod counts as finished only when it is in a terminal phase *and*
    every container status reports a terminated state. If any container
    has no terminated timestamp, the pod is not finished.
    """
    status = pod.get("status", {})
    if status.get("phase") not in TERMINAL_PHASES:
        return None
    container_statuses = status.get("containerStatuses") or []
    if not container_statuses:
        return None
    times: list[datetime] = []
    for cs in container_statuses:
        terminated = (cs.get("state") or {}).get("terminated")
        if not terminated or not terminated.get("finishedAt"):
            return None
        times.append(_parse_ts(terminated["finishedAt"]))
    return max(times)


def is_managed(pod: dict) -> bool:
    """True when the pod opted in to CI cleanup via its label."""
    labels = pod.get("metadata", {}).get("labels") or {}
    return CI_LABEL in labels


def select_pods_for_cleanup(
    pods: list[dict],
    *,
    now: datetime | None = None,
    min_age_seconds: int = 900,
    namespaces: set[str] | None = None,
) -> list[dict]:
    """Return the pods that are safe to delete right now.

    A pod is selected when all of the following hold:

    * it carries the CI opt-in label,
    * it is in a terminal phase with every container terminated,
    * it finished at least ``min_age_seconds`` ago,
    * its namespace is in ``namespaces`` (when that filter is given),
    * it is not already being deleted.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    selected: list[dict] = []
    for pod in pods:
        metadata = pod.get("metadata", {})
        if metadata.get("deletionTimestamp"):
            continue
        if namespaces is not None and metadata.get("namespace") not in namespaces:
            continue
        if not is_managed(pod):
            continue
        done = finished_at(pod)
        if done is None:
            continue
        if (now - done).total_seconds() >= min_age_seconds:
            selected.append(pod)
    return selected
