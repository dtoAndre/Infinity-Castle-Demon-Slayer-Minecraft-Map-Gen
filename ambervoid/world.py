"""Write a complete vanilla save in the selected Minecraft Java format."""

from __future__ import annotations

import json
import shutil
import time
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Callable

import numpy as np
from nbtlib import Byte, Compound, Double, File, Float, Int, IntArray, List, Long, Short, String

from .geometry import CHUNK, HEIGHT, LOW
from .layout import CastleLayout, LAYOUT_FILE, ORIGINAL_LAYOUT
from .model import DATA, CastleModel
from .regions import RegionWriter, encode_longs

VERSIONS = {"1.21.1": 3955, "26.2": 4903}
TITLE = "Infinity Castle - Amber Void"
SEED = 4837281


def settings(version: str) -> Compound:
    return Compound({
        "seed": Long(SEED),
        "generate_structures" if version == "26.2" else "generate_features": Byte(0),
        "bonus_chest": Byte(0),
        "dimensions": Compound({
            "minecraft:overworld": Compound({
                "type": String("minecraft:overworld"),
                "generator": Compound({
                    "type": String("minecraft:flat"),
                    "settings": Compound({
                        "biome": String("minecraft:the_void"),
                        "features": Byte(0),
                        "lakes": Byte(0),
                        "layers": List[Compound]([Compound({
                            "block": String("minecraft:air"), "height": Int(1),
                        })]),
                        "structure_overrides": List[String](),
                    }),
                }),
            }),
            "minecraft:the_nether": _noise_dimension("the_nether", "nether", "multi_noise"),
            "minecraft:the_end": _noise_dimension("the_end", "end", "the_end"),
        }),
    })


def _noise_dimension(dimension: str, noise: str, biome: str) -> Compound:
    source = Compound({"type": String(f"minecraft:{biome}")})
    if biome == "multi_noise":
        source["preset"] = String("minecraft:nether")
    return Compound({
        "type": String(f"minecraft:{dimension}"),
        "generator": Compound({
            "type": String("minecraft:noise"),
            "settings": String(f"minecraft:{noise}"),
            "biome_source": source,
        }),
    })


def _player(spawn_y: int) -> Compound:
    active = ("invulnerable", "mayfly", "instabuild", "mayBuild")
    return Compound({
        "Pos": List[Double]([0.5, float(spawn_y), 0.5]),
        "Motion": List[Double]([0.0, 0.0, 0.0]),
        "Rotation": List[Float]([135.0, -30.0]),
        "Dimension": String("minecraft:overworld"),
        "playerGameType": Int(1),
        "previousPlayerGameType": Int(1),
        "Health": Float(20),
        "foodLevel": Int(20),
        "Air": Short(300),
        "OnGround": Byte(1),
        "Inventory": List[Compound](),
        "abilities": Compound({
            **{name: Byte(1) for name in active},
            "flying": Byte(0),
            "flySpeed": Float(0.05),
            "walkSpeed": Float(0.1),
        }),
    })


def _save_nbt(path: Path, tag) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    File(tag, gzipped=True).save(path)


def write_world_metadata(
    folder: Path, version: str, layout: CastleLayout = ORIGINAL_LAYOUT,
) -> None:
    data_version = VERSIONS[version]
    level = Compound({
        "LevelName": String(TITLE),
        "DataVersion": Int(data_version),
        "Version": Compound({
            "Id": Int(data_version), "Name": String(version), "Series": String("main"),
            "Snapshot": Byte(0),
        }),
        "version": Int(19133),
        "LastPlayed": Long(int(time.time() * 1000)),
        "GameType": Int(1),
        "allowCommands": Byte(1),
        "initialized": Byte(1),
        "Time": Long(18000),
        "DataPacks": Compound({"Enabled": List[String](["vanilla"]), "Disabled": List[String]()}),
    })
    player = _player(layout.spawn_y)
    if version == "1.21.1":
        rules = {
            "doDaylightCycle": "false", "doMobSpawning": "false", "doWeatherCycle": "false",
            "doFireTick": "false", "doInsomnia": "false", "keepInventory": "true", "spawnRadius": "0",
        }
        level.update({
            "WorldGenSettings": settings(version),
            "Player": player,
            "SpawnX": Int(0), "SpawnY": Int(layout.spawn_y), "SpawnZ": Int(0), "SpawnAngle": Float(135),
            "Difficulty": Byte(0), "hardcore": Byte(0), "DifficultyLocked": Byte(0),
            "DayTime": Long(18000), "raining": Byte(0), "thundering": Byte(0),
            "GameRules": Compound({k: String(v) for k, v in rules.items()}),
            "DragonFight": Compound({
                "NeedsStateScanning": Byte(1), "DragonKilled": Byte(0), "PreviouslyKilled": Byte(0),
            }),
        })
    else:
        level.update({
            "difficulty_settings": Compound({
                "difficulty": String("peaceful"), "hardcore": Byte(0), "locked": Byte(0),
            }),
            "spawn": Compound({
                "pos": IntArray([0, layout.spawn_y, 0]), "yaw": Float(135), "pitch": Float(-30),
                "dimension": String("minecraft:overworld"),
            }),
            "singleplayer_uuid": IntArray([0, 0, 0, 0]),
            "WasModded": Byte(0),
            "ServerBrands": List[String](["vanilla"]),
        })
        player["DataVersion"] = Int(data_version)
        player["equipment"] = Compound()
        _save_nbt(folder / "players/data/00000000-0000-0000-0000-000000000000.dat", player)
        overlays = {
            "world_gen_settings": settings(version),
            "game_rules": Compound({
                "minecraft:advance_time": Byte(0), "minecraft:spawn_mobs": Byte(0),
                "minecraft:advance_weather": Byte(0), "minecraft:spawn_phantoms": Byte(0),
                "minecraft:keep_inventory": Byte(1), "minecraft:respawn_radius": Int(0),
                "minecraft:fire_spread_radius_around_player": Int(0),
            }),
            "world_clocks": Compound({
                "minecraft:overworld": Compound({"total_ticks": Long(18000), "paused": Byte(0)}),
            }),
        }
        for name, tag in overlays.items():
            _save_nbt(folder / f"data/minecraft/{name}.dat", {
                "data": tag, "DataVersion": Int(data_version),
            })
    _save_nbt(folder / "level.dat", {"Data": level})
    (folder / LAYOUT_FILE).write_text(json.dumps(asdict(layout), indent=2) + "\n",
                                      encoding="utf-8")


