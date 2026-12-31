#!/usr/bin/env python3
"""Makes main/fonts.c: the letters for the screen, as pictures with 16 shades. Needs Pillow and the Inter font (SIL Open Font License).
   python3 tools/fonts.py /usr/share/fonts/opentype/inter"""
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

WORDS = "".join(map(chr, range(32, 127))) + "°·−’‹›"
SIZES = [("small", "Inter-Medium", 14, WORDS), ("text", "Inter-SemiBold", 18, WORDS), ("large", "Inter-Bold", 26, WORDS), ("huge", "InterDisplay-SemiBold", 54, "0123456789−°:")]
out = ['// Made by tools/fonts.py from the Inter font, Copyright (c) 2016 The Inter Project Authors, SIL Open Font License 1.1.', '#include "gfx.h"']
for name, file, px, chars in SIZES:
    f = ImageFont.truetype(str(Path(sys.argv[1]) / (file + ".otf")), px)
    asc, _ = f.getmetrics()
    data, glyphs = bytearray(), []
    for ch in sorted(set(chars)):
        x0, y0, x1, y1 = f.getbbox(ch)
        w, h = max(0, x1 - x0), max(0, y1 - y0)
        glyphs.append(f"{{{ord(ch)}, {len(data)}, {w}, {h}, {x0}, {y0 - asc}, {round(f.getlength(ch))}}}")
        if not w or not h:
            continue
        im = Image.new("L", (w, h))
        ImageDraw.Draw(im).text((-x0, -y0), ch, 255, font=f)
        v = [min(15, (p * 15 + 127) // 255) for p in im.tobytes()]
        v += [0] * (len(v) & 1)
        data += bytes(a << 4 | b for a, b in zip(v[::2], v[1::2]))
    out.append(f"static const uint8_t {name}_d[] = {{\n" + "\n".join("    " + ",".join(map(str, data[i:i + 40])) + "," for i in range(0, len(data), 40)) + "\n};")
    out.append(f"static const glyph_t {name}_g[] = {{\n    " + ",\n    ".join(", ".join(glyphs[i:i + 6]) for i in range(0, len(glyphs), 6)) + "\n};")
    cap = -f.getbbox("H" if "H" in chars else "0")[1] + asc
    out.append(f"const font_t font_{name} = {{{name}_g, {len(glyphs)}, {cap}, {name}_d}};")
Path(__file__).parent.parent.joinpath("main/fonts.c").write_text("\n".join(out) + "\n")
