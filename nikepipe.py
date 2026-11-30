# -*- coding: utf-8 -*-
"""尼可短剧一条线 · 驱动 CLI
    python nikepipe.py info
    python nikepipe.py asset --prompt "..." [--ref 图1 [--ref 图2]] [--name xx]
    python nikepipe.py shot  --prompt "..." --img 图1 [--img 图2] [--audio 音色.wav]
                            [--seconds 5] [--size 480x864] [--no-hd] [--no-face]

所有素材先经 SFTP 上传到容器 ComfyUI/input/nike/，再由 8188 的 HTTP API 排队执行。
"""
import argparse
import json
import os
import sys
import time
import uuid

import paramiko
import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import graphs  # noqa: E402

SSH = None
BASE = os.environ.get("NDS_BASE_URL", "https://<container-id>-8188.container.x-gpu.com")
INPUT_ROOT = "/root/ComfyUI/input/nike"
REMOTE_SUB = "nike"


def _load_ssh():
    """容器连接参数只从 config.json（不入库）或环境变量取，仓库里不放明文密码。"""
    cfg_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
    cfg = {}
    if os.path.exists(cfg_path):
        with open(cfg_path, encoding="utf-8") as f:
            cfg = json.load(f)
    return dict(
        host=cfg.get("host") or os.environ.get("NDS_HOST", ""),
        port=int(cfg.get("port") or os.environ.get("NDS_PORT", 22)),
        user=cfg.get("user") or os.environ.get("NDS_USER", "root"),
        password=cfg.get("password") or os.environ.get("NDS_PASS", ""),
    )


def sftp():
    global SSH
    if SSH is None:
        SSH = _load_ssh()
    if not SSH["host"]:
        raise SystemExit("缺少容器连接信息：请在 config.json 或环境变量 NDS_HOST/NDS_PORT/NDS_USER/NDS_PASS 里配置")
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(SSH["host"], port=SSH["port"], username=SSH["user"],
              password=SSH["password"], timeout=30, look_for_keys=False,
              allow_agent=False)
    return c, c.open_sftp()


def upload(paths):
    """把本地素材传到 input/nike/，返回远端相对文件名列表（去重顺延）。"""
    c, s = sftp()
    try:
        try:
            s.stat(INPUT_ROOT)
        except IOError:
            s.mkdir(INPUT_ROOT)
        out = []
        for p in paths:
            base = os.path.basename(p)
            remote = "%s/%s" % (REMOTE_SUB, base)
            local_size = os.path.getsize(p)
            try:
                if s.stat("%s/%s" % (INPUT_ROOT, base)).st_size == local_size:
                    out.append(remote)
                    continue
            except IOError:
                pass
            s.put(p, "%s/%s" % (INPUT_ROOT, base))
            out.append(remote)
        return out
    finally:
        s.close()
        c.close()


def submit(graph, tag=""):
    cid = str(uuid.uuid4())
    r = requests.post(BASE + "/prompt", json={"prompt": graph, "client_id": cid},
                      timeout=60)
    if r.status_code != 200:
        raise SystemExit("提交失败 %s: %s" % (r.status_code, r.text[:1500]))
    j = r.json()
    print("QUEUED prompt_id=%s node_errors=%s" % (j.get("prompt_id"),
                                                  j.get("node_errors")))
    return j["prompt_id"]


def wait(pid, every=10, timeout=3600):
    t0 = time.time()
    while time.time() - t0 < timeout:
        h = requests.get(BASE + "/history/" + pid, timeout=30).json()
        if pid in h:
            return h[pid]
        q = requests.get(BASE + "/queue", timeout=30).json()
        run = [x for x in q.get("queue_running", []) if len(x) > 1 and x[1] == pid]
        state = "运行中" if run else "排队中"
        print("  [%4ds] %s" % (time.time() - t0, state), flush=True)
        time.sleep(every)
    raise SystemExit("超时：%s" % pid)


