import math, cairocffi as cairo
from PIL import Image
S = 1024
surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, S, S); g = cairo.Context(surf)
def rrect(x, y, w, h, r):
    g.new_sub_path(); g.arc(x+w-r, y+r, r, -math.pi/2, 0); g.arc(x+w-r, y+h-r, r, 0, math.pi/2)
    g.arc(x+r, y+h-r, r, math.pi/2, math.pi); g.arc(x+r, y+r, r, math.pi, 1.5*math.pi); g.close_path()
# macOS icon grid: 824 px body centred in 1024 with ~185 px corner radius
m = 100; body = S - 2*m
rrect(m, m, body, body, 185)
grad = cairo.LinearGradient(0, m, 0, m+body); grad.add_color_stop_rgb(0, 0.13, 0.145, 0.18); grad.add_color_stop_rgb(1, 0.065, 0.072, 0.095)
g.set_source(grad); g.fill_preserve()
g.set_source_rgba(1, 1, 1, 0.07); g.set_line_width(4); g.stroke()
cols = ["#60a5fa", "#fb923c", "#94a3b8", "#f472b6", "#34d399", "#a78bfa"]  # bass drums other vocals guitar piano
heights = [0.42, 0.66, 0.5, 0.82, 0.58, 0.72]
n = len(cols); gap = 34; bw = (body - 2*120 - gap*(n-1)) / n
base = m + body - 150
for i, (c, h) in enumerate(zip(cols, heights)):
    x = m + 120 + i*(bw+gap); hh = h * (body - 300)
    r, gg, b = (int(c[k:k+2], 16)/255 for k in (1, 3, 5))
    rrect(x, base-hh, bw, hh, bw/2)
    lg = cairo.LinearGradient(0, base-hh, 0, base); lg.add_color_stop_rgba(0, r, gg, b, 1); lg.add_color_stop_rgba(1, r, gg, b, 0.55)
    g.set_source(lg); g.fill()
surf.write_to_png("packaging/assets/icon.png")
im = Image.open("packaging/assets/icon.png").convert("RGBA")
im.save("packaging/assets/icon.icns")
# Windows: fill the square more (no macOS margin)
crop = im.crop((m-20, m-20, S-m+20, S-m+20)).resize((256, 256), Image.LANCZOS)
crop.save("packaging/assets/icon.ico", sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])
print("ok")
