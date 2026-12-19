"""Geometry helpers for WayWise routing (stdlib only)."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

EARTH_RADIUS_M = 6_371_008.8


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres between two WGS84 points."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = phi2 - phi1
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    )
    return 2.0 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def encode_polyline(
    points: Sequence[tuple[float, float]], precision: int = 6
) -> str:
    """Encode ``(lat, lon)`` points using the Google polyline algorithm.

    Coordinates are multiplied by ``10**precision`` and rounded to integers,
    then delta-encoded and serialised as five-bit chunks with ASCII offset 63.
    """
    factor = 10**precision
    output: list[str] = []
    prev_lat = 0
    prev_lon = 0
    for lat, lon in points:
        lat_i = round(lat * factor)
        lon_i = round(lon * factor)
        output.append(_encode_signed(lat_i - prev_lat))
        output.append(_encode_signed(lon_i - prev_lon))
        prev_lat = lat_i
        prev_lon = lon_i
    return "".join(output)


def decode_polyline(
    encoded: str, precision: int = 6
) -> list[tuple[float, float]]:
    """Decode a polyline produced by :func:`encode_polyline`."""
    factor = float(10**precision)
    points: list[tuple[float, float]] = []
    index = 0
    lat = 0
    lon = 0
    length = len(encoded)
    while index < length:
        delta_lat, index = _decode_value(encoded, index)
        delta_lon, index = _decode_value(encoded, index)
        lat += delta_lat
        lon += delta_lon
        points.append((lat / factor, lon / factor))
    return points


def _encode_signed(value: int) -> str:
    v = ~(value << 1) if value < 0 else value << 1
    chunks: list[str] = []
    while v >= 0x20:
        chunks.append(chr((0x20 | (v & 0x1F)) + 63))
        v >>= 5
    chunks.append(chr(v + 63))
    return "".join(chunks)


def _decode_value(encoded: str, start: int) -> tuple[int, int]:
    result = 0
    shift = 0
    index = start
    while True:
        if index >= len(encoded):
            raise ValueError("Truncated polyline")
        byte = ord(encoded[index]) - 63
        index += 1
        if byte < 0:
            raise ValueError("Invalid polyline character")
        result |= (byte & 0x1F) << shift
        shift += 5
        if byte < 0x20:
            break
    value = ~(result >> 1) if result & 1 else result >> 1
    return value, index


def merge_geometries(
    geometries: Iterable[Sequence[tuple[float, float]]],
) -> list[tuple[float, float]]:
    """Concatenate oriented edge geometries, dropping shared join vertices."""
    merged: list[tuple[float, float]] = []
    for geometry in geometries:
        if not geometry:
            continue
        points = list(geometry)
        if merged and merged[-1] == points[0]:
            points = points[1:]
        merged.extend(points)
    return merged
