"""Accessibility tree of the frontmost app, with short-lived element ids."""

from __future__ import annotations

import threading

from AppKit import NSWorkspace
from ApplicationServices import (
    AXUIElementCopyAttributeValue,
    AXUIElementCopyMultipleAttributeValues,
    AXUIElementCreateApplication,
    AXUIElementPerformAction,
    AXUIElementSetAttributeValue,
    AXValueGetType,
    AXValueGetValue,
    AXValueRef,
    kAXChildrenAttribute,
    kAXDescriptionAttribute,
    kAXEnabledAttribute,
    kAXErrorActionUnsupported,
    kAXErrorSuccess,
    kAXFocusedAttribute,
    kAXFocusedWindowAttribute,
    kAXPositionAttribute,
    kAXPressAction,
    kAXRoleAttribute,
    kAXSizeAttribute,
    kAXTitleAttribute,
    kAXValueAttribute,
    kAXValueAXErrorType,
    kAXValueCGPointType,
    kAXValueCGSizeType,
    kAXWindowsAttribute,
)

from ..core.backend import BackendError, UIElement, Unsupported
from ..core.geometry import Rect

INTERACTIVE_ROLES = frozenset({
    "AXButton", "AXCheckBox", "AXRadioButton", "AXTextField", "AXTextArea", "AXComboBox",
    "AXPopUpButton", "AXMenuButton", "AXMenuItem", "AXLink", "AXSlider", "AXIncrementor",
    "AXDisclosureTriangle", "AXSearchField",
})  # fmt: skip
CLIPPING_ROLES = frozenset({"AXWindow", "AXScrollArea"})  # content outside them is not shown
UNCLIPPED_ROLES = frozenset({"AXMenu", "AXPopover"})  # these may hang outside their window
MAX_DEPTH = 30
MAX_VISITED = 5000  # web views can hold huge trees; stop walking after this many nodes
VALUE_LIMIT = 80
UNKNOWN_ID = "Unknown element id; call ui_tree again."

_ATTRS = [
    kAXRoleAttribute, kAXChildrenAttribute, kAXTitleAttribute, kAXDescriptionAttribute,
    kAXValueAttribute, kAXEnabledAttribute, kAXFocusedAttribute, kAXPositionAttribute,
    kAXSizeAttribute,
]  # fmt: skip


def _is_missing(value) -> bool:
    return value is None or (
        isinstance(value, AXValueRef) and AXValueGetType(value) == kAXValueAXErrorType
    )


def _attributes(element) -> dict[str, object]:
    err, values = AXUIElementCopyMultipleAttributeValues(element, _ATTRS, 0, None)
    if err != kAXErrorSuccess or values is None:
        return {}
    return {a: v for a, v in zip(_ATTRS, values, strict=True) if not _is_missing(v)}


def _ax_value(value, kind):
    ok, result = AXValueGetValue(value, kind, None)
    return result if ok else None


def _bounds(attrs: dict[str, object]) -> Rect | None:
    pos, size = attrs.get(kAXPositionAttribute), attrs.get(kAXSizeAttribute)
    if not isinstance(pos, AXValueRef) or not isinstance(size, AXValueRef):
        return None
    p, s = _ax_value(pos, kAXValueCGPointType), _ax_value(size, kAXValueCGSizeType)
    if p is None or s is None:
        return None
    return Rect(float(p.x), float(p.y), float(s.width), float(s.height))


def _text(value) -> str:
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, (str, int, float)):
        text = str(value).replace("\n", " ")
        return text if len(text) <= VALUE_LIMIT else text[: VALUE_LIMIT - 1] + "…"
    return ""


class AXTree:
    """Walks the frontmost app's tree; ids e1, e2, ... are valid until the next walk."""

    def __init__(self) -> None:
        self._elements: dict[str, object] = {}
        self._lock = threading.Lock()

    def _roots(self, scope: str) -> list:
        front = NSWorkspace.sharedWorkspace().frontmostApplication()
        if front is None:
            raise BackendError("No app is frontmost.")
        app = AXUIElementCreateApplication(front.processIdentifier())
        attr = kAXFocusedWindowAttribute if scope == "window" else kAXWindowsAttribute
        err, value = AXUIElementCopyAttributeValue(app, attr, None)
        if err != kAXErrorSuccess or not value:
            if scope == "window":
                raise BackendError(
                    f"{front.localizedName()} has no focused window readable through "
                    "Accessibility; try scope='app' or run check_setup."
                )
            return []
        return [value] if scope == "window" else list(value)

    def tree(self, scope: str, interactive_only: bool, max_elements: int) -> list[UIElement]:
        out: list[UIElement] = []
        elements: dict[str, object] = {}
        # Each entry carries the area its element can be seen in (None: unknown, so visible).
        stack: list[tuple[object, int, Rect | None]] = [
            (root, 0, None) for root in reversed(self._roots(scope))]
        visited = 0
        while stack and len(out) < max_elements and visited < MAX_VISITED:
            element, depth, clip = stack.pop()
            visited += 1
            attrs = _attributes(element)
            role = str(attrs.get(kAXRoleAttribute) or "")
            bounds = _bounds(attrs)
            if role in UNCLIPPED_ROLES:
                clip = None
            hidden = bounds is not None and clip is not None and not clip.contains(
                bounds.x + bounds.width / 2, bounds.y + bounds.height / 2)
            if bounds is not None and role in CLIPPING_ROLES:
                clip = bounds if clip is None else clip.intersection(bounds)
            if bounds is not None and (not interactive_only or role in INTERACTIVE_ROLES):
                eid = f"e{len(out) + 1}"
                elements[eid] = element
                out.append(UIElement(
                    id=eid,
                    role=role,
                    name=_text(attrs.get(kAXTitleAttribute)) or _text(
                        attrs.get(kAXDescriptionAttribute)),
                    value=_text(attrs.get(kAXValueAttribute)),
                    enabled=bool(attrs.get(kAXEnabledAttribute, True)),
                    focused=bool(attrs.get(kAXFocusedAttribute, False)),
                    bounds=bounds,
                    hidden=hidden,
                ))
            children = attrs.get(kAXChildrenAttribute)
            if depth < MAX_DEPTH and children:
                stack.extend((child, depth + 1, clip) for child in reversed(list(children)))
        with self._lock:
            self._elements = elements
        return out

    def _element(self, element_id: str):
        with self._lock:
            element = self._elements.get(element_id)
        if element is None:
            raise BackendError(UNKNOWN_ID)
        return element

    def press(self, element_id: str) -> None:
        err = AXUIElementPerformAction(self._element(element_id), kAXPressAction)
        if err == kAXErrorActionUnsupported:
            raise Unsupported(f"{element_id} cannot be pressed through Accessibility.")
        if err != kAXErrorSuccess:
            # Apps often report an error when the press opened a modal dialog.
            raise BackendError(
                f"Pressing {element_id} reported AX error {err}; it may still have worked. "
                "Take a screenshot to check."
            )

    def focus(self, element_id: str) -> None:
        err = AXUIElementSetAttributeValue(self._element(element_id), kAXFocusedAttribute, True)
        if err != kAXErrorSuccess:
            raise BackendError(f"Could not focus {element_id} (AX error {err}).")
