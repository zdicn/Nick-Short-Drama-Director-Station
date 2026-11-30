# -*- coding: utf-8 -*-
"""尼可短剧生产线 · 阶段门禁调度器（长片/多集）

原则：阶段严格按序，前一段不是「完成/跳过」就不许进下一段。
  状态: 0 未开始 / 1 进行中 / 2 完成 / 3 阻塞 / 9 跳过
  批量: 按阶段批处理（一次只热一类模型），每 BATCH 集一组，兼顾吞吐与可见进度

用法:
  python pipeline.py status
  python pipeline.py next
  python pipeline.py run --ep 1 --stage video
  python pipeline.py auto --limit 10        # 按门禁自动推进一批
  python pipeline.py dirty --ep 1 --from script
"""
import argparse, json, os, shutil, subprocess, sys, time

ROOT = "/root/nike/projects"
STAGES = ("script", "image", "audio", "video", "publish")
DONE = (2, 9)
AGENT = "http://127.0.0.1:8090"
LIB = "http://127.0.0.1:8091"
OUT = "/root/nike/out"


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def pdir(name):
    return os.path.join(ROOT, name)


def load(name):
    with open(os.path.join(pdir(name), "project.json"), encoding="utf-8") as f:
        return json.load(f)


def save(name, p):
    p["updated"] = now()
    tmp = os.path.join(pdir(name), "project.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(p, f, ensure_ascii=False, indent=2)
    os.replace(tmp, os.path.join(pdir(name), "project.json"))


def ep_of(p, no):
    for e in p["episodes"]:
        if e["no"] == no:
            return e
    raise KeyError("ep %s 不存在" % no)


def gate(p, no, stage):
    """返回 (允许?, 原因)"""
    e = ep_of(p, no)
    i = STAGES.index(stage)
    for prev in STAGES[:i]:
        st = e["stages"].get(prev, 0)
        if st not in DONE:
            return False, "前置阶段 %s 未完成（状态 %s）" % (prev, st)
    return True, "ok"


def dirty(name, no, frm):
    """某阶段重跑：它自己和下游全部置 0，避免用过期产物出片"""
    p = load(name)
    e = ep_of(p, no)
    i = STAGES.index(frm)
    for s in STAGES[i:]:
        e["stages"][s] = 0
    for s in STAGES[:i]:
        pass
    save(name, p)
    return e["stages"]


def epdir(name, no):
    return os.path.join(pdir(name), "ep%02d" % no)


# ---------- 各阶段执行 ----------
def do_script(name, no):
    """LLM 阶段：无 key 时只验收人工产物。产出 script.md + shots.json"""
    d = epdir(name, no)
    shots = os.path.join(d, "shots.json")
    if not os.path.exists(shots):
        return 3, "缺 shots.json（需 LLM 或人工稿）"
    js = json.load(open(shots, encoding="utf-8"))
    import re
    bad = []
    for i, s in enumerate(js, 1):
        n = len(s.get("assets", []))
        idx = [int(x) for x in re.findall(r"<Picture (\d+)>", str(s.get("prompt", "")))]
        refs = max(idx) if idx else 0
        if refs and refs != n:
            bad.append("镜%02d 引用图 %d != 挂图 %d" % (i, refs, n))
        if s.get("duration", 0) > 12:
            bad.append("镜%02d 超 12s" % i)
    if bad:
        return 3, "; ".join(bad[:5])
    return 2, "%d 镜通过结构校验" % len(js)


def do_image(name, no):
    """资产阶段：按 shots.json 收集角色/场景，查资产库是否齐"""
    import requests
    d = epdir(name, no)
    shots = json.load(open(os.path.join(d, "shots.json"), encoding="utf-8"))
    need = sorted({a.split(":")[1] for s in shots for a in s.get("assets", []) if a.startswith("character:")})
    miss = []
    for k in need:
        r = requests.get(LIB + "/assets", params={"q": k}).json()
        if not any(a["kind"] == "character" and a["name"] == k and a["status"] == "approved" for a in r):
            miss.append(k)
    if miss:
        return 3, "缺角色资产: " + ",".join(miss)
    lock = {"ep": no, "assets": need, "frozen": now()}
    with open(os.path.join(d, "assets.lock.json"), "w", encoding="utf-8") as f:
        json.dump(lock, f, ensure_ascii=False, indent=2)
    return 2, "资产齐 %d 个，已冻结" % len(need)


def do_audio(name, no):
    """A 音画一体 → 跳过；B 先配音 → 需要台词 wav 齐"""
    d = epdir(name, no)
    shots = json.load(open(os.path.join(d, "shots.json"), encoding="utf-8"))
    voiced = [s for s in shots if s.get("speaker")]
    if not voiced:
        return 9, "无台词镜，跳过"
    ad = os.path.join(d, "audio")
    if not os.path.isdir(ad) or not os.listdir(ad):
        return 9, "音画一体模式（H3 原生出声），跳过独立配音"
    return 2, "独立配音 %d 个 wav" % len(os.listdir(ad))


def do_video(name, no):
    """把该集全部镜提交给出片智能体，等 job 完成"""
    import requests
    d = epdir(name, no)
    shots = json.load(open(os.path.join(d, "shots.json"), encoding="utf-8"))
    want = list(range(1, len(shots) + 1))
    st = requests.get(AGENT + "/status", timeout=30).json()
    job = None
    for j in st["jobs"]:
        if j["ep"] == no and j["stage"] in ("RUNNING", "MERGING", "DONE"):
            job = j
    if job is None:
        r = requests.post(AGENT + "/jobs", json={"ep": no, "shots": want, "steps": 6}, timeout=60).json()
        job = {"id": r["job"], "done": 0, "total": len(want)}
    t0 = time.time()
    while time.time() - t0 < 6 * 3600:
        st = requests.get(AGENT + "/status", timeout=30).json()
        jj = [j for j in st["jobs"] if j["id"] == job["id"]][0]
        if jj["stage"] == "DONE":
            return 2, "%d/%d 镜完成" % (jj["done"], jj["total"])
        if jj["stage"] == "FAILED":
            return 3, "有镜失败，见 report.md"
        time.sleep(30)
    return 3, "超时"


def do_publish(name, no):
    d = epdir(name, no)
    src = os.path.join(OUT, "ep%02d" % no, "ep%02d.mp4" % no)
    if not os.path.exists(src):
        return 3, "缺成片"
    dst = os.path.join(d, "out")
    os.makedirs(dst, exist_ok=True)
    shutil.copy2(src, os.path.join(dst, "ep%02d.mp4" % no))
    cover = os.path.join(dst, "cover.png")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", src, "-vf", "select=eq(n\\,0)",
                    "-frames:v", "1", cover])
    return 2, "成片+封面已归档"


