import io
import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np
from nbtlib import File, load

from ambervoid.geometry import CHUNK_ORDER, LOW, surface_heights
from ambervoid.layout import CastleLayout, ORIGINAL_LAYOUT, sample_axis
from ambervoid.model import CastleModel, compare_worlds, verify_world
from ambervoid.regions import BlockStates, WorldReader, decode_longs, encode_longs
from ambervoid.world import VERSIONS, chunk_encoder, generate


class GeometryTest(unittest.TestCase):
    def test_reference_heights_and_period(self):
        for x, z, expected in [(-375, -375, (-9, 260)), (-313, -313, (-51, 308)),
                               (-320, -340, (-47, 302))]:
            self.assertEqual(surface_heights(x, z), expected)
            self.assertEqual(surface_heights(x + 125, z - 125), expected)

    def test_anvil_packing_does_not_cross_word_boundaries(self):
        for bits in [4, 5, 9]:
            sequence = (np.arange(4096, dtype=np.uint64) * 3) % (1 << bits)
            np.testing.assert_array_equal(decode_longs(encode_longs(sequence, bits), bits, 4096),
                                          sequence)

    def test_invalid_anvil_data_has_a_clear_diagnostic(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            region = root / "region"
            region.mkdir()
            path = region / "r.0.0.mca"
            path.write_bytes(b"short")
            with WorldReader(root) as reader:
                with self.assertRaisesRegex(ValueError, "Truncated Anvil header"):
                    reader.chunk(0, 0)
            image = bytearray(3 * 4096)
            image[:4] = bytes([0, 0, 2, 1])
            struct.pack_into(">IB", image, 2 * 4096, 2, 2)
            image[2 * 4096 + 5] = 255
            path.write_bytes(image)
            with WorldReader(root) as reader:
                with self.assertRaisesRegex(ValueError, "Invalid compressed NBT"):
                    reader.chunk(0, 0)


class LayoutTest(unittest.TestCase):
    def test_defaults_and_repetition_only(self):
        self.assertEqual(CastleLayout.from_options(), ORIGINAL_LAYOUT)
        self.assertEqual(tuple(ORIGINAL_LAYOUT.chunks()), CHUNK_ORDER)
        self.assertEqual(CastleLayout.from_options(repeat=3), CastleLayout(375, 375, 384, 3, 3))
        self.assertEqual(CastleLayout.from_options(size=900), CastleLayout(900, 900, 384, 6, 6))
        self.assertEqual(CastleLayout.from_options(width=360, depth=360, repeat_x=6, repeat_z=6),
                         CastleLayout(360, 360, 384, 6, 6))

    def test_only_exact_square_footprints_and_modules_can_be_generated(self):
        for options, message in [
            (dict(width=900, depth=540), "sides must match"),
            (dict(repeat_x=8, repeat_z=4), "repetition counts must match"),
            (dict(size=900, width=540), "sides must match"),
            (dict(size=901, repeat=6), "divisible"),
        ]:
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, message):
                CastleLayout.from_options(**options)

    def test_uneven_tiles_and_single_module_perimeter(self):
        sample, kind = sample_axis(np.arange(-5, 5), -5, 10, 3)
        self.assertEqual(np.flatnonzero(sample == 0).tolist(), [0, 3, 6])
        self.assertEqual(np.flatnonzero(sample == 124).tolist(), [2, 5, 9])
        self.assertEqual(kind.tolist(), [0, 0, 0, 1, 1, 1, 2, 2, 2, 2])
        _, ends = sample_axis(np.arange(-2, 3), -2, 5, 1)
        self.assertEqual(ends.tolist(), [0, 0, 2, 2, 2])

    def test_unrepresentable_dimensions(self):
        for config in [(2, 30, 50, 1, 1), (12, 12, 385, 1, 1), (12, 12, 80, 14, 1)]:
            with self.assertRaises(ValueError):
                CastleLayout(*config)


class WorldTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = CastleModel.load()

    def test_original_shell_and_exterior_air(self):
        corner = self.model.chunk(-32, -32)
        self.assertFalse(corner[:, :12, :].any())
        self.assertFalse(corner[:, :, :12].any())
        self.assertTrue(np.all(corner[:, 12, 12] == self.model.shell))

    def test_central_platform(self):
        array = self.model.chunk(0, 0)
        self.assertEqual(self.model.states[array[126 + 64, 0, 0]][0], "minecraft:glass")
        self.assertEqual(self.model.states[array[127 + 64, 0, 0]][0], "minecraft:air")

    def test_chunk_serialization_in_both_versions_across_a_seam(self):
        for version, data_version in VERSIONS.items():
            encode = chunk_encoder(self.model, version)
            tag = encode(-24, -24)
            payload = io.BytesIO()
            tag.write(payload)
            reread = File.parse(io.BytesIO(payload.getvalue()))
            self.assertEqual(int(reread["DataVersion"]), data_version)
            states = BlockStates()
            ids = np.asarray([states.add(s) for s in self.model.states])
            np.testing.assert_array_equal(states.decode_chunk(reread),
                                          ids[self.model.chunk(-24, -24)])

    def test_resized_shell_platform_and_heightmaps(self):
        layout = CastleLayout(39, 39, 119, 3, 3)
        draw = self.model.renderer(layout)
        # Chunks partially intersecting the footprint contain exterior air.
        cx, cz = layout.first_x // 16, layout.first_z // 16
        corner = draw(cx, cz)
        world_x, world_z = layout.first_x % 16, layout.first_z % 16
        self.assertFalse(corner[:, :world_z].any())
        self.assertFalse(corner[:, :, :world_x].any())
        self.assertTrue(np.all(corner[:layout.height, world_z, world_x] == self.model.shell))
        self.assertFalse(corner[layout.height:].any())
        centre = draw(0, 0)
        deck = layout.spawn_y - LOW - 1
        self.assertEqual(self.model.states[centre[deck, 0, 0]][0], "minecraft:glass")
        self.assertFalse(centre[deck + 1:deck + 3, 0, 0].any())
        tag = chunk_encoder(self.model, "26.2", layout)(cx, cz)
        roof = decode_longs(tag["Heightmaps"]["WORLD_SURFACE"], 9, 256).reshape(16, 16)
        self.assertEqual(roof[world_z, world_x], 119)
        self.assertEqual(roof[world_z - 1, world_x], 0)

    def test_custom_layout_is_verified_from_save_and_zip(self):
        layout = CastleLayout(36, 36, 101, 3, 3)
        with TemporaryDirectory() as folder:
            root = Path(folder)
            out = root / "castle"
            generate(out, self.model, "1.21.1", lambda _: None, layout=layout)
            self.assertEqual(int(load(out / "level.dat")["Data"]["SpawnY"]), layout.spawn_y)
            with WorldReader(out) as reader:
                self.assertEqual(reader.layout, layout)
            archive = root / "castle.zip"
            with ZipFile(archive, "w") as bundle:
                for path in out.rglob("*"):
                    if path.is_file():
                        bundle.write(path, path.relative_to(root))
            self.assertEqual(verify_world(archive, self.model)[0], 0)
            self.assertEqual(compare_worlds(out, archive)["different_positions"], 0)

    def test_generate_rejects_non_square_before_creating_save(self):
        with TemporaryDirectory() as folder:
            for layout in (CastleLayout(30, 40, 100, 2, 2),
                           CastleLayout(30, 30, 100, 2, 3),
                           CastleLayout(31, 31, 100, 3, 3)):
                out = Path(folder) / "parent" / "castle"
                with self.subTest(layout=layout), self.assertRaises(ValueError):
                    generate(out, self.model, layout=layout)
                self.assertFalse(out.parent.exists())

    def test_minimum_layout_has_two_air_blocks_above_spawn_floor(self):
        layout = CastleLayout(3, 3, 4, 3, 3)
        centre = self.model.renderer(layout)(0, 0)
        self.assertEqual(centre[:, 0, 0][:4].tolist(),
                         [self.model.shell, 0, 0, self.model.shell])


if __name__ == "__main__":
    unittest.main()
