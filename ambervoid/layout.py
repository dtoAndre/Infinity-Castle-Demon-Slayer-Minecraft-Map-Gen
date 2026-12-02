"""Castle dimensions, module placement and chunk coverage."""

from dataclasses import dataclass

import numpy as np

from .geometry import CHUNK, HEIGHT, LOW, SIZE, TILE, TILES

WORLD_LIMIT = 29_999_984
LAYOUT_FILE = "ambervoid.json"


@dataclass(frozen=True)
class CastleLayout:
    width: int = SIZE
    depth: int = SIZE
    height: int = HEIGHT
    repeat_x: int = TILES
    repeat_z: int = TILES

    def __post_init__(self):
        if any(type(value) is not int for value in (self.width, self.depth, self.height,
                                                   self.repeat_x, self.repeat_z)):
            raise ValueError("Dimensions and repetitions must be integers")
        if not (3 <= self.width <= 2 * WORLD_LIMIT and 3 <= self.depth <= 2 * WORLD_LIMIT):
            raise ValueError(f"Width and depth must be between 3 and {2 * WORLD_LIMIT} blocks")
        if not 4 <= self.height <= HEIGHT:
            raise ValueError(f"Height must be between 4 and {HEIGHT} blocks")
        if not 1 <= self.repeat_x <= self.width or not 1 <= self.repeat_z <= self.depth:
            raise ValueError("Each repetition needs at least one block along its axis")

    @classmethod
    def from_options(cls, width=None, depth=None, height=None, repeat_x=None, repeat_z=None,
                     *, size=None, repeat=None):
        sides = {value for value in (size, width, depth) if value is not None}
        counts = {value for value in (repeat, repeat_x, repeat_z) if value is not None}
        if len(sides) > 1:
            raise ValueError("The X and Z sides must match. Use --size for both sides.")
        if len(counts) > 1:
            raise ValueError("The X and Z repetition counts must match. Use --repeat for both axes.")

        repeats = next(iter(counts), None)
        side = next(iter(sides), SIZE if repeats is None else TILE * repeats)
        if repeats is None:
            repeats = next(count for count in range(TILES, 0, -1) if side % count == 0)
        layout = cls(side, side, HEIGHT if height is None else height, repeats, repeats)
        layout.require_square()
        return layout

    def require_square(self) -> None:
        """Validate a new build while allowing older layouts to be read."""
        if self.width != self.depth:
            raise ValueError("The X and Z sides must match for a square castle")
        if self.repeat_x != self.repeat_z:
            raise ValueError("The X and Z repetition counts must match for a square module grid")
        if self.width % self.repeat_x:
            raise ValueError(f"Side length {self.width} must be divisible by {self.repeat_x} repeats")

    @property
    def first_x(self) -> int:
        return -(self.width // 2)

    @property
    def first_z(self) -> int:
        return -(self.depth // 2)

    @property
    def last_x(self) -> int:
        return self.first_x + self.width - 1

    @property
    def last_z(self) -> int:
        return self.first_z + self.depth - 1

    @property
    def spawn_y(self) -> int:
        platform = (190 * (self.height - 1) + (HEIGHT - 1) // 2) // (HEIGHT - 1)
        return LOW + min(platform, self.height - 4) + 1

    @property
    def chunk_bounds(self) -> tuple[int, int, int, int]:
        return self.first_x // CHUNK, self.last_x // CHUNK, self.first_z // CHUNK, self.last_z // CHUNK

    def covers_chunk(self, cx: int, cz: int) -> bool:
        first_x, last_x, first_z, last_z = self.chunk_bounds
        return first_x <= cx <= last_x and first_z <= cz <= last_z

    def regions(self):
        first_x, last_x, first_z, last_z = self.chunk_bounds
        for rz in range(first_z // 32, last_z // 32 + 1):
            for rx in range(first_x // 32, last_x // 32 + 1):
                yield rx, rz

    def chunks_in_region(self, rx: int, rz: int):
        first_x, last_x, first_z, last_z = self.chunk_bounds
        for cz in range(max(first_z, rz * 32), min(last_z, rz * 32 + 31) + 1):
            for cx in range(max(first_x, rx * 32), min(last_x, rx * 32 + 31) + 1):
                yield cx, cz

    def chunks(self):
        for rx, rz in self.regions():
            yield from self.chunks_in_region(rx, rz)


def sample_axis(positions: np.ndarray, first: int, size: int, repeats: int):
    """Sample source pixels in modules with edges at floor(i * size / repeats)."""
    relative = positions - first
    module = ((relative + 1) * repeats - 1) // size
    left = module * size // repeats
    span = (module + 1) * size // repeats - left - 1
    sample = ((relative - left) * (TILE - 1) + span // 2) // np.maximum(span, 1)
    sample = np.where(span == 0, TILE // 2, sample)
    if repeats == 1:
        # A single module uses both perimeter treatments.
        kind = np.where(sample < TILE // 2, 0, 2)
    else:
        kind = np.where(module == 0, 0, np.where(module == repeats - 1, 2, 1))
    return sample, kind


ORIGINAL_LAYOUT = CastleLayout()
