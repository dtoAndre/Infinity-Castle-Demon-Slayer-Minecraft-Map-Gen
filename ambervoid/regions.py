"""Read and write the Anvil chunk records used by both supported versions."""

from __future__ import annotations

import gzip
import io
import json
import re
import struct
import zlib
from collections import OrderedDict
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from nbtlib import File, LongArray

from .geometry import CHUNK, HEIGHT, LOW
from .layout import CastleLayout, LAYOUT_FILE, ORIGINAL_LAYOUT

SECTOR = 4096
ANVIL_NAME = re.compile(r"r\.-?\d+\.-?\d+\.mca")
DECOMPRESS = {1: gzip.decompress, 2: zlib.decompress, 3: bytes}


def encode_longs(values: np.ndarray, bits: int) -> LongArray:
    """Pack values into words without letting a value cross a word boundary."""
    per_word = 64 // bits
    flat = np.asarray(values, dtype=np.uint64).ravel()
    padded = np.zeros((-len(flat)) % per_word + len(flat), dtype=np.uint64)
    padded[:len(flat)] = flat
    shifts = np.arange(per_word, dtype=np.uint64) * bits
    words = np.bitwise_or.reduce(padded.reshape(-1, per_word) << shifts, axis=1)
    return LongArray(words.view(np.int64))


def decode_longs(words, bits: int, length: int) -> np.ndarray:
    per_word = 64 // bits
    packed = np.asarray(words, dtype=np.int64).view(np.uint64)
    shifts = np.arange(per_word, dtype=np.uint64) * bits
    return ((packed[:, None] >> shifts) & ((1 << bits) - 1)).ravel()[:length]


def key_for(state) -> tuple[str, tuple[tuple[str, str], ...]]:
    name = str(state["Name"])
    if name == "minecraft:iron_chain":
        name = "minecraft:chain"
    return name, tuple(sorted((str(k), str(v)) for k, v in state.get("Properties", {}).items()))


class BlockStates:
    """Intern states by name and properties for exact comparisons across versions."""

    def __init__(self) -> None:
        self.states: list[tuple[str, tuple[tuple[str, str], ...]]] = []
        self._indices: dict[tuple[str, tuple[tuple[str, str], ...]], int] = {}
        self.add(("minecraft:air", ()))

    def add(self, state) -> int:
        if state not in self._indices:
            self._indices[state] = len(self.states)
            self.states.append(state)
        return self._indices[state]

    def read_section(self, section) -> np.ndarray:
        palette = np.array([self.add(key_for(s)) for s in section["palette"]], dtype=np.uint16)
        if len(palette) == 1:
            return np.full((16, 16, 16), palette[0], dtype=np.uint16)
        bits = max(4, (len(palette) - 1).bit_length())
        return palette[decode_longs(section["data"], bits, 4096)].reshape(16, 16, 16)

    def decode_chunk(self, tag: File) -> np.ndarray:
        out = np.zeros((HEIGHT, CHUNK, CHUNK), dtype=np.uint16)
        for sec in tag["sections"]:
            offset = int(sec["Y"]) * CHUNK - LOW
            if 0 <= offset < HEIGHT and "block_states" in sec:
                out[offset:offset + CHUNK] = self.read_section(sec["block_states"])
        return out


