"""The analytical enclosure and relief shared by all 64 tiles."""

import numpy as np

FIRST = -500
SIZE = 1_000
TILE = 125
TILES = SIZE // TILE
LOW, HIGH = -64, 319
HEIGHT = HIGH - LOW + 1
CHUNK = 16
CHUNK_ORDER = tuple(
    (cx, cz)
    for rz in (-1, 0)
    for rx in (-1, 0)
    for cz in range(rz * 32, (rz + 1) * 32)
    for cx in range(rx * 32, (rx + 1) * 32)
)


def surface_heights(x, z):
    """Return world Y coordinates of the floor and ceiling relief.

    Accepts integers or broadcastable NumPy arrays of world coordinates.
    """
    u, v = (x - FIRST) % TILE, (z - FIRST) % TILE
    dx = np.minimum(u, TILE - u)
    dz = np.minimum(v, TILE - v)
    r = 62 - np.maximum(dx, dz)
    return -51 + (21 * r) // 31, 308 - (24 * r + 30) // 31


def tile_kind(column: int, row: int) -> int:
    """Return one of nine interior, edge, or corner template indices."""
    ix = 0 if column == 0 else 2 if column == TILES - 1 else 1
    iz = 0 if row == 0 else 2 if row == TILES - 1 else 1
    return 3 * iz + ix


FLOOR, CEILING = surface_heights(
    FIRST + np.arange(TILE)[None, :], FIRST + np.arange(TILE)[:, None]
)
FLOOR = FLOOR - LOW
CEILING = CEILING - LOW
LOCAL_Z, LOCAL_X = np.indices((TILE, TILE))