def collect(hist, outdir, expect=None):
    os.makedirs(outdir, exist_ok=True)
    got = []
    first = True
    for node_id, out in (hist.get("outputs") or {}).items():
        for key, items in out.items():
            if not isinstance(items, list):
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                fn = it.get("filename")
                if not fn:
                    continue
                params = {"filename": fn, "subfolder": it.get("subfolder", ""),
                          "type": it.get("type", "output")}
                data = requests.get(BASE + "/view", params=params, timeout=600)
                data.raise_for_status()
                if expect and first and fn.lower().endswith((".mp4", ".webm", ".mov", ".mkv")):
                    ext = os.path.splitext(fn)[1]
                    dst = expect if os.path.splitext(expect)[1] else expect + ext
                    dst = os.path.join(outdir, dst)
                    first = False
                else:
                    dst = os.path.join(outdir, os.path.basename(fn))
                with open(dst, "wb") as f:
                    f.write(data.content)
                got.append(dst)
                print("SAVED", dst, "%.1f MB" % (len(data.content) / 1e6))
    return got


def parse_size(s):
    w, h = s.lower().split("x")
    w, h = int(w) // 32 * 32, int(h) // 32 * 32
    return w, h


def load_shots(path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("epmod", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def run_ep(ns):
    m = load_shots(ns.def_file)
    shots = m.SHOTS
    au = getattr(m, "AU", {})
    ep = ns.ep

    need = []
    for s in shots:
        need += s["images"]
        if s.get("speaker"):
            need.append(au[s["speaker"]])
    uniq = list(dict.fromkeys(need))
    print("上传素材 %d 个…" % len(uniq), flush=True)
    names = dict(zip(uniq, upload(uniq)))

    outdir = os.path.join(ns.out, "ep%02d" % ep)
    os.makedirs(outdir, exist_ok=True)
    redo = set()
    if ns.redo:
        redo = {int(x) for x in ns.redo.split(",") if x.strip()}

    keep = []
    for i, s in enumerate(shots, 1):
        if not (ns.frm <= i <= ns.to):
            continue
        dst = os.path.join(outdir, "shot%02d.mp4" % i)
        if os.path.exists(dst) and os.path.getsize(dst) > 0 and i not in redo:
            print("SKIP shot%02d" % i, flush=True)
            keep.append(dst)
            continue
        audio = names.get(au[s["speaker"]]) if s.get("speaker") else None
        # 同一镜内图片去重（角色可能重复出现）
        imgs = list(dict.fromkeys(names[p] for p in s["images"]))
        g, length = graphs.build_shot(s["prompt"], imgs, audio, width=ns.w,
                                      height=ns.h, seconds=s["duration"],
                                      seed=ns.seed + i * 1000, steps=ns.steps,
                                      hd=not ns.no_hd, face=not ns.no_face,
                                      face_count=min(4, len(imgs) - 1) if not ns.no_face else 1,
                                      hd_megapixels=ns.mp,
                                      prefix="nike/ep%02d/shot%02d" % (ep, i))
        print("== shot%02d  %.1fs -> %d帧  %d图" % (i, s["duration"], length, len(imgs)),
              flush=True)
        pid = submit(g)
        got = collect(wait(pid), outdir, expect="shot%02d" % i)
        if not got:
            raise SystemExit("shot%02d 没有产出" % i)
        keep.append(dst)

    if ns.merge and keep:
        lst = os.path.join(outdir, "concat.txt")
        with open(lst, "w", encoding="utf-8") as f:
            for p in keep:
                f.write("file '%s'\n" % p.replace("\\", "/").replace("'", "'\\''"))
        final = os.path.join(ns.out, "ep%02d.mp4" % ep)
        os.system('ffmpeg -y -f concat -safe 0 -i "%s" -c:v libx264 -crf 18 '
                  '-c:a aac -b:a 192k "%s"' % (lst, final))
        print("MERGED", final)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("info")

    a = sub.add_parser("asset")
    a.add_argument("--prompt", required=True)
    a.add_argument("--negative", default="")
    a.add_argument("--ref", action="append", default=[])
    a.add_argument("--size", default="832x1216")
    a.add_argument("--seed", type=int, default=0)
    a.add_argument("--steps", type=int, default=6)
    a.add_argument("--name", default="nike/asset")
    a.add_argument("--out", default="out/asset")

    s = sub.add_parser("shot")
    s.add_argument("--prompt", default=None)
    s.add_argument("--def", dest="def_file", default=None)
    s.add_argument("--index", type=int, default=None)
    s.add_argument("--img", action="append", default=[])

    s.add_argument("--audio", default=None)
    s.add_argument("--seconds", type=float, default=5)
    s.add_argument("--size", default="480x864")
    s.add_argument("--seed", type=int, default=0)
    s.add_argument("--steps", type=int, default=6)
    s.add_argument("--no-hd", action="store_true")
    s.add_argument("--no-face", action="store_true")
    s.add_argument("--faces", type=int, default=1)
    s.add_argument("--mp", type=float, default=1.0)
    s.add_argument("--name", default="nike/shot")
    s.add_argument("--out", default="out/shot")
    s.add_argument("--dry", action="store_true")

    e = sub.add_parser("ep")
    e.add_argument("--def", dest="def_file", required=True)
    e.add_argument("--ep", type=int, default=1)
    e.add_argument("--size", default="480x864")
    e.add_argument("--steps", type=int, default=6)
    e.add_argument("--seed", type=int, default=0)
    e.add_argument("--no-hd", action="store_true")
    e.add_argument("--no-face", action="store_true")
    e.add_argument("--mp", type=float, default=1.0)
    e.add_argument("--from", dest="frm", type=int, default=1)
    e.add_argument("--to", dest="to", type=int, default=999)
    e.add_argument("--redo", default="")
    e.add_argument("--merge", action="store_true")
    e.add_argument("--out", default="out")

    args = ap.parse_args()

    if args.cmd == "info":
        st = requests.get(BASE + "/system_stats", timeout=20).json()
        print(json.dumps(st, ensure_ascii=False)[:600])
        return

    if args.cmd == "ep":
        args.w, args.h = parse_size(args.size)
        run_ep(args)
        return

    if args.cmd == "asset":
        files = upload(args.ref) if args.ref else []
        w, h = parse_size(args.size)
        g = graphs.build_asset(args.prompt, files, negative=args.negative,
                               width=w, height=h, seed=args.seed,
                               steps=args.steps, prefix=args.name)
        pid = submit(g)
        collect(wait(pid), args.out)
        return

    files = upload(args.img) if args.img else []
    prompt, seconds, audio_local = args.prompt, args.seconds, args.audio
    if args.index is not None:
        m = load_shots(args.def_file)
        s = m.SHOTS[args.index - 1]
        prompt, seconds = s["prompt"], s["duration"]
        files = upload(list(dict.fromkeys(s["images"])))
        if s.get("speaker"):
            audio_local = getattr(m, "AU", {})[s["speaker"]]
    if not prompt:
        raise SystemExit("需要 --prompt 或 --def/--index")
    afile = upload([audio_local])[0] if audio_local else None
    w, h = parse_size(args.size)
    g, length = graphs.build_shot(prompt, files, afile, width=w, height=h,
                                  seconds=seconds, seed=args.seed,
                                  steps=args.steps, hd=not args.no_hd,
                                  face=not args.no_face, face_count=args.faces,
                                  hd_megapixels=args.mp, prefix=args.name)
    print("frames=%d size=%dx%d nodes=%d" % (length, w, h, len(g)))
    if args.dry:
        print(json.dumps(g, ensure_ascii=False, indent=1)[:3000])
        return
    pid = submit(g)
    got = collect(wait(pid), args.out)
    print("OK", got)


if __name__ == "__main__":
    main()
