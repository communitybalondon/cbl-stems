"""Make every icon file from packaging/assets/icon-source.png (1024x1024, transparent corners,
drawn on the macOS icon grid: the rounded square about 828 px wide in the middle).

    uv run python packaging/make_icon.py      (needs Pillow; run after changing the source)

Writes packaging/assets/icon.png / .icns (Mac app) / .ico (Windows) and ui/public/icon-*.png
(the app window and taskbar); then `npm run build` in ui/ and rebuild the apps.
"""

from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "packaging" / "assets"

src = Image.open(ASSETS / "icon-source.png").convert("RGBA").resize((1024, 1024), Image.LANCZOS)
src.save(ASSETS / "icon.png")
src.save(ASSETS / "icon.icns")  # the Mac grid already has its margin

# Windows and the browser show icons edge to edge: crop to the rounded square (+ a hair).
box = src.getchannel("A").point(lambda a: 255 if a > 10 else 0).getbbox() or (0, 0, 1024, 1024)
pad = 12
square = src.crop((max(0, box[0] - pad), max(0, box[1] - pad), min(1024, box[2] + pad), min(1024, box[3] + pad)))
square.resize((256, 256), Image.LANCZOS).save(
    ASSETS / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
for size in (512, 192, 32):
    square.resize((size, size), Image.LANCZOS).save(ROOT / "ui" / "public" / f"icon-{size}.png")
print("icons written")
