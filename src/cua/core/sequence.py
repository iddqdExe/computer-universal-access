"""Timed input sequences executed locally in one tool call (combos, test scripts).

Wait deadlines are absolute from the start, so slow steps never accumulate drift.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from .control import Control

MAX_SEQUENCE_MS = 60_000

Button = Literal["left", "right", "middle"]


class _Step(BaseModel):
    model_config = {"extra": "forbid"}


class KeyStep(_Step):
    action: Literal["key"]
    combo: str
    repeat: int = Field(1, ge=1, le=100)
    hold_ms: int = Field(0, ge=0)


class KeyDownStep(_Step):
    action: Literal["key_down"]
    combo: str


class KeyUpStep(_Step):
    action: Literal["key_up"]
    combo: str


class TypeStep(_Step):
    action: Literal["type"]
    text: str
    mode: Literal["unicode", "keys"] = "unicode"


class ClickStep(_Step):
    action: Literal["click"]
    x: float
    y: float
    display: int | Literal["all"] | None = None
    button: Button = "left"
    count: int = Field(1, ge=1, le=3)


class MoveStep(_Step):
    action: Literal["move"]
    x: float
    y: float
    display: int | Literal["all"] | None = None
    duration_ms: int = Field(0, ge=0)


class MouseDownStep(_Step):
    action: Literal["mouse_down"]
    button: Button = "left"


class MouseUpStep(_Step):
    action: Literal["mouse_up"]
    button: Button = "left"


class MoveRelativeStep(_Step):
    action: Literal["move_relative"]
    dx: int
    dy: int


class ScrollStep(_Step):
    action: Literal["scroll"]
    x: float
    y: float
    display: int | Literal["all"] | None = None
    direction: Literal["up", "down", "left", "right"]
    amount: float = 3
    unit: Literal["lines", "pixels"] = "lines"


class WaitStep(_Step):
    action: Literal["wait"]
    ms: int = Field(ge=0)


class ScreenshotStep(_Step):
    action: Literal["screenshot"]
    display: int | Literal["all"] | None = None


Step = Annotated[
    KeyStep | KeyDownStep | KeyUpStep | TypeStep | ClickStep | MoveStep | MouseDownStep
    | MouseUpStep | MoveRelativeStep | ScrollStep | WaitStep | ScreenshotStep,
    Field(discriminator="action"),
]
_STEP = TypeAdapter(Step)


def estimate_ms(steps: list[Any]) -> int:
    total = 0
    for s in steps:
        total += getattr(s, "ms", 0) if s.action == "wait" else 0
        total += getattr(s, "hold_ms", 0) * getattr(s, "repeat", 1)
        total += getattr(s, "duration_ms", 0)
    return total


def parse_steps(raw: list[dict]) -> list[Any]:
    steps = []
    for i, item in enumerate(raw):
        try:
            steps.append(_STEP.validate_python(item))
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(p) for p in first.get("loc", ()))
            raise ValueError(f"Invalid step {i} ({where}): {first.get('msg')}") from None
    total = estimate_ms(steps)
    if total > MAX_SEQUENCE_MS:
        raise ValueError(
            f"Sequence would take {total} ms; the limit is {MAX_SEQUENCE_MS} ms."
        )
    return steps


def run_sequence(
    steps: list[Any],
    perform: Callable[[Any], Any],
    control: Control,
    sleep_until: Callable[[float], None],
    clock: Callable[[], float],
    prepare: Callable[[Any], None] | None = None,
) -> list[Any]:
    """prepare(step) runs before a step (a check, raising a window); its time moves the rest
    of the schedule, so the waits after it keep their length."""
    start = clock()
    offset = 0.0
    shots: list[Any] = []
    try:
        for step in steps:
            control.check()
            if step.action == "wait":
                offset += step.ms / 1000
                sleep_until(start + offset)
                continue
            if prepare is not None:
                before = clock()
                prepare(step)
                start += clock() - before
            result = perform(step)
            offset += estimate_ms([step]) / 1000
            if step.action == "screenshot":
                shots.append(result)
        return shots
    except BaseException:
        control.held.release_all()
        raise
