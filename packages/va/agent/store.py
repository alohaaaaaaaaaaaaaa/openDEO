"""In-memory project state for the agent loop.

Apply operations atomically, increment the version and keep a history of accepted edits.
"""

from __future__ import annotations

from va.core.models import AssetMeta, Timeline
from va.core.ops import ApplyResult, OpContext, apply_ops


class TimelineStore:
    def __init__(self, timeline: Timeline, assets: dict[str, AssetMeta]):
        self.timeline = timeline.model_copy(deep=True)
        self.assets = assets
        self.versions: list[Timeline] = [self.timeline]

    def apply(self, ops: list[dict], expected_version: int | None = None) -> ApplyResult:
        result = apply_ops(
            self.timeline,
            ops,
            OpContext(assets=self.assets),
            expected_version=expected_version if expected_version is not None else self.timeline.version,
        )
        if result.ok and result.timeline is not None:
            self.timeline = result.timeline
            self.versions.append(result.timeline)
        return result

    def snapshot(self) -> Timeline:
        return self.timeline.model_copy(deep=True)
