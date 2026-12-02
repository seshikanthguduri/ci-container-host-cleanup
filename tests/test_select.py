"""Tests for the cleanup selection policy, over sample pod states.

No cluster needed: pods are plain dicts shaped like `kubectl get pods -o json`
items. The cases encode the safety rules of the pattern:

* terminal-state only (never Running / Pending / Unknown),
* every container terminated, not just the main one,
* finished at least `min_age_seconds` ago,
* opt-in label required,
* already-deleting pods skipped,
* namespace filter respected.
"""

from datetime import datetime, timedelta, timezone

from cleanup.select import finished_at, select_pods_for_cleanup

NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def ts(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_pod(name="job-1", namespace="ci", phase="Succeeded", age_minutes=60,
             label=True, containers=1, running_sidecar=False, deleting=False):
    finished = NOW - timedelta(minutes=age_minutes)
    statuses = []
    for i in range(containers):
        if running_sidecar and i == containers - 1:
            statuses.append({"name": f"c{i}", "state": {"running": {"startedAt": ts(finished)}}})
        else:
            statuses.append({
                "name": f"c{i}",
                "state": {"terminated": {"finishedAt": ts(finished), "exitCode": 0}},
            })
    pod = {
        "metadata": {
            "name": name,
            "namespace": namespace,
            "labels": {"ci.example.com/job": "build"} if label else {},
        },
        "status": {"phase": phase, "containerStatuses": statuses},
    }
    if deleting:
        pod["metadata"]["deletionTimestamp"] = ts(NOW)
    return pod


def names(selected):
    return [p["metadata"]["name"] for p in selected]


def test_finished_terminal_pod_is_selected():
    pod = make_pod()
    assert names(select_pods_for_cleanup([pod], now=NOW)) == ["job-1"]


def test_running_pod_is_never_selected():
    pod = make_pod(phase="Running")
    assert select_pods_for_cleanup([pod], now=NOW) == []


def test_pending_and_unknown_pods_are_never_selected():
    pods = [make_pod(name="p", phase="Pending"), make_pod(name="u", phase="Unknown")]
    assert select_pods_for_cleanup(pods, now=NOW) == []


def test_recently_finished_pod_waits_for_min_age():
    pod = make_pod(age_minutes=5)  # finished 5 minutes ago, default gate is 15
    assert select_pods_for_cleanup([pod], now=NOW) == []
    assert names(select_pods_for_cleanup([pod], now=NOW, min_age_seconds=60)) == ["job-1"]


def test_running_sidecar_blocks_selection():
    # Main container done, helper still running: not terminal, hands off.
    pod = make_pod(containers=2, running_sidecar=True)
    assert finished_at(pod) is None
    assert select_pods_for_cleanup([pod], now=NOW) == []


def test_failed_pod_with_oomkilled_container_is_selected():
    pod = make_pod(phase="Failed")
    pod["status"]["containerStatuses"][0]["state"]["terminated"] = {
        "finishedAt": ts(NOW - timedelta(hours=2)),
        "exitCode": 137,
        "reason": "OOMKilled",
    }
    assert names(select_pods_for_cleanup([pod], now=NOW)) == ["job-1"]


def test_unlabelled_pod_is_out_of_scope():
    pod = make_pod(label=False)
    assert select_pods_for_cleanup([pod], now=NOW) == []


def test_namespace_filter():
    pods = [make_pod(name="a", namespace="ci"), make_pod(name="b", namespace="other")]
    assert names(select_pods_for_cleanup(pods, now=NOW, namespaces={"ci"})) == ["a"]


def test_already_deleting_pod_is_skipped():
    pod = make_pod(deleting=True)
    assert select_pods_for_cleanup([pod], now=NOW) == []


def test_mixed_fleet_selects_only_safe_pods():
    pods = [
        make_pod(name="old-done", age_minutes=120),
        make_pod(name="still-running", phase="Running"),
        make_pod(name="just-done", age_minutes=1),
        make_pod(name="not-ci", label=False),
    ]
    assert names(select_pods_for_cleanup(pods, now=NOW)) == ["old-done"]