RUN = {"script": do_script, "image": do_image, "audio": do_audio,
       "video": do_video, "publish": do_publish}


def run_stage(name, no, stage, force=False):
    p = load(name)
    ok, why = gate(p, no, stage)
    if not ok and not force:
        print("拒跑 ep%02d %s：%s" % (no, stage, why))
        return 3
    e = ep_of(p, no)
    e["stages"][stage] = 1
    save(name, p)
    print(">> ep%02d %s 开始" % (no, stage))
    try:
        code, msg = RUN[stage](name, no)
    except Exception as ex:
        code, msg = 3, str(ex)[:200]
    p = load(name)
    ep_of(p, no)["stages"][stage] = code
    save(name, p)
    print("<< ep%02d %s -> %s : %s" % (no, stage, code, msg))
    return code


def plan(name, limit=10):
    """按门禁生成下一批任务：优先把「同一阶段」的集攒批，减少模型切换"""
    p = load(name)
    out = []
    for stage in STAGES:
        for e in p["episodes"]:
            ok, _ = gate(p, e["no"], stage)
            if ok and e["stages"].get(stage, 0) in (0, 3):
                out.append((e["no"], stage))
        if len(out) >= limit:
            break
    return out[:limit]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("--proj", default="xinzhen")
    ap.add_argument("--ep", type=int, default=1)
    ap.add_argument("--stage", default="video")
    ap.add_argument("--from", dest="frm", default="script")
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    if a.cmd == "status":
        p = load(a.proj)
        print("%s | skill=%s" % (p["title"], p.get("skill")))
        for e in p["episodes"]:
            print(" ep%02d %-22s %s" % (e["no"], e["name"][:22],
                  " ".join("%s=%s" % (s, e["stages"].get(s, 0)) for s in STAGES)))
    elif a.cmd == "next":
        for no, st in plan(a.proj, a.limit):
            print("ep%02d %s" % (no, st))
    elif a.cmd == "run":
        run_stage(a.proj, a.ep, a.stage, a.force)
    elif a.cmd == "auto":
        for no, st in plan(a.proj, a.limit):
            run_stage(a.proj, no, st)
    elif a.cmd == "dirty":
        print(json.dumps(dirty(a.proj, a.ep, a.frm), ensure_ascii=False))


if __name__ == "__main__":
    main()
