# Infinity Castle Generator

Infinity Castle repeats a 125-block pattern in two directions. The Amber Void generator uses integer geometry to lay out the glass pyramids, then restores the original materials, lighting, and platforms from a compact set of templates. The default **8 × 8** grid reproduces the reference map block for block.

![The Amber Void's glass pyramids, rendered from the original map](docs/piramides.jpg)
![Aerial view using shaders](docs/scene.png)


## Generate a world

Run these commands from the project directory using Python 3.10 or later.

```bash
python -m pip install .
python -m ambervoid generate "out/Infinity Castle - Amber Void" --verify
```

The default target is **Minecraft Java 26.2**. Add `--minecraft 1.21.1` for Java 1.21.1. Copy the generated folder containing `level.dat` into Minecraft's `saves` directory. On Windows, that is usually `%APPDATA%\.minecraft\saves`. Use a new output directory for each build.

The world starts in Creative with peaceful settings. The command prints the observation point. In the default world, it is `0.5 127 0.5`.

### Change the scale

```bash
python -m ambervoid generate "out/Square Amber Void" --size 900 --repeat 6 --height 256 --verify
```

| Option | Meaning | Default |
|---|---|---|
| `--size` | Side length in blocks along both X and Z | 1,000 |
| `--repeat` | Number of modules along each side | 8 |
| `--height` | Number of vertical blocks from Y = −64 | 384 |

The example makes a 900 × 900 footprint with a 6 × 6 grid of 150 × 150 modules. The side length must be divisible by the repetition count. With just `--repeat`, the generator uses 125 blocks per module. With just `--size`, it chooses the largest divisor up to eight. Side lengths start at three blocks and follow Minecraft's horizontal bounds. Heights range from 4 to 384 blocks.

The legacy `--width`, `--depth`, `--repeat-x`, and `--repeat-z` flags accept square layouts. Earlier rectangular saves remain readable by `inspect` and `compare`.

## The mathematics

### 1. Wrap the plane into a repeating tile

In the original, X and Z run from −500 to 499. Taking the remainder locates the position within its 125 × 125 tile.

```text
u = (x + 500) mod 125         v = (z + 500) mod 125
dx = min(u, 125 - u)          dz = min(v, 125 - v)
q = max(dx, dz)               r = 62 - q
```

The minimum measures the distance to the nearest grid line along each axis. Taking the maximum gives the **Chebyshev distance** to the nearest grid intersection. Positions with the same Chebyshev distance trace a square. Subtracting that distance from 62 gives a relief value that peaks at the intersections and drops toward the middle of the tiles.

### 2. Turn square contours into glass pyramids

[geometry.py](ambervoid/geometry.py) uses the relief to calculate the two block heights.

```text
floor_y   = -51 + floor(21 * r / 31)
ceiling_y = 308 -  ceil(24 * r / 31)
```

As the relief increases, the floor rises and the ceiling descends. Their different slopes give the two surfaces different profiles. The floor and ceiling operations quantise those slopes into Minecraft blocks.

| X, Z | Relief `r` | Floor Y | Ceiling Y |
|---|---:|---:|---:|
| −375, −375 | 62 | −9 | 260 |
| −320, −340 | 7 | −47 | 302 |
| −313, −313 | 0 | −51 | 308 |

The vertical separation between the two calculated surfaces ranges from 269 to 359 blocks. The black-concrete enclosure spans Y = −64 through 319, outside the relief.

### 3. Resize the tiles and restore the details

For a square with side length `S` and `N` modules per side, each module has side length `M = S / N`. [layout.py](ambervoid/layout.py) maps a block at local offset `p` back to the nearest template index, rounding ties up.

```text
template_index = floor(124 * p / (M - 1) + 1/2)
```

A one-block module samples the template at index 62. The same mapping applies to X and Z, so the grid stays square through a resize.

[model.py](ambervoid/model.py) maps the 384 original vertical positions onto the requested height. A layer at offset `i` from Y = −64 maps to the nearest integer to `i * (height - 1) / 383`. When several occupied layers map to the same output position, the closest source sample takes priority. The two relief surfaces are placed explicitly at their mapped heights. Fine beams and lights can still merge or disappear when a module is compressed.

The bundled [model](ambervoid/data/original.npz) contains **nine reusable templates** for the interior, edges, and corners. It stores a palette of **15 block states**, including the distinction between hanging and standing lanterns. A sparse set of **2,685 block overrides** restores the original local details around the observation area. Custom layouts scale and recentre those details, and the renderer leaves a two-block-tall space above the platform at the observation point.

### 4. Pack the blocks into a Minecraft save

[world.py](ambervoid/world.py) generates chunks 16 blocks wide and 16 blocks deep. The chunk coordinate is the floor of a world coordinate divided by 16, and the position within the chunk is its remainder modulo 16. For example, X = −1 belongs to chunk −1 at local position 15.

[regions.py](ambervoid/regions.py) builds a local palette for each 16 × 16 × 16 section. A section with several block states stores the palette indices in 64-bit words. Each index gets at least four bits, and no index crosses a word boundary. Regions cover a 32 × 32 chunk grid.

The default footprint spans 64 × 64 chunks once aligned to chunk boundaries. Including the air at the edges, the full comparison reads `64² × 16² × 384 = 402,653,184` positions.

## Easter eggs

These are details in the original layout. Explore in Spectator mode to move freely between them.

<details>
<summary>Show the coordinates</summary>

**Nine glass islands.** The main floor at Y = 126 is 23 × 23 blocks. Eight smaller 13 × 13 glass platforms sit on the same level, one module apart. Together they form a 3 × 3 grid. To visit the eastern platform, use `/tp @s 125.5 127 0.5`.

**Two lanterns on one vertical line.** At X = Z = 0, a lantern stands at Y = −8 and another hangs from a chain at Y = 258. Look down at the lower one with `/tp @s 0.5 -3 0.5 0 90`, or up at the upper one with `/tp @s 0.5 253 0.5 0 -90`. In the original world, all **65,458 hanging lanterns** have a vertical chain directly above them.

**Find gold with modular arithmetic.** At Y = 133, gold sits wherever both local tile coordinates `u` and `v` are either 10 or 115. See one of the four blocks in a tile by looking down from `/tp @s -9.5 135 -9.5 0 90`. The offsets move inward to 39 and 86 at Y = 143, then 55 and 70 at Y = 148. Across 15 such levels, the original contains **3,840 gold blocks**.

</details>

## Inspect and verify

```bash
python -m ambervoid inspect
python -m ambervoid inspect "out/Square Amber Void"
python -m ambervoid compare "Infinity_Castle_Amber_Void" "out/Infinity Castle - Amber Void"
python -m unittest discover -s tests
```

The save records its dimensions in `ambervoid.json`. Both world folders and ZIP archives are accepted for comparison. `--verify` reads back the save against the model and layout. `compare` reports differing block positions and states between two saves. It treats the newer `iron_chain` as equivalent to `chain` from the reference.

The default build was checked against the reference with zero block-state differences. Custom square saves also loaded and saved successfully in vanilla Java 26.2 and 1.21.1.

You can recreate the bundled templates from the reference save with these commands.

```bash
python -m ambervoid extract-model "Infinity_Castle_Amber_Void(2).zip" "out/original.npz"
python -m ambervoid generate "out/Rebuilt Amber Void" --model "out/original.npz" --verify
```
