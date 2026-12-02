"""Entrypoint for the cleanup CronJob.

Lists pods with kubectl, applies the selection policy from
``cleanup.select``, and deletes the selected pods. Dry-run is the default:
nothing is deleted unless ``--no-dry-run`` is passed explicitly.

Usage:
    python -m cleanup.run_cleanup [--dry-run | --no-dry-run]
        [--min-age-seconds 900] [--namespace ci] [--namespace ci-gpu]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys

from .select import CI_LABEL, select_pods_for_cleanup


def list_pods(namespaces: list[str]) -> list[dict]:
    """Fetch CI-labelled pods as dicts via kubectl."""
    pods: list[dict] = []
    scopes = namespaces or [None]  # None means all namespaces
    for ns in scopes:
        cmd = ["kubectl", "get", "pods", "-o", "json", "-l", CI_LABEL]
        cmd += ["-n", ns] if ns else ["--all-namespaces"]
        out = subprocess.run(cmd, capture_output=True, text=True, check=True)
        pods.extend(json.loads(out.stdout).get("items", []))
    return pods


def delete_pod(pod: dict) -> None:
    meta = pod["metadata"]
    subprocess.run(
        ["kubectl", "delete", "pod", meta["name"], "-n", meta["namespace"],
         "--ignore-not-found"],
        capture_output=True, text=True, check=True,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", dest="dry_run", action="store_true",
                      default=True, help="print what would be deleted (default)")
    mode.add_argument("--no-dry-run", dest="dry_run", action="store_false",
                      help="actually delete the selected pods")
    parser.add_argument("--min-age-seconds", type=int, default=900,
                        help="only close out pods finished at least this long ago")
    parser.add_argument("--namespace", action="append", default=[],
                        help="restrict to a namespace (repeatable); default: all")
    args = parser.parse_args(argv)

    pods = list_pods(args.namespace)
    selected = select_pods_for_cleanup(
        pods,
        min_age_seconds=args.min_age_seconds,
        namespaces=set(args.namespace) or None,
    )
    for pod in selected:
        meta = pod["metadata"]
        label = f"{meta['namespace']}/{meta['name']}"
        if args.dry_run:
            print(f"dry-run: would delete pod {label}")
        else:
            delete_pod(pod)
            print(f"deleted pod {label}")
    print(f"{len(selected)} of {len(pods)} managed pods selected")
    return 0


if __name__ == "__main__":
    sys.exit(main())