class WorldReader:
    """Read region bytes from a save directory or a ZIP containing that save."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.archive = None if self.path.is_dir() else ZipFile(self.path)
        self._cache: OrderedDict[tuple[int, int], bytes] = OrderedDict()
        self.layout = ORIGINAL_LAYOUT
        if self.archive:
            entries = []
            for name in self.archive.namelist():
                parts = name.split("/")
                if len(parts) < 2 or parts[-2] != "region" or not ANVIL_NAME.fullmatch(parts[-1]):
                    continue
                parent = "/".join(parts[:-1])
                if parent.endswith("dimensions/minecraft/overworld/region") or not any(
                    part in {"DIM-1", "DIM1", "dimensions"} for part in parts[:-2]
                ):
                    entries.append(name)
            parents = {entry.rsplit("/", 1)[0] for entry in entries}
            if len(parents) != 1:
                self.archive.close()
                raise ValueError(f"{path} must contain exactly one Overworld region directory")
            self._files = {Path(entry).name: entry for entry in entries}
            parent = next(iter(parents))
            root = parent.removesuffix("dimensions/minecraft/overworld/region").removesuffix("region")
            try:
                layout_bytes = self.archive.read(root + LAYOUT_FILE)
            except KeyError:
                layout_bytes = None
            try:
                if layout_bytes is not None:
                    self.layout = CastleLayout(**json.loads(layout_bytes))
            except (TypeError, ValueError):
                self.archive.close()
                raise ValueError(f"Invalid {LAYOUT_FILE} in {path}") from None
        else:
            modern = self.path / "dimensions" / "minecraft" / "overworld" / "region"
            self._region_path = modern if modern.is_dir() else self.path / "region"
            if not self._region_path.is_dir():
                raise ValueError(f"{path} has no Overworld region directory")
            sidecar = self.path / LAYOUT_FILE
            if sidecar.exists():
                try:
                    self.layout = CastleLayout(**json.loads(sidecar.read_text(encoding="utf-8")))
                except (TypeError, ValueError):
                    raise ValueError(f"Invalid {LAYOUT_FILE} in {path}") from None

    def __enter__(self) -> WorldReader:
        return self

    def __exit__(self, *_exc) -> None:
        if self.archive:
            self.archive.close()

    def _region(self, rx: int, rz: int) -> bytes:
        key = rx, rz
        if key not in self._cache:
            name = f"r.{rx}.{rz}.mca"
            if self.archive:
                if name not in self._files:
                    raise ValueError(f"Missing region {name} in {self.path}")
                self._cache[key] = self.archive.read(self._files[name])
            else:
                self._cache[key] = (self._region_path / name).read_bytes()
            if len(self._cache) > 4:
                self._cache.popitem(last=False)
        self._cache.move_to_end(key)
        return self._cache[key]

    def chunk(self, cx: int, cz: int) -> File:
        rx, rz = cx // 32, cz // 32
        data = self._region(rx, rz)
        if len(data) < 2 * SECTOR:
            raise ValueError(f"Truncated Anvil header in r.{rx}.{rz}.mca of {self.path}")
        location = 4 * ((cz % 32) * 32 + cx % 32)
        offset = int.from_bytes(data[location:location + 3], "big") * SECTOR
        sectors = data[location + 3]
        if offset < 2 * SECTOR or not sectors or offset + sectors * SECTOR > len(data):
            raise ValueError(f"Invalid or missing chunk ({cx}, {cz}) in {self.path}")
        length, compression = struct.unpack_from(">IB", data, offset)
        if length < 1 or length + 4 > sectors * SECTOR or compression not in DECOMPRESS:
            raise ValueError(f"Unsupported or invalid record for chunk ({cx}, {cz})")
        try:
            raw = DECOMPRESS[compression](data[offset + 5:offset + 4 + length])
            tag = File.parse(io.BytesIO(raw))
        except (EOFError, OSError, ValueError, struct.error, zlib.error) as exc:
            raise ValueError(f"Invalid compressed NBT for chunk ({cx}, {cz}) in {self.path}") from exc
        if (int(tag["xPos"]), int(tag["zPos"])) != (cx, cz):
            raise ValueError(f"Unexpected chunk coordinates in record ({cx}, {cz})")
        return tag


class RegionWriter:
    """Append compressed chunks and write their location table upon closing."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.header = bytearray(2 * SECTOR)

    def __enter__(self) -> RegionWriter:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.out = self.path.open("wb")
        self.out.write(self.header)
        return self

    def __exit__(self, exc, *_rest) -> None:
        try:
            if exc is None:
                self.out.seek(0)
                self.out.write(self.header)
        finally:
            self.out.close()

    def add(self, cx: int, cz: int, tag: File) -> None:
        raw = io.BytesIO()
        tag.write(raw)
        compressed = zlib.compress(raw.getvalue(), level=4)
        data = struct.pack(">IB", len(compressed) + 1, 2) + compressed
        sectors = (len(data) + SECTOR - 1) // SECTOR
        if sectors > 255:
            raise ValueError(f"Chunk ({cx}, {cz}) exceeds the Anvil sector limit")
        location = 4 * ((cz % 32) * 32 + cx % 32)
        offset = self.out.tell() // SECTOR
        self.header[location:location + 4] = offset.to_bytes(3, "big") + bytes((sectors,))
        self.out.write(data)
        self.out.write(bytes(sectors * SECTOR - len(data)))
