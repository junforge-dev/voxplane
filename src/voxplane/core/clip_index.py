"""Group addressable images by source file without changing stack order."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from voxplane.model import DicomSeriesRecord

if TYPE_CHECKING:
    from isotome_core.cine_timing import CineTiming


@dataclass(frozen=True, slots=True)
class SourceClip:
    # Stack positions in source-frame order. The displayed sequence may be
    # rebuilt by a later import or a saved workspace.
    positions: tuple[int, ...]
    frame_count: int
    reason: str = ""
    timing: CineTiming | None = None

    @property
    def first(self):
        return self.positions[0]


@dataclass(frozen=True, slots=True)
class ClipIndex:
    clips: tuple[SourceClip, ...] = ()
    by_position: tuple[int, ...] = ()
    initial: int = 0

    def at(self, position):
        if position is None or not 0 <= position < len(self.by_position):
            return None
        return self.clips[self.by_position[position]]


EMPTY = ClipIndex()


def clip_index(series: DicomSeriesRecord) -> ClipIndex:
    """Treat ordinary multi-frame objects as clips, never as volume slices."""
    items = series.instances
    if not items or not any(item.image_facts for item in items):
        return EMPTY
    initial = next((n for n, item in enumerate(items)
                    if not item.image_facts or not item.image_facts.reason), 0)
    if not any(item.image_facts and (item.frame_index is not None or item.image_facts.kind in ("XA", "RF"))
               for item in items):
        return ClipIndex(initial=initial)
    groups = {}
    for pos, item in enumerate(items):
        groups.setdefault(item.path, []).append(pos)
    clips, lookup = [], [0] * len(items)
    for positions in groups.values():
        positions.sort(key=lambda pos: items[pos].frame_index or 0)
        facts = items[positions[0]].image_facts
        for pos in positions:
            lookup[pos] = len(clips)
        clips.append(SourceClip(tuple(positions), facts.frame_count if facts else len(positions),
                                facts.reason if facts else "", items[positions[0]].cine_timing))
    return ClipIndex(tuple(clips), tuple(lookup), initial)


def thumbnail_instance(series):
    index = clip_index(series)
    clip = index.at(index.initial)
    if clip:
        return series.instances[clip.positions[len(clip.positions) // 2]]
    middle = series.instances[len(series.instances) // 2]
    return series.instances[index.initial] if middle.image_facts and middle.image_facts.reason else middle
