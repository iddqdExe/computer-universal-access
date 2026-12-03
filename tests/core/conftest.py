from PIL import Image

from cua.core.geometry import Display, Rect

MAIN = Display(0, "1", "Built-in", Rect(0, 0, 1728, 1117), 2.0, True)
EXT_LEFT = Display(0, "2", "Ext", Rect(-3008, -500, 3008, 1692), 2.0, False)
EXT_RIGHT = Display(0, "3", "Ext", Rect(1728, 0, 3008, 1692), 2.0, False)


def solid(size: tuple[int, int], color: str) -> Image.Image:
    return Image.new("RGB", size, color)
