"""Reconstruct the original from periodic templates and sparse details."""

from __future__ import annotations

import hashlib
import json
from itertools import chain
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from .geometry import (
    CEILING, CHUNK, CHUNK_ORDER, FIRST, FLOOR, HEIGHT, LOCAL_X, LOCAL_Z,
    LOW, SIZE, TILE, TILES, tile_kind,
)
from .layout import CastleLayout, ORIGINAL_LAYOUT, sample_axis
from .regions import BlockStates, WorldReader

DATA = Path(__file__).with_name("data")
DEFAULT_MODEL = DATA / "original.npz"


class CastleModel:
    def __init__(self, states, shell, body, surfaces, coords, values) -> None:
        self.states = states
        self.shell = int(shell)
        self.body = body
        self.surfaces = surfaces
        self.coords = coords
        self.values = values
        self._patches = {}
        if body.shape != (9, HEIGHT, TILE, TILE) or surfaces.shape != (9, 2, TILE, TILE):
            raise ValueError("Unexpected Amber Void template dimensions")
        if coords.shape != (len(values), 3):
            raise ValueError("Invalid exceptional block coordinates")
        if not states or states[0] != ("minecraft:air", ()) or len(states) > 256:
            raise ValueError("Palette must contain air at index zero and at most 256 states")
        if not 0 <= self.shell < len(states) or any(
            array.size and int(array.max()) >= len(states) for array in (body, surfaces, values)
        ):
            raise ValueError("Model refers to a block state outside its palette")
        if np.any(coords < 0) or np.any(coords >= [HEIGHT, SIZE, SIZE]):
            raise ValueError("Exceptional block coordinates lie outside the castle")
        if len(coords):
            # Stored coordinates are offsets from the low corner in Y, Z, X order.
            cx = (coords[:, 2] + FIRST) // CHUNK
            cz = (coords[:, 1] + FIRST) // CHUNK
            for x, z in sorted(set(zip(cx, cz))):
                select = (cx == x) & (cz == z)
                y, pz, px = coords[select].T
                self._patches[int(x), int(z)] = (
                    y, (pz + FIRST) % CHUNK, (px + FIRST) % CHUNK, values[select]
                )

    @classmethod
    def load(cls, path: Path = DEFAULT_MODEL) -> CastleModel:
        with np.load(path, allow_pickle=False) as data:
            states = [(n, tuple(map(tuple, p))) for n, p in json.loads(str(data["palette"]))]
            return cls(states, data["shell"], data["body"], data["surfaces"],
                       data["coords"], data["values"])

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".ambervoid-model-", dir=path.parent) as temp:
            bundle = Path(temp) / "model.npz"
            np.savez_compressed(bundle, palette=json.dumps(self.states), shell=self.shell,
                                body=self.body, surfaces=self.surfaces, coords=self.coords,
                                values=self.values)
            bundle.replace(path)

    def tiles_at(self, x: int, z: int, width: int, depth: int) -> np.ndarray:
        """Draw the requested X/Z window, including exterior air if requested."""
        blocks = np.zeros((HEIGHT, depth, width), dtype=np.uint8)
        x0, x1 = max(x, FIRST), min(x + width, FIRST + SIZE)
        z0, z1 = max(z, FIRST), min(z + depth, FIRST + SIZE)
        if x0 >= x1 or z0 >= z1:
            return blocks
        for row in range((z0 - FIRST) // TILE, (z1 - 1 - FIRST) // TILE + 1):
            tz = FIRST + row * TILE
            a, b = max(tz, z0), min(tz + TILE, z1)
            for column in range((x0 - FIRST) // TILE, (x1 - 1 - FIRST) // TILE + 1):
                tx = FIRST + column * TILE
                c, d = max(tx, x0), min(tx + TILE, x1)
                tile = tile_kind(column, row)
                zs, xs = slice(a - tz, b - tz), slice(c - tx, d - tx)
                target = blocks[:, a - z:b - z, c - x:d - x]
                target[:] = self.body[tile, :, zs, xs]
                zz, xx = np.indices((b - a, d - c))
                target[FLOOR[zs, xs], zz, xx] = self.surfaces[tile, 0, zs, xs]
                target[CEILING[zs, xs], zz, xx] = self.surfaces[tile, 1, zs, xs]
        area = blocks[:, z0 - z:z1 - z, x0 - x:x1 - x]
        area[[0, -1]] = self.shell
        if x0 == FIRST:
            area[:, :, 0] = self.shell
        if x1 == FIRST + SIZE:
            area[:, :, -1] = self.shell
        if z0 == FIRST:
            area[:, 0, :] = self.shell
        if z1 == FIRST + SIZE:
            area[:, -1, :] = self.shell
        return blocks

    def chunk(self, cx: int, cz: int) -> np.ndarray:
        blocks = self.tiles_at(cx * CHUNK, cz * CHUNK, CHUNK, CHUNK)
        if (cx, cz) in self._patches:
            y, z, x, values = self._patches[cx, cz]
            blocks[y, z, x] = values
        return blocks

    def _detail_planes(self):
        for level in np.unique(self.coords[:, 0]):
            mask = self.coords[:, 0] == level
            z, x = self.coords[mask, 1:].T
            first_x, first_z = int(x.min()), int(z.min())
            plane = np.full((int(z.max()) - first_z + 1, int(x.max()) - first_x + 1),
                            256, dtype=np.uint16)
            plane[z - first_z, x - first_x] = self.values[mask]
            yield int(level), first_x, first_z, plane

    def renderer(self, layout: CastleLayout = ORIGINAL_LAYOUT):
        """Create a chunk renderer with the selected module grid and dimensions."""
        if layout == ORIGINAL_LAYOUT:
            return self.chunk

        height = layout.height
        old_y = np.arange(HEIGHT)
        target_y = (old_y * (height - 1) + (HEIGHT - 1) // 2) // (HEIGHT - 1)
        vertical_error = np.abs(old_y * (height - 1) - target_y * (HEIGHT - 1))
        priority = ((HEIGHT - vertical_error).astype(np.uint32) << 8)[:, None, None]
        deck = layout.spawn_y - LOW - 1
        details = tuple(self._detail_planes())
        glass = next((i for i, state in enumerate(self.states) if state[0] == "minecraft:glass"),
                     self.shell)

        def details_axis(points, span):
            # Centre the original observation platform on world X=Z=0.
            return SIZE // 2 + np.sign(points) * ((np.abs(points) * SIZE + span // 2) // span)

        def draw(cx: int, cz: int) -> np.ndarray:
            out = np.zeros((HEIGHT, CHUNK, CHUNK), dtype=np.uint8)
            chunk_x, chunk_z = cx * CHUNK, cz * CHUNK
            x = np.arange(max(layout.first_x, chunk_x), min(layout.last_x + 1, chunk_x + CHUNK))
            z = np.arange(max(layout.first_z, chunk_z), min(layout.last_z + 1, chunk_z + CHUNK))
            if not len(x) or not len(z):
                return out
            target = out[:height, z[0] - chunk_z:z[-1] - chunk_z + 1,
                         x[0] - chunk_x:x[-1] - chunk_x + 1]
            sx, kx = sample_axis(x, layout.first_x, layout.width, layout.repeat_x)
            sz, kz = sample_axis(z, layout.first_z, layout.depth, layout.repeat_z)
            kind = 3 * kz[:, None] + kx[None, :]
            px, pz = sx[None, :], sz[:, None]
            body = self.body[kind[None, :, :], old_y[:, None, None], pz, px]
            if height == HEIGHT:
                target[:] = body
            else:
                # Keep thin occupied layers when vertical resampling merges them.
                merged = np.zeros(target.shape, dtype=np.uint32)
                np.maximum.at(merged, target_y, np.where(body, priority | body, 0))
                target[:] = merged & 255
            zz, xx = np.indices(kind.shape)
            target[target_y[FLOOR[pz, px]], zz, xx] = self.surfaces[kind, 0, pz, px]
            target[target_y[CEILING[pz, px]], zz, xx] = self.surfaces[kind, 1, pz, px]

            if details:
                ox, oz = details_axis(x, layout.width), details_axis(z, layout.depth)
                for level, first_x, first_z, plane in details:
                    y = deck + level - 190
                    if not 0 <= y < height:
                        continue
                    a, b = ox - first_x, oz - first_z
                    inside_x = (0 <= a) & (a < plane.shape[1])
                    inside_z = (0 <= b) & (b < plane.shape[0])
                    values = plane[np.ix_(b.clip(0, plane.shape[0] - 1),
                                          a.clip(0, plane.shape[1] - 1))]
                    mask = inside_z[:, None] & inside_x[None, :] & (values != 256)
                    target[y, mask] = values[mask]

            # Reserve a supported, clear two-block space at the observation point.
            centre = (np.abs(z[:, None]) <= 1) & (np.abs(x[None, :]) <= 1)
            target[deck, centre & (target[deck] == 0)] = glass
            target[deck + 1:deck + 3, centre] = 0
            target[[0, -1]] = self.shell
            target[:, :, (x == layout.first_x) | (x == layout.last_x)] = self.shell
            target[:, (z == layout.first_z) | (z == layout.last_z), :] = self.shell
            return out

        return draw

    def summary(self, layout: CastleLayout = ORIGINAL_LAYOUT) -> dict:
        def module_range(size, repeats):
            return [size // repeats, (size + repeats - 1) // repeats]

        return {
            "bounds": {"x": [layout.first_x, layout.last_x],
                       "y": [LOW, LOW + layout.height - 1],
                       "z": [layout.first_z, layout.last_z]},
            "tile_size": TILE,
            "grid": [layout.repeat_x, layout.repeat_z],
            "module_width_blocks": module_range(layout.width, layout.repeat_x),
            "module_depth_blocks": module_range(layout.depth, layout.repeat_z),
            "spawn": [0.5, layout.spawn_y, 0.5],
            "templates": len(self.body),
            "exceptional_positions": len(self.values),
            "block_states": len(self.states),
        }


def extract_model(reference: Path) -> CastleModel:
    """Compile the supplied original save into the compact, reproducible model."""
    states = BlockStates()
    volume = np.zeros((HEIGHT, SIZE, SIZE), dtype=np.uint8)
    with WorldReader(reference) as reader:
        if reader.layout != ORIGINAL_LAYOUT:
            raise ValueError("Model extraction expects the original 1000 × 1000, 8 × 8 layout")
        for cx, cz in CHUNK_ORDER:
            x, z = cx * CHUNK - FIRST, cz * CHUNK - FIRST
            a, b = max(0, z), min(SIZE, z + CHUNK)
            c, d = max(0, x), min(SIZE, x + CHUNK)
            blocks = states.decode_chunk(reader.chunk(cx, cz))
            if len(states.states) > 256:
                raise ValueError("The reference has more than 256 different block states")
            inner = blocks[:, a - z:b - z, c - x:d - x]
            if np.count_nonzero(blocks) != np.count_nonzero(inner):
                raise ValueError("The original reference must have air outside the 1000 × 1000 plan")
            volume[:, a:b, c:d] = inner
    shell = states.add(("minecraft:black_concrete", ()))
    faces = [volume[0], volume[-1], volume[:, 0], volume[:, -1],
             volume[:, :, 0], volume[:, :, -1]]
    if any(not np.all(face == shell) for face in faces):
        raise ValueError("Reference has a different enclosure from the supplied Amber Void")

    body = np.empty((9, HEIGHT, TILE, TILE), dtype=np.uint8)
    surfaces = np.empty((9, 2, TILE, TILE), dtype=np.uint8)
    anchors = (0, 1, TILES - 1)
    for row in anchors:
        for column in anchors:
            kind = tile_kind(column, row)
            z, x = row * TILE, column * TILE
            tile = volume[:, z:z + TILE, x:x + TILE].copy()
            surfaces[kind, 0] = tile[FLOOR, LOCAL_Z, LOCAL_X]
            surfaces[kind, 1] = tile[CEILING, LOCAL_Z, LOCAL_X]
            tile[FLOOR, LOCAL_Z, LOCAL_X] = 0
            tile[CEILING, LOCAL_Z, LOCAL_X] = 0
            tile[[0, -1]] = 0
            if row == 0:
                tile[:, 0, :] = 0
            if row == TILES - 1:
                tile[:, -1, :] = 0
            if column == 0:
                tile[:, :, 0] = 0
            if column == TILES - 1:
                tile[:, :, -1] = 0
            body[kind] = tile

    coords, vals = [], []
    base = CastleModel(states.states, shell, body, surfaces, np.empty((0, 3), np.int16),
                       np.empty(0, np.uint8))
    for row in range(TILES):
        for column in range(TILES):
            z, x = row * TILE, column * TILE
            actual = volume[:, z:z + TILE, x:x + TILE]
            generated = base.tiles_at(x + FIRST, z + FIRST, TILE, TILE)
            yy, zz, xx = np.where(actual != generated)
            coords.extend(zip(yy, zz + z, xx + x))
            vals.extend(actual[yy, zz, xx])
    return CastleModel(states.states, shell, body, surfaces,
                       np.asarray(coords, dtype=np.int16).reshape(-1, 3),
                       np.asarray(vals, dtype=np.uint8))


def verify_world(path: Path, model: CastleModel) -> tuple[int, str]:
    """Compare every voxel in the saved layout with the model."""
    states = BlockStates()
    ids = np.asarray([states.add(state) for state in model.states], dtype=np.uint16)
    changed = 0
    digest = hashlib.sha256()
    with WorldReader(path) as reader:
        draw = model.renderer(reader.layout)
        for cx, cz in reader.layout.chunks():
            actual = states.decode_chunk(reader.chunk(cx, cz))
            expected = ids[draw(cx, cz)]
            changed += int(np.count_nonzero(actual != expected))
            digest.update(actual.astype("<u2", copy=False).tobytes())
    return changed, digest.hexdigest()


def compare_worlds(first: Path, second: Path) -> dict:
    """Compare both saved layouts, treating positions outside each as air."""
    states = BlockStates()
    changed = examined = 0
    examples = []
    air = np.zeros((HEIGHT, CHUNK, CHUNK), dtype=np.uint16)
    with WorldReader(first) as A, WorldReader(second) as B:
        extra = (coord for coord in B.layout.chunks() if not A.layout.covers_chunk(*coord))
        for cx, cz in chain(A.layout.chunks(), extra):
            a = states.decode_chunk(A.chunk(cx, cz)) if A.layout.covers_chunk(cx, cz) else air
            b = states.decode_chunk(B.chunk(cx, cz)) if B.layout.covers_chunk(cx, cz) else air
            examined += a.size
            mask = a != b
            changed += int(np.count_nonzero(mask))
            if np.any(mask) and len(examples) < 12:
                for y, z, x in np.argwhere(mask)[:12 - len(examples)]:
                    examples.append({"pos": [int(cx * CHUNK + x), int(y + LOW), int(cz * CHUNK + z)],
                                     "first": states.states[a[y, z, x]],
                                     "second": states.states[b[y, z, x]]})
    return {"positions_checked": examined, "different_positions": changed, "examples": examples}
