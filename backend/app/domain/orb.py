"""Fixed-level orb presentation and persistent magic cooldown rules."""

from datetime import datetime, timedelta
from colorsys import hls_to_rgb
from math import ceil

from app.domain.item import Item


def orb_glow(level: int) -> str:
    if level == 100:
        return "white-gold"
    colors = ("green", "blue", "violet", "amber")
    band = min(level // 25, 3)
    shade = ("deep", "rich", "bright", "pale")[(level % 25) * 4 // 25]
    return f"{shade} {colors[band]}"


def orb_color(level: int) -> str:
    if level == 100:
        return "#fff2b1"
    hue = (135, 215, 280, 39)[level // 25] / 360
    rgb = hls_to_rgb(hue, 0.38 + (level % 25) * 0.017, 0.88)
    return "#" + "".join(f"{round(channel * 255):02x}" for channel in rgb)


def orb_cooldown(orb: Item, level: int, now: datetime) -> tuple[int, int]:
    """Return remaining seconds and the duration to store on the next use."""
    base = 60 - (level - 1) * 55 // 99
    cooldown = orb.state.get("magic_cooldown")
    if not cooldown:
        return 0, base
    ready_at = datetime.fromisoformat(cooldown["ready_at"])
    remaining = max(0, ceil((ready_at - now).total_seconds()))
    if now - ready_at >= timedelta(hours=24):
        return 0, base
    return remaining, cooldown["seconds"] * 2


def start_orb_cooldown(orb: Item, now: datetime, seconds: int) -> None:
    orb.state["magic_cooldown"] = {
        "ready_at": (now + timedelta(seconds=seconds)).isoformat(),
        "seconds": seconds,
    }
