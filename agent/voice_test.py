# -*- coding: utf-8 -*-
"""尼可短剧 · 声音测试片（一次出全员声线，再切分锁定）

流程：
  1. 剧本抽人物 + 台词 → voices.json
  2. build：按「人物间隔 1.5s / 句间隔 0.6s」拼成一条测试轨
     · 多角色 TTS（ElevenLabsTextToDialogue / Breeze / Fish）一次调用直接出整条
     · 单角色 TTS 则逐人逐句生成，再用 build 拼轨
  3. split：ffmpeg silencedetect 找静音段，按顺序切回 (人物, 台词)，切点即标签
  4. ingest：每段入库 kind=voice，并 link 到对应 character，锁定音色

voices.json:
  {"ep": 1, "voices": [{"char": "suqingyuan", "line": "你退婚？先结一下祖宗欠的债。"}, ...]}

用法:
  python voice_test.py build  --in voices.json --out /root/nike/tmp/test.wav
  python voice_test.py split  --in /root/nike/tmp/test.wav --out /root/nike/tmp/split
  python voice_test.py ingest --dir /root/nike/tmp/split --in voices.json
"""
import argparse, json, os, re, shutil, subprocess, sys, time

LIB = "http://127.0.0.1:8091"
GAP_CHAR = 1.5   # 人物之间
GAP_LINE = 0.6   # 同人物不同句


def sh(cmd):
    r = subprocess.run(cmd, shell=isinstance(cmd, str), capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr)


def norm(src, dst, sr=24000):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    rc, out = sh(["ffmpeg", "-y", "-v", "error", "-i", src, "-ar", str(sr), "-ac", "1", dst])
    if rc != 0:
        raise RuntimeError("归一化失败 %s: %s" % (src, out[-300:]))
    return dst


def silence(dur, dst, sr=24000):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    sh(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
        "anullsrc=channel_layout=mono:sample_rate=%d" % sr, "-t", str(dur), dst])
    return dst


def dur_of(p):
    rc, out = sh(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                  "-of", "default=nw=1:nk=1", p])
    try:
        return float(out.strip().splitlines()[0])
    except Exception:
        return 0.0


def build(js, out, sources=None):
    """sources: 可选 {序号: wav路径}，给了就直接拼（单角色 TTS 产物）；不给则要求整条已存在"""
    tmp = os.path.join("/root/nike/tmp", "concat")
    os.makedirs(tmp, exist_ok=True)
    items = []
    prev = None
    listfile = os.path.join(tmp, "list.txt")
    with open(listfile, "w") as f:
        for i, v in enumerate(js["voices"]):
            if prev is not None:
                g = GAP_CHAR if v["char"] != prev else GAP_LINE
                s = silence(g, os.path.join(tmp, "s%d.wav" % i))
                f.write("file '%s'\n" % s)
            src = (sources or {}).get(str(i))
            if src:
                n = norm(src, os.path.join(tmp, "n%d.wav" % i))
            else:
                raise RuntimeError("缺少第 %d 句音频（sources）" % i)
            f.write("file '%s'\n" % n)
            items.append((v["char"], dur_of(n)))
            prev = v["char"]
    rc, o = sh(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
                "-i", listfile, "-c", "copy", out])
    if rc != 0:
        raise RuntimeError("拼接失败: " + o[-300:])
    return out, items


def split(wav, outdir, noise="-35dB", minlen=0.9):
    """silencedetect 切点 → 按顺序裁段"""
    os.makedirs(outdir, exist_ok=True)
    rc, out = sh(["ffmpeg", "-v", "info", "-i", wav, "-af",
                  "silencedetect=noise=%s:d=%.2f" % (noise, minlen), "-f", "null", "-"])
    starts = [float(x) for x in re.findall(r"silence_start: ([0-9.]+)", out)]
    ends = [float(x) for x in re.findall(r"silence_end: ([0-9.]+)", out)]
    total = dur_of(wav)
    segs = []
    cur = 0.0
    for s in starts:
        if s - cur > 0.2:
            segs.append((cur, s))
        # 跳过这段静音
        e = next((e for e in ends if e > s), s)
        cur = e
    if total - cur > 0.2:
        segs.append((cur, total))
    files = []
    for i, (s, e) in enumerate(segs, 1):
        dst = os.path.join(outdir, "seg%02d.wav" % i)
        sh(["ffmpeg", "-y", "-v", "error", "-i", wav, "-ss", "%.3f" % s,
            "-to", "%.3f" % e, "-ar", "24000", "-ac", "1", dst])
        files.append((dst, e - s))
    return files, segs


def ingest(outdir, js):
    import requests
    made = []
    for i, v in enumerate(js["voices"], 1):
        p = os.path.join(outdir, "seg%02d.wav" % i)
        if not os.path.exists(p):
            made.append((v["char"], None, "MISS"))
            continue
        r = requests.post(LIB + "/ingest", json={
            "path": p, "kind": "voice", "name": v["char"],
            "tags": "测试片,%s" % v["line"][:12], "provider": "tts_test",
            "prompt": v["line"], "score": 0.0}, timeout=60).json()
        aid = r["asset"]["id"]
        requests.post(LIB + "/link", json={
            "src": "character:%s:v1" % v["char"], "dst": aid, "rel": "uses_voice"}, timeout=30)
        made.append((v["char"], aid, "%.2fs" % dur_of(p)))
    return made


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("--in", dest="inp", default="")
    ap.add_argument("--json", dest="jsf", default="")
    ap.add_argument("--out", default="/root/nike/tmp/test.wav")
    ap.add_argument("--dir", default="/root/nike/tmp/split")
    ap.add_argument("--src", default="")  # 逗号分隔 wav 列表，按句序
    a = ap.parse_args()
    js = json.load(open(a.jsf or a.inp, encoding="utf-8"))
    if a.cmd == "build":
        srcs = {}
        if a.src:
            for i, p in enumerate(a.src.split(",")):
                srcs[str(i)] = p
        out, items = build(js, a.out, srcs)
        print("BUILT", out, "%.1fs" % dur_of(out), "句数", len(items))
    elif a.cmd == "split":
        files, segs = split(a.inp, a.dir)
        print("SEGS", len(files))
        for i, (p, d) in enumerate(files):
            name = js["voices"][i]["char"] if i < len(js["voices"]) else "?"
            print("  %s <- %s  %.2fs" % (name, os.path.basename(p), d))
    elif a.cmd == "ingest":
        for row in ingest(a.dir, js):
            print("  ", row)
    else:
        print("unknown", a.cmd)


if __name__ == "__main__":
    main()
