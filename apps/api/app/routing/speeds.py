"""Speed defaults and ``maxspeed`` parsing for graph building.

Used only when building a graph from OSM tags (``scripts/build_graph.py`` and
the checked-in fixture generator). The API runtime never parses OSM tags.

``maxspeed`` wins when it parses to a positive value; otherwise the highway
class table below is used. Values are km/h.
"""

from __future__ import annotations

import re

DEFAULT_SPEED_KPH = 30.0

# Fallback speeds by OSM highway tag (km/h). Conservative urban defaults.
HIGHWAY_SPEED_KPH: dict[str, float] = {
    "motorway": 100.0,
    "motorway_link": 60.0,
    "trunk": 80.0,
    "trunk_link": 50.0,
    "primary": 60.0,
    "primary_link": 40.0,
    "secondary": 50.0,
    "secondary_link": 40.0,
    "tertiary": 40.0,
    "tertiary_link": 30.0,
    "unclassified": 30.0,
    "residential": 30.0,
    "living_street": 10.0,
    "service": 20.0,
    "track": 15.0,
    "road": 30.0,
}

_MPH_TO_KPH = 1.609344
_MAXSPEED_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(mph|km/h|kph)?\s*$", re.IGNORECASE)
_SPECIAL_MAXSPEED = {"walk": 5.0}

HIGHWAY_CLASS_TABLE_MD = """
| highway | km/h |
|---|---:|
| motorway / motorway_link | 100 / 60 |
| trunk / trunk_link | 80 / 50 |
| primary / primary_link | 60 / 40 |
| secondary / secondary_link | 50 / 40 |
| tertiary / tertiary_link | 40 / 30 |
| unclassified / residential / road | 30 |
| living_street | 10 |
| service | 20 |
| track | 15 |
| anything unknown | 30 |
"""


def parse_maxspeed(value: object) -> float | None:
    """Parse an OSM ``maxspeed`` value to km/h, or ``None`` if unusable."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        speed = float(value)
        return speed if speed > 0 else None
    if isinstance(value, (list, tuple)):
        # OSM can have multiple values; use the first usable one.
        for item in value:
            parsed_item = parse_maxspeed(item)
            if parsed_item is not None:
                return parsed_item
        return None
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if not text:
        return None
    if text in _SPECIAL_MAXSPEED:
        return _SPECIAL_MAXSPEED[text]
    match = _MAXSPEED_RE.match(text)
    if not match:
        return None
    speed = float(match.group(1))
    unit = (match.group(2) or "").lower()
    if unit == "mph":
        speed *= _MPH_TO_KPH
    return speed if speed > 0 else None


def speed_kph_for(highway: object, maxspeed: object = None) -> float:
    """Resolve edge speed: parsed ``maxspeed`` first, then highway table."""
    parsed = parse_maxspeed(maxspeed)
    if parsed is not None:
        return parsed
    if isinstance(highway, str):
        return HIGHWAY_SPEED_KPH.get(highway.strip().lower(), DEFAULT_SPEED_KPH)
    if isinstance(highway, (list, tuple)):
        for item in highway:
            if isinstance(item, str) and item.lower() in HIGHWAY_SPEED_KPH:
                return HIGHWAY_SPEED_KPH[item.lower()]
    return DEFAULT_SPEED_KPH
