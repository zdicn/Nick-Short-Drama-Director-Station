# -*- coding: utf-8 -*-
"""人物卡拼版 v3：三列同身高、同基线、程序裁头，加色板与刻度

只吃现成四张图，不占显卡：
  face.png（2:1 头像） front.png / back.png / side.png（全身）
版式 1240x1700：上 1/3 头像；下 2/3 三列（正/背/侧）无头、同高、脚底同一基线；
底部刻度条 + 主色板。

用法: python compose_norm.py --name suqingyuan
"""
import argparse, os
from collections import Counter

d_root = "/root/nike/sheet"


def bg_color(im):
    w, h = im.size
    px = [im.getpixel(p) for p in ((2, 2), (w - 3, 2), (2, h - 3), (w - 3, h - 3))]
    return Counter(px).most_common(1)[0][0]


def person_box(im, thr=14):
    """用背景色差分找人物包围盒"""
    from PIL import Image
    bg = bg_color(im)
    w, h = im.size
    # 缩到 1/4 提速
    small = im.resize((w // 4, h // 4))
    pix = small.load()
    sw, sh = small.size
    xs, ys = [], []
    for y in range(sh):
        for x in range(sw):
            p = pix[x, y]
            if abs(p[0] - bg[0]) + abs(p[1] - bg[1]) + abs(p[2] - bg[2]) > thr:
                xs.append(x); ys.append(y)
    if not xs:
        return (0, 0, w, h)
    return (min(xs) * 4, min(ys) * 4, (max(xs) + 1) * 4, (max(ys) + 1) * 4)


def head_bottom(path, fallback_ratio):
    try:
        from ultralytics import YOLO
        from PIL import Image
        m = getattr(head_bottom, "_m", None)
        if m is None:
            m = YOLO("/root/ComfyUI/models/ultralytics/face_yolov8m.pt")
            head_bottom._m = m
        r = m(path, verbose=False, conf=0.25)
        boxes = r[0].boxes.xyxy.tolist()
        if boxes:
            return max(b[3] for b in boxes)
    except Exception:
        pass
    return Image.open(path).size[1] * fallback_ratio


def palette(im, box, n=6):
    from PIL import Image
    crop = im.crop(box).resize((64, 96))
    q = crop.quantize(colors=16, method=Image.MEDIANCUT).convert("RGB")
    cnt = Counter(q.getdata())
    return [c for c, _ in cnt.most_common(n)]


def compose(name, out, W=1240, H=1700, pad_top=0.035, pad_bottom=0.055):
    from PIL import Image, ImageDraw, ImageFont
    d = os.path.join(d_root, name)
    face = Image.open(os.path.join(d, "face.png")).convert("RGB")
    canvas = Image.new("RGB", (W, H), (236, 236, 236))
    head_h = H // 3
    canvas.paste(ImageOps_fit(face, (W, head_h)), (0, 0))

    cols = ["front.png", "back.png", "side.png"]
    panel_w, panel_h = W // 3, H - head_h
    panel_top = head_h

    # 先算三列的包围盒与头部底边，统一身高
    info = []
    f_front = None
    for fn in cols:
        p = os.path.join(d, fn)
        im = Image.open(p).convert("RGB")
        bx = person_box(im)
        hb = head_bottom(p, 0.16 if f_front is None else f_front[2])
        if f_front is None:
            f_front = (bx, hb, hb / im.size[1])
        info.append((fn, im, bx, hb))

    target_h = int(panel_h * (1 - pad_top - pad_bottom))
    baseline = panel_top + panel_h - int(panel_h * pad_bottom)

    draw = ImageDraw.Draw(canvas)
    colors = []
    extra = {"front.png": 0.0, "back.png": 0.26, "side.png": 0.06}
    for i, (fn, im, bx, hb) in enumerate(info):
        ih = im.size[1]
        cut_top = int(min(ih - 10, hb + ih * extra.get(fn, 0.0) + ih * 0.01))
        body_h = bx[3] - cut_top
        s = target_h / max(1, body_h)          # 以「可见身体高度」归一，脚底才对齐
        crop = im.crop((bx[0], cut_top, bx[2], bx[3]))
        need_w = int(panel_w / s)
        if crop.size[0] > need_w:
            cx = crop.size[0] // 2
            crop = crop.crop((max(0, cx - need_w // 2), 0,
                              min(crop.size[0], cx + need_w // 2), crop.size[1]))
        nw, nh = max(1, int(crop.size[0] * s)), int(crop.size[1] * s)
        crop = crop.resize((nw, nh), Image.LANCZOS)
        x = i * panel_w + (panel_w - nw) // 2
        canvas.paste(crop, (x, baseline - nh))
        colors += palette(im, (bx[0], bx[1], bx[2], bx[3]), 4)

    # 刻度条
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 22)
    except Exception:
        font = ImageFont.load_default()
    tick_y = baseline + 18
    draw.line([(30, tick_y), (W - 30, tick_y)], fill=(120, 120, 120), width=2)
    for k in range(11):
        x = 30 + (W - 60) * k / 10
        draw.line([(x, tick_y), (x, tick_y + (14 if k % 5 == 0 else 8))], fill=(120, 120, 120), width=2)
    for i, label in enumerate(("FRONT", "BACK", "SIDE")):
        draw.text((i * panel_w + panel_w // 2 - 34, panel_top + 8), label, fill=(90, 90, 90), font=font)

    # 色板（右下）
    uniq = []
    for c in colors:
        if all(sum(abs(c[j] - u[j]) for j in range(3)) > 30 for u in uniq):
            uniq.append(c)
        if len(uniq) >= 6:
            break
    for i, c in enumerate(uniq):
        x0 = W - 30 - (len(uniq) - i) * 46
        draw.rectangle([x0, 30, x0 + 38, 68], fill=c, outline=(150, 150, 150))

    canvas.save(out, quality=95)
    return out


def ImageOps_fit(im, size):
    from PIL import ImageOps
    return ImageOps.fit(im, size, method=__import__("PIL").Image.LANCZOS, centering=(0.5, 0.0))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    a = ap.parse_args()
    d = os.path.join(d_root, a.name)
    out = compose(a.name, os.path.join(d, "sheet_%s_v3.png" % a.name))
    print("OUT", out)
