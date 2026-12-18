"""Regenerate the Android loading-screen images from brand/ring.svg.

    cd pos-app && python3 brand/render.py      # needs: pip install cairosvg pillow

Writes:
  - android/app/src/main/res/drawable*/splash.png   ring + wordmark (pre-Android 12,
    and the window background while the counter page loads)
  - android/app/src/main/res/drawable-nodpi/splash_icon.png   Android 12+ launch icon

www/offline.html carries its own inline copy of the ring; update it by hand if
the SVG changes.
"""
import glob
import io
import os

import cairosvg
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, '..', 'android', 'app', 'src', 'main', 'res')
SVG = os.path.join(HERE, 'ring.svg')


def ring(px: int) -> Image.Image:
    png = cairosvg.svg2png(url=SVG, output_width=px, output_height=px)
    return Image.open(io.BytesIO(png)).convert('RGBA')


def main() -> None:
    word = Image.open(os.path.join(HERE, 'wordmark.png')).convert('RGBA')
    word = word.crop(word.getbbox())

    for path in glob.glob(os.path.join(RES, 'drawable*', 'splash.png')):
        w, h = Image.open(path).size
        m = min(w, h)
        canvas = Image.new('RGBA', (w, h), 'white')
        rs = int(m * 0.42)
        ww = int(m * 0.46)
        wh = int(word.height * ww / word.width)
        gap = int(m * 0.01)
        top = (h - (rs + gap + wh)) // 2 - int(m * 0.03)
        canvas.alpha_composite(ring(rs), ((w - rs) // 2, top))
        canvas.alpha_composite(word.resize((ww, wh), Image.LANCZOS), ((w - ww) // 2, top + rs + gap))
        canvas.convert('RGB').save(path)

    # Android 12+ splash icon: 288dp canvas; only the central circle shows.
    os.makedirs(os.path.join(RES, 'drawable-nodpi'), exist_ok=True)
    icon = Image.new('RGBA', (1152, 1152), (0, 0, 0, 0))
    icon.alpha_composite(ring(760), (196, 196))
    icon.save(os.path.join(RES, 'drawable-nodpi', 'splash_icon.png'))
    render_ios(word)
    print('Loading-screen images regenerated.')


def icon_art(size: int) -> Image.Image:
    """AB monogram over a green "POS" pill, inside the central 60% of `size`."""
    from PIL import ImageDraw, ImageFont

    mono = Image.open(os.path.join(HERE, 'monogram.png')).convert('RGBA')
    mono = mono.crop(mono.getbbox())
    canvas = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    box = size * 0.60
    mw = int(box * 0.92)
    mh = int(mono.height * mw / mono.width)
    pill_h = int(box * 0.24)
    gap = int(box * 0.06)
    top = int((size - (mh + gap + pill_h)) / 2)
    canvas.alpha_composite(mono.resize((mw, mh), Image.LANCZOS), (int((size - mw) / 2), top))
    font = None
    for path in ('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
                 '/System/Library/Fonts/Supplemental/Arial Bold.ttf',
                 'C:/Windows/Fonts/arialbd.ttf'):
        if os.path.exists(path):
            font = ImageFont.truetype(path, int(pill_h * 0.62))
            break
    font = font or ImageFont.load_default(int(pill_h * 0.62))
    pw = int(draw.textlength('POS', font=font) + pill_h * 0.9)
    px, py = int((size - pw) / 2), top + mh + gap
    draw.rounded_rectangle([px, py, px + pw, py + pill_h], radius=pill_h // 2, fill=(81, 123, 75, 255))
    draw.text((size / 2, py + pill_h / 2), 'POS', font=font, fill='white', anchor='mm')
    return canvas


def render_ios(word: Image.Image) -> None:
    """iOS app icon (1024, opaque) and launch image (2732 square, aspect-filled)."""
    assets = os.path.join(HERE, '..', 'ios', 'App', 'App', 'Assets.xcassets')
    if not os.path.isdir(assets):
        return

    icon = Image.new('RGBA', (1024, 1024), 'white')
    art = icon_art(1280)  # a little larger than Android: iOS masks less of the edge
    icon.alpha_composite(art.crop((128, 128, 1152, 1152)))
    icon.convert('RGB').save(os.path.join(assets, 'AppIcon.appiconset', 'AppIcon-512@2x.png'))

    # The launch storyboard aspect-fills this square, so on a phone only the
    # middle ~44% of its width shows: keep the art inside ~1200 px.
    side = 2732
    splash = Image.new('RGBA', (side, side), 'white')
    rs = 620
    ww = 960
    wh = int(word.height * ww / word.width)
    gap = 24
    top = (side - (rs + gap + wh)) // 2
    splash.alpha_composite(ring(rs), ((side - rs) // 2, top))
    splash.alpha_composite(word.resize((ww, wh), Image.LANCZOS), ((side - ww) // 2, top + rs + gap))
    splash = splash.convert('RGB')
    for name in ('splash-2732x2732.png', 'splash-2732x2732-1.png', 'splash-2732x2732-2.png'):
        splash.save(os.path.join(assets, 'Splash.imageset', name))


if __name__ == '__main__':
    main()
