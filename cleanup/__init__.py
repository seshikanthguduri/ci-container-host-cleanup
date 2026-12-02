"""Terminal-state-only cleanup selection logic for shared CI container hosts."""

from .select import select_pods_for_cleanup

__all__ = ["select_pods_for_cleanup"]
