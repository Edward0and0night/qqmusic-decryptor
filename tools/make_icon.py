# -*- coding: utf-8 -*-
"""生成 app.ico（暖白体系应用图标）：陶土橙圆角方块 + 暖白八分音符。

与 app/theme.py 的色板严格对齐：底色 #A85A2E → #85421E 竖向微渐变，
音符用暖白 #FFFCF6。小尺寸按像素密度放大字形，保证 16px 下仍可辨。

重新生成：python tools/make_icon.py
"""
import os
from PIL import Image, ImageDraw, ImageFont

ACCENT = (168, 90, 46)      # theme.LIGHT['accent']  #A85A2E
ACCENT_D = (133, 66, 30)    # 深一档，做体积渐变
CREAM = (255, 252, 246)     # theme.LIGHT['surface'] #FFFCF6
FONT = r"C:\Windows\Fonts\seguisym.ttf"
GLYPH = '♪'            # ♪

SIZES = [256, 128, 64, 48, 40, 32, 24, 20, 16]


def render(size, scale, dy, radius_ratio):
    S = 1024 if size >= 256 else size * 8
    img = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for y in range(S):
        t = y / (S - 1)
        col = tuple(int(ACCENT[i] + (ACCENT_D[i] - ACCENT[i]) * t) for i in range(3))
        d.line([(0, y), (S, y)], fill=col + (255,))
    mask = Image.new('L', (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, S - 1, S - 1], radius=int(S * radius_ratio), fill=255)
    img.putalpha(mask)
    f = ImageFont.truetype(FONT, int(S * scale))
    bb = d.textbbox((0, 0), GLYPH, font=f)
    w, h = bb[2] - bb[0], bb[3] - bb[1]
    d.text(((S - w) / 2 - bb[0], (S - h) / 2 - bb[1] + S * dy),
           GLYPH, font=f, fill=CREAM + (255,))
    return img.resize((size, size), Image.LANCZOS)


def render_adaptive(size):
    """小尺寸放大字形并微调圆角，补偿笔画像素不足。"""
    if size <= 16:
        return render(size, 0.80, 0.02, 0.20)
    if size <= 24:
        return render(size, 0.74, 0.02, 0.21)
    if size <= 32:
        return render(size, 0.70, 0.02, 0.22)
    if size <= 48:
        return render(size, 0.68, 0.02, 0.22)
    return render(size, 0.66, 0.02, 0.225)


def main():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.makedirs(os.path.join(root, 'assets'), exist_ok=True)
    out = os.path.join(root, 'assets', 'app.ico')
    imgs = [render_adaptive(s) for s in SIZES]
    imgs[0].save(out, format='ICO', sizes=[(s, s) for s in SIZES],
                 append_images=imgs[1:])
    print('已生成', out)


if __name__ == '__main__':
    main()