def _palette(model: CastleModel, version: str) -> list[Compound]:
    result = []
    for name, props in model.states:
        if name == "minecraft:chain" and version == "26.2":
            name = "minecraft:iron_chain"
        entry = Compound({"Name": String(name)})
        if props:
            entry["Properties"] = Compound({key: String(value) for key, value in props})
        result.append(entry)
    return result


def chunk_encoder(model: CastleModel, version: str, layout: CastleLayout = ORIGINAL_LAYOUT):
    """Compile section and heightmap encoders for this world's palette."""
    states = _palette(model, version)
    draw = model.renderer(layout)
    biome = Compound({"palette": List[String](["minecraft:the_void"])})

    @lru_cache(maxsize=1024)
    def block_states(raw: bytes) -> Compound:
        array = np.frombuffer(raw, dtype=np.uint8)
        indices, inverse = np.unique(array, return_inverse=True)
        tag = Compound({"palette": List[Compound]([states[int(i)] for i in indices])})
        if len(indices) > 1:
            tag["data"] = encode_longs(inverse, max(4, (len(indices) - 1).bit_length()))
        return tag

    def encode(cx: int, cz: int) -> File:
        arr = draw(cx, cz)
        sections = List[Compound]([
            Compound({"Y": Byte((LOW + i) // CHUNK),
                      "block_states": block_states(arr[i:i + CHUNK].tobytes()), "biomes": biome})
            for i in range(0, HEIGHT, CHUNK)
        ])
        x = cx * CHUNK + np.arange(CHUNK)
        z = cz * CHUNK + np.arange(CHUNK)
        within_x = (layout.first_x <= x) & (x <= layout.last_x)
        within_z = (layout.first_z <= z) & (z <= layout.last_z)
        roof = (within_z[:, None] & within_x[None, :]) * layout.height
        height = encode_longs(roof, 9)
        return File({
            "DataVersion": Int(VERSIONS[version]),
            "xPos": Int(cx), "zPos": Int(cz), "yPos": Int(LOW // CHUNK),
            "Status": String("minecraft:full"),
            "LastUpdate": Long(0), "InhabitedTime": Long(0),
            "isLightOn": Byte(0), "sections": sections,
            "block_entities": List[Compound](), "block_ticks": List[Compound](),
            "fluid_ticks": List[Compound](),
            "PostProcessing": List[List[Short]]([List[Short]() for _ in range(HEIGHT // CHUNK)]),
            "Heightmaps": Compound({key: height for key in
                                    ("WORLD_SURFACE", "OCEAN_FLOOR", "MOTION_BLOCKING",
                                     "MOTION_BLOCKING_NO_LEAVES")}),
            "structures": Compound({"starts": Compound(), "References": Compound()}),
        })

    return encode


def generate(
    output: Path, model: CastleModel, version: str = "26.2",
    progress: Callable[[str], None] = print,
    *, layout: CastleLayout = ORIGINAL_LAYOUT,
) -> None:
    layout.require_square()
    output = output.expanduser().absolute()
    if output.exists():
        raise FileExistsError(f"Destination already exists: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    encode = chunk_encoder(model, version, layout)
    with TemporaryDirectory(prefix=".ambervoid-", dir=output.parent) as temp:
        save = Path(temp) / "world"
        save.mkdir()
        write_world_metadata(save, version, layout)
        region = save / ("dimensions/minecraft/overworld/region" if version == "26.2" else "region")
        for rx, rz in layout.regions():
            name = f"r.{rx}.{rz}.mca"
            count = 0
            with RegionWriter(region / name) as writer:
                for cx, cz in layout.chunks_in_region(rx, rz):
                    writer.add(cx, cz, encode(cx, cz))
                    count += 1
            progress(f"{name} · {count} chunks")
        if (DATA / "icon.png").is_file():
            shutil.copyfile(DATA / "icon.png", save / "icon.png")
        save.rename(output)
