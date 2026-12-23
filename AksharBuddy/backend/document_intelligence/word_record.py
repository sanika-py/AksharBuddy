"""Internal word record adapter with source coordinates and stable word IDs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence


@dataclass(frozen=True)
class WordRecord:
    """Normalized OCR word with source bounding box, line key, and stable ID."""

    word_id: str
    text: str
    left: int
    top: int
    width: int
    height: int
    confidence: float
    line_key: Any
    order: int

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def bottom(self) -> int:
        return self.top + self.height

    @property
    def center_x(self) -> float:
        return self.left + self.width / 2.0

    @property
    def center_y(self) -> float:
        return self.top + self.height / 2.0

    def to_detection_dict(self) -> dict[str, Any]:
        """Convert back to the legacy detection dict shape without adding keys."""
        return {
            "text": self.text,
            "left": self.left,
            "top": self.top,
            "width": self.width,
            "height": self.height,
            "confidence": self.confidence,
            "lineKey": self.line_key,
            "order": self.order,
        }


def from_detections(detections: Sequence[Mapping[str, Any]]) -> list[WordRecord]:
    """Convert raw OCR detection dicts into immutable WordRecord instances."""
    records: list[WordRecord] = []
    for index, item in enumerate(detections):
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        order = int(item.get("order", index))
        line_key = item.get("lineKey", order)
        records.append(
            WordRecord(
                word_id=f"w{len(records)}",
                text=text,
                left=int(item.get("left", 0)),
                top=int(item.get("top", 0)),
                width=max(0, int(item.get("width", 0))),
                height=max(0, int(item.get("height", 0))),
                confidence=float(item.get("confidence", 0.0)),
                line_key=line_key,
                order=order,
            )
        )
    return records
