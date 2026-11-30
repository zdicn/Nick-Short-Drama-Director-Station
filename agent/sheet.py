# -*- coding: utf-8 -*-
"""人物卡（四视图）生成：头部 1/3 + 全身无头 正/背/侧

工程判断：不让模型画「无头」——异常解剖必崩（断颈、畸形）。做法是先出完整全身，
拼版时用程序裁掉脖子以上，既保证服装完整又得到干净的无头体。

版式（1024x1536）：
  上 1/3 (1024x512)  ：头部特写（正面半身）
  下 2/3 (1024x1024) ：三列 341x1024，正面 / 背面 / 侧面，均为无头全身

用法:
  python sheet.py --name suqingyuan --desc "古装女子，冷白皮，素色长裙" --steps 6
"""
import argparse, json, os, sys, time
import requests, graphs

BASE = "http://127.0.0.1:8188"
WORK = "/root/nike/sheet"
STYLE = ("Photorealistic studio reference sheet, neutral light grey seamless background, "
         "soft even lighting, full body, no props, no text, not animation, not 3D render.")


def submit_wait(graph, out_png):
    r = requests.post(BASE + "/prompt", json={"prompt": graph}, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(r.text[:400])
    pid = r.json()["prompt_id"]
    t0 = time.time()
    while time.time() - t0 < 900:
        h = requests.get(BASE + "/history/" + pid, timeout=30).json().get(pid)
        if h:
            st = h["status"]["status_str"]
            if st == "error":
                for m in h["status"]["messages"]:
                    if m[0] == "execution_error":
                        raise RuntimeError("node%s %s" % (m[1]["node_id"], m[1]["exception_message"][:300]))
            for o in (h.get("outputs") or {}).values():
                for items in o.values():
                    if isinstance(items, list):
                        for it in items:
                            if isinstance(it, dict) and it.get("filename", "").lower().endswith(".png"):
                                d = requests.get(BASE + "/view", params={
                                    "filename": it["filename"],
                                    "subfolder": it.get("subfolder", ""),
                                    "type": it.get("type", "output")}, timeout=300)
                                with open(out_png, "wb") as f:
                                    f.write(d.content)
                                return out_png
        time.sleep(5)
    raise RuntimeError("超时")


def stash(src, name):
    """把中间产物放进 input/lib，给后续节点当稳定参考路径"""
    import shutil
    d = "/root/ComfyUI/input/lib/character"
    os.makedirs(d, exist_ok=True)
    dst = os.path.join(d, name + ".png")
    shutil.copy2(src, dst)
    return "lib/character/" + name + ".png"


def render(name, desc, w, h, steps, seed, out, refs=()):
    g = graphs.build_asset(prompt=desc + " " + STYLE, image_files=list(refs), negative="",
                           width=w, height=h, seed=seed, steps=steps,
                           prefix="nike/sheet_%s" % name)
    return submit_wait(g, out)


def _face_boxes(path):
    try:
        from ultralytics import YOLO
        m = getattr(_face_boxes, "_m", None)
        if m is None:
            m = YOLO("/root/ComfyUI/models/ultralytics/face_yolov8m.pt")
            _face_boxes._m = m
        return YOLO.__name__ and m(path, verbose=False, conf=0.25)[0].boxes.xyxy.tolist()
    except Exception:
        return []


def face_width(path):
    """最大人脸框宽度（像素）。不够大 → H3 参考里脸只剩几十像素，必糊。"""
    b = _face_boxes(path)
    return int(max((x[2] - x[0] for x in b), default=0))


def crop_face_panel(src, out, W=1024, H=512):
    """从用户上传图里按 2:1 裁出「脸+肩」面板作身份参考。脸够大就不必重新生成。"""
    b = _face_boxes(src)
    if not b:
        return False
    from PIL import Image
    im = Image.open(src).convert("RGB")
    fw, fh = im.size
    best = max(b, key=lambda t: (t[2] - t[0]) * (t[3] - t[1]))
    cx = (best[0] + best[2]) / 2.0
    cy = (best[1] + best[3]) / 2.0 + (best[3] - best[1]) * 0.18
    crop_w = min(fw, (best[2] - best[0]) * 2.3)
    crop_h = crop_w / 2.0
    if crop_h > fh:
        crop_h = fh
        crop_w = crop_h * 2
    x1 = int(max(0, min(fw - crop_w, cx - crop_w / 2)))
    y1 = int(max(0, min(fh - crop_h, cy - crop_h * 0.42)))
    box = (x1, y1, int(x1 + crop_w), int(y1 + crop_h))
    im.crop(box).resize((W, H), Image.LANCZOS).save(out)
    return True


def head_ratio(path, fallback):
    """YOLO 检测人脸框，返回「头部底边」在画面中的高度比例；检不到用 fallback"""
    try:
        from ultralytics import YOLO
        m = getattr(head_ratio, "_m", None)
        if m is None:
            m = YOLO("/root/ComfyUI/models/ultralytics/face_yolov8m.pt")
            head_ratio._m = m
        r = m(path, verbose=False, conf=0.25)
        boxes = r[0].boxes.xyxy.tolist()
        if boxes:
            from PIL import Image
            h = Image.open(path).size[1]
            return max(b[3] for b in boxes) / h
    except Exception:
        pass
    return fallback


def compose(d, out, pad=0.05):
    from PIL import Image, ImageOps
    W, H = 1024, 1536
    face = Image.open(os.path.join(d, "face.png")).convert("RGB")
    canvas = Image.new("RGB", (W, H), (238, 238, 238))
    canvas.paste(ImageOps.fit(face, (W, H // 3), method=Image.LANCZOS, centering=(0.5, 0.0)), (0, 0))

    pw, ph = W // 3, H - H // 3
    front_path = os.path.join(d, "front.png")
    r_front = head_ratio(front_path, 0.16)
    for i, (fn, fb_extra) in enumerate((("front.png", 0.0), ("back.png", 0.16), ("side.png", 0.0))):
        p = os.path.join(d, fn)
        im = Image.open(p).convert("RGB")
        r = head_ratio(p, r_front + fb_extra)
        cut = min(im.size[1] - 8, int((r + pad) * im.size[1]))
        body = im.crop((0, cut, im.size[0], im.size[1]))   # 程序裁头，不让模型画
        canvas.paste(ImageOps.fit(body, (pw, ph), method=Image.LANCZOS, centering=(0.5, 0.0)), (i * pw, H // 3))

    canvas.save(out, quality=95)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--desc", required=True)
    ap.add_argument("--size", default="832x1216")
    ap.add_argument("--steps", type=int, default=6)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--head-crop", type=float, default=0.14)
    ap.add_argument("--ref", help="用户上传的角色参考图（容器内路径或 input 相对路径，多张逗号分隔）")
    ap.add_argument("--no-ingest", action="store_true")
    a = ap.parse_args()
    w, h = [int(x) for x in a.size.split("x")]
    d = os.path.join(WORK, a.name)
    os.makedirs(d, exist_ok=True)

    # 用户参考图：走「适配」而不是「从零生成」——原图的五官/发型/服装直接当唯一依据
    user_refs = []
    for p in (a.ref or "").split(","):
        p = p.strip()
        if not p:
            continue
        p = p if p.startswith("/") else "/root/ComfyUI/input/" + p
        if os.path.exists(p):
            user_refs.append(p)
        else:
            print("REF_MISS %s" % p, flush=True)
    ref_files = [stash(p, "%s_ref%d" % (a.name, i)) for i, p in enumerate(user_refs[:2])]

    # 提示词按实战标准加锁：A-pose、脚平行、无缝浅灰底、无投影、无文字
    LOCK = "，中性站姿 A-pose，双臂离身体约 30 度、自然张开，双脚与肩同宽平行，无动作无道具，全身高清写实摄影，无缝浅灰背景，均匀柔光，无地面投影，无文字无标签，头顶与脚底留白充足"
    SAME = "严格以参考图中这个人为准：同一张脸、同一发型发色、同一套服装与配色，只改视角与姿态，不要重新设计" if ref_files else a.desc

    # 1 身份面板：用户图里脸够大就直接裁，不必重生成（省一次出图、且 100% 保脸）
    face_out = os.path.join(d, "face.png")

    def _user_face_big():
        from PIL import Image
        return bool(user_refs) and face_width(user_refs[0]) >= 0.10 * Image.open(user_refs[0]).size[0]

    if _user_face_big() and crop_face_panel(user_refs[0], face_out):
        print("FACE_CROP 用户图直接裁 (脸宽 %dpx)" % face_width(face_out), flush=True)
    else:
        render(a.name, SAME + "，正面胸像特写，画幅从头顶到胸口，头部占画面高度约 60%，脸部清晰无遮挡，平光无缝浅灰底，无投影无文字",
               1024, 512, a.steps, a.seed, face_out, refs=ref_files[:1])
    # 脸不崩门禁：脸框宽度必须够大，否则 H3 参考里脸只有几十像素，必糊
    for attempt in range(3):
        fw = face_width(face_out)
        if fw >= 0.14 * 1024:
            break
        print("FACE_GATE 重出 脸框宽 %dpx" % fw, flush=True)
        render(a.name, SAME + "，正面胸像特写，头部几乎占满画面，脸部特写，平光无缝浅灰底，无投影无文字",
               1024, 512, a.steps, a.seed + 7 * (attempt + 1), face_out, refs=ref_files[:1])
    print("FACE_W %dpx" % face_width(face_out), flush=True)
    face_ref = stash(face_out, a.name + "_face")
    # 2 正面全身（有用户图就直接拿用户图当参考，没有才用生成的胸像）
    anchor = ref_files[:1] if ref_files else [face_ref]
    render(a.name, SAME + "，全身正面视角，面对镜头" + LOCK,
           w, h, a.steps, a.seed + 1, os.path.join(d, "front.png"), refs=anchor)
    front_ref = stash(os.path.join(d, "front.png"), a.name + "_front")
    # 3 背面全身（同一角色、同一套服装；要求后发束起，避免长发遮住衣服结构）
    render(a.name, a.desc + "，完全同一角色的全身背面视角，背对镜头看不到脸，后发收拢不垂到后背，服装结构清晰" + LOCK,
           w, h, a.steps, a.seed + 2, os.path.join(d, "back.png"), refs=[front_ref])
    # 4 侧面全身（标准 90 度侧profile）
    render(a.name, a.desc + "，完全同一角色的全身侧面视角，标准 90 度侧profile，只露一只眼，服装轮廓清晰" + LOCK,
           w, h, a.steps, a.seed + 3, os.path.join(d, "side.png"), refs=[front_ref])

    out = os.path.join(d, "sheet_%s.png" % a.name)
    compose(d, out)
    print("SHEET", out)

    if not a.no_ingest:
        # 身份参考（脸）与服装参考（卡）分开入库，下游按需分别喂
        r1 = requests.post("http://127.0.0.1:8091/ingest", json={
            "path": os.path.join(d, "face.png"), "kind": "character", "name": a.name,
            "tags": "身份,正脸", "provider": "qwen_image_2.1", "prompt": a.desc,
            "params": json.dumps({"role": "identity", "size": "1024x512"})}, timeout=60).json()
        print("INGEST_FACE", r1["asset"]["id"])
        r = requests.post("http://127.0.0.1:8091/ingest", json={
            "path": out, "kind": "character", "name": a.name + "_sheet",
            "tags": "四视图,人设卡,服装参考", "provider": "qwen_image_2.1", "prompt": a.desc,
            "params": json.dumps({"role": "costume", "size": a.size, "steps": a.steps, "seed": a.seed})}, timeout=60).json()
        print("INGEST", r["asset"]["id"], r["asset"]["path"])


if __name__ == "__main__":
    main()
