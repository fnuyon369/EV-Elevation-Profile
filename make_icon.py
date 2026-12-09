"""Membuat icon.ico (multi-ukuran, latar luar lingkaran transparan) dari icon_source.png.
Jika icon_source.png tidak ada tetapi icon.ico sudah ada, icon.ico yang ada dipakai apa adanya."""
import os
import sys

from PIL import Image, ImageChops, ImageDraw

BASE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(BASE, "icon_source.png")
OUT = os.path.join(BASE, "icon.ico")
SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]

if not os.path.exists(SRC):
    if os.path.exists(OUT):
        print("icon_source.png tidak ditemukan - memakai icon.ico yang sudah ada.")
        sys.exit(0)
    sys.exit("ERROR: icon_source.png dan icon.ico sama-sama tidak ada di folder: " + BASE)

im = Image.open(SRC).convert("RGB")
bg = Image.new("RGB", im.size, (255, 255, 255))
bbox = ImageChops.difference(im, bg).point(lambda v: 255 if v > 12 else 0).convert("L").getbbox()
if bbox:
    im = im.crop(bbox)
side = max(im.size)
sq = Image.new("RGB", (side, side), (255, 255, 255))
sq.paste(im, ((side - im.width) // 2, (side - im.height) // 2))

big = 1024
sq = sq.resize((big, big), Image.LANCZOS).convert("RGBA")
mask = Image.new("L", (big * 2, big * 2), 0)
ImageDraw.Draw(mask).ellipse((0, 0, big * 2 - 1, big * 2 - 1), fill=255)
sq.putalpha(mask.resize((big, big), Image.LANCZOS))
sq.save(OUT, format="ICO", sizes=SIZES)
print("icon.ico dibuat:", SIZES)
