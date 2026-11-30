# -*- coding: utf-8 -*-
"""尼可短剧一条线 · 云端生产智能体（容器内常驻）

职责：把「一集」拆成「一镜」任务，无人值守跑完、自愈、合并、出报告。
  · SQLite 状态机：job(集) / task(镜)，断点续跑，失败重试
  · 单 worker 顺序提交（单卡本串行，避免抢显存）
  · 看门狗：ComfyUI 探活重启、单镜超时中断重排
  · 控制面：127.0.0.1:8090 JSON API（本地 nikectl.py 调用）
  · 产物：/root/nike/out/epNN/shotNN.mp4 + epNN.mp4 + report.md
"""
import json, os, shutil, sqlite3, subprocess, sys, threading, time, traceback, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, "/root/nike")
import requests
import graphs

BASE = "http://127.0.0.1:8188"
INPUT = "/root/ComfyUI/input/nike"
OUT = "/root/nike/out"
DB = "/root/nike/nike.db"
LOG = "/root/nike/agent.log"
MODULE = "/root/nike/ep01.py"
COMFY_START = ("source /root/miniconda3/etc/profile.d/conda.sh && cd /root/ComfyUI/ && "
               "conda activate comfyui; python main.py --enable-cors-header --enable-manager "
               "--listen 0.0.0.0 --mmap-torch-files --disable-pinned-memory --use-sage-attention")
POLL = 8
SHOT_TIMEOUT = 1500
MAX_TRIES = 3


def log(*a):
    s = time.strftime("%m-%d %H:%M:%S ") + " ".join(str(x) for x in a)
    print(s, flush=True)
    with open(LOG, "a") as f:
        f.write(s + "\n")


# ---------------- DB ----------------
def db():
    c = sqlite3.connect(DB, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def init_db():
    with db() as c:
        c.execute("""create table if not exists jobs(
            id integer primary key, ep int, stage text, total int, done int,
            created text, updated text, note text)""")
        c.execute("""create table if not exists tasks(
            job int, shot int, status text, tries int, prompt_id text,
            file text, secs real, err text, updated text,
            primary key(job, shot))""")
        c.execute("""create table if not exists assets(
            name text primary key, sha text, ver text, updated text)""")


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def q(sql, *a):
    with db() as c:
        return c.execute(sql, a).fetchall()


def ex(sql, *a):
    with db() as c:
        c.execute(sql, a)


# ---------------- 素材 ----------------
def load_ep():
    import importlib.util
    spec = importlib.util.spec_from_file_location("epmod", MODULE)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def rel(p):
    """本机绝对路径 → 容器 input 相对名"""
    name = os.path.basename(str(p).replace("\\", "/"))
    dst = os.path.join(INPUT, name)
    if not os.path.exists(dst):
        raise RuntimeError("素材缺失: %s" % dst)
    return "nike/" + name


# ---------------- Comfy --------------
def comfy_up():
    try:
        return requests.get(BASE + "/system_stats", timeout=8).status_code == 200
    except Exception:
        return False


def restart_comfy():
    log("WARN ComfyUI 无响应，重启")
    subprocess.run(["screen", "-S", "sd", "-X", "quit"], timeout=30)
    time.sleep(3)
    subprocess.Popen(["screen", "-dmS", "sd", "bash", "-lc", COMFY_START],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(40):
        time.sleep(3)
        if comfy_up():
            log("ComfyUI 已恢复")
            return True
    log("ERROR ComfyUI 重启失败")
    return False


def submit(graph):
    r = requests.post(BASE + "/prompt", json={"prompt": graph},
                      timeout=60)
    if r.status_code != 200:
        raise RuntimeError("提交失败 %s %s" % (r.status_code, r.text[:900]))
    j = r.json()
    if j.get("node_errors"):
        raise RuntimeError("图校验失败 %s" % json.dumps(j["node_errors"], ensure_ascii=False)[:900])
    return j["prompt_id"]


def history(pid):
    try:
        return requests.get(BASE + "/history/" + pid, timeout=30).json().get(pid)
    except Exception:
        return None


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                        "-show_entries", "stream=nb_frames,duration", "-of", "json", path],
                       capture_output=True, text=True)
    try:
        s = json.loads(r.stdout)["streams"][0]
        return int(s.get("nb_frames") or 0), float(s.get("duration") or 0)
    except Exception:
        return 0, 0.0


def has_audio(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0",
                        "-show_entries", "stream=codec_name", "-of", "json", path],
                       capture_output=True, text=True)
    return '"codec_name"' in r.stdout


def grab(hist, dst, expect_frames):
    for node_out in (hist.get("outputs") or {}).values():
        for items in node_out.values():
            if not isinstance(items, list):
                continue
            for it in items:
                if not isinstance(it, dict) or not str(it.get("filename", "")).lower().endswith((".mp4", ".webm", ".mov")):
                    continue
                data = requests.get(BASE + "/view", params={
                    "filename": it["filename"],
                    "subfolder": it.get("subfolder", ""),
                    "type": it.get("type", "output")}, timeout=600)
                data.raise_for_status()
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(dst, "wb") as f:
                    f.write(data.content)
                frames, dur = probe(dst)
                if frames and abs(frames - expect_frames) > 2:
                    raise RuntimeError("帧数不符 %s != %s" % (frames, expect_frames))
                if not has_audio(dst):
                    raise RuntimeError("缺少音轨")
                return dst
    raise RuntimeError("无视频产物")


# ---------------- 单镜 --------------
def run_shot(job, shot, cfg):
    ep = load_ep()
    s = ep.SHOTS[shot - 1]
    images = [rel(p) for p in s["images"]]
    audio = rel(ep.AU[s["speaker"]]) if s.get("speaker") else None
    prefix = "nike/ep%02d_shot%02d" % (job["ep"], shot)
    graph, length = graphs.build_shot(
        prompt=s["prompt"], image_files=images, audio_file=audio,
        width=cfg["width"], height=cfg["height"], seconds=s["duration"],
        seed=cfg["seed"] + job["ep"] * 10000 + shot * 7, steps=cfg["steps"],
        hd=cfg["hd"], face=cfg["face"],
        face_count=max(1, min(4, len(images) - 1)),
        hd_megapixels=cfg["hd_mp"], prefix=prefix)
    pid = submit(graph)
    ex("update tasks set status='RUNNING',prompt_id=?,updated=?,tries=tries+1 where job=? and shot=?",
       pid, now(), job["id"], shot)
    t0 = time.time()
    while True:
        if time.time() - t0 > SHOT_TIMEOUT:
            requests.post(BASE + "/interrupt", timeout=20)
            raise RuntimeError("单镜超时 %ds" % SHOT_TIMEOUT)
        h = history(pid)
        if h:
            st = h["status"]["status_str"]
            if st == "success":
                dst = os.path.join(OUT, "ep%02d" % job["ep"], "shot%02d.mp4" % shot)
                grab(h, dst, length)
                return dst, time.time() - t0
            if st == "error":
                msg = "unknown"
                for m in h["status"]["messages"]:
                    if m[0] == "execution_error":
                        msg = "node%s %s: %s" % (m[1].get("node_id"), m[1].get("node_type"),
                                                 m[1].get("exception_message", "")[:300])
                raise RuntimeError(msg)
        time.sleep(POLL)


def merge(job):
    epdir = os.path.join(OUT, "ep%02d" % job["ep"])
    shots = sorted(f for f in os.listdir(epdir) if f.endswith(".mp4") and f.startswith("shot"))
    lst = os.path.join(epdir, "concat.txt")
    with open(lst, "w") as f:
        for s in shots:
            f.write("file '%s'\n" % os.path.join(epdir, s))
    out = os.path.join(epdir, "ep%02d.mp4" % job["ep"])
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
                        "-i", lst, "-c", "copy", out], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("合并失败 %s" % r.stderr[:300])
    return out, len(shots)


def report(job):
    epdir = os.path.join(OUT, "ep%02d" % job["ep"])
    rows = q("select * from tasks where job=? order by shot", job["id"])
    lines = ["# EP%02d 生产报告" % job["ep"], "",
             "| 镜 | 状态 | 尝试 | 秒 | 备注 |", "|---|---|---|---|---|"]
    for r in rows:
        lines.append("| %02d | %s | %d | %.0f | %s |" % (r["shot"], r["status"], r["tries"],
                                                         r["secs"] or 0, (r["err"] or "").replace("|", "/")[:120]))
    ok = sum(1 for r in rows if r["status"] == "DONE")
    total = sum(r["secs"] or 0 for r in rows)
    lines += ["", "完成 %d/%d 镜，生成耗时 %.1f 分钟" % (ok, len(rows), total / 60)]
    p = os.path.join(epdir, "report.md")
    os.makedirs(epdir, exist_ok=True)
    with open(p, "w") as f:
        f.write("\n".join(lines))
    return p


# ---------------- 调度 --------------
STOP = False
BUSY = {"shot": None, "t0": 0}


def worker():
    global STOP
    last_probe = 0
    while not STOP:
        try:
            if time.time() - last_probe > 30:
                last_probe = time.time()
                if not comfy_up():
                    restart_comfy()
            job = q("select * from jobs where stage='RUNNING' order by id limit 1")
            if not job:
                time.sleep(5); continue
            job = dict(job[0])
            cfg = json.loads(job["note"])
            nxt = q("select * from tasks where job=? and status in ('PENDING','RETRY') and tries<? "
                    "order by shot limit 1", job["id"], MAX_TRIES)
            if not nxt:
                left = q("select count(*) c from tasks where job=? and status!='DONE'", job["id"])[0]["c"]
                if left == 0:
                    ex("update jobs set stage='MERGING',updated=? where id=?", now(), job["id"])
                else:
                    ex("update jobs set stage='DONE',updated=? where id=?", now(), job["id"])
                    report(job)
                continue
            t = dict(nxt[0])
            BUSY["shot"] = t["shot"]; BUSY["t0"] = time.time()
            log("JOB%d 开跑 镜%02d (尝试%d)" % (job["ep"], t["shot"], t["tries"] + 1))
            try:
                dst, secs = run_shot(job, t["shot"], cfg)
                ex("update tasks set status='DONE',file=?,secs=?,err='',updated=? where job=? and shot=?",
                   dst, secs, now(), job["id"], t["shot"])
                done = q("select count(*) c from tasks where job=? and status='DONE'", job["id"])[0]["c"]
                ex("update jobs set done=?,updated=? where id=?", done, now(), job["id"])
                log("JOB%d 镜%02d 完成 %.0fs" % (job["ep"], t["shot"], secs))
            except Exception as e:
                msg = str(e)[:400]
                log("JOB%d 镜%02d 失败: %s" % (job["ep"], t["shot"], msg))
                ntry = t["tries"] + 1
                status = "FAILED" if ntry >= MAX_TRIES else "RETRY"
                ex("update tasks set status=?,err=?,updated=? where job=? and shot=?",
                   status, msg, now(), job["id"], t["shot"])
                if "out of memory" in msg.lower() or "OOM" in msg:
                    cfg["hd_mp"] = max(0.6, cfg["hd_mp"] - 0.2)
                    if ntry >= 2:
                        cfg["face"] = False
                    ex("update jobs set note=? where id=?", json.dumps(cfg), job["id"])
                    log("降档重试 hd_mp=%.1f face=%s" % (cfg["hd_mp"], cfg["face"]))
            finally:
                BUSY["shot"] = None; BUSY["t0"] = 0
            # 合并
            job2 = dict(q("select * from jobs where id=? limit 1", job["id"])[0])
            if job2["stage"] == "MERGING":
                try:
                    out, n = merge(job2)
                    report(job2)
                    ex("update jobs set stage='DONE',updated=? where id=?", now(), job["id"])
                    log("JOB%d 合并完成 %s (%d 镜)" % (job2["ep"], out, n))
                except Exception as e:
                    ex("update jobs set stage='FAILED',updated=? where id=?", now(), job["id"])
                    log("合并失败 %s" % e)
        except Exception:
            log("worker 异常\n" + traceback.format_exc()[-500:])
            time.sleep(10)


# ---------------- HTTP ----------------
def status_payload():
    jobs = [dict(r) for r in q("select * from jobs order by id")]
    tasks = [dict(r) for r in q("select * from tasks order by job desc, shot")]
    return {"comfy": comfy_up(), "busy": BUSY["shot"],
            "elapsed": round(time.time() - BUSY["t0"]) if BUSY["shot"] else 0,
            "jobs": jobs, "tasks": tasks}


class H(BaseHTTPRequestHandler):
    def _send(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False, indent=1).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass

    def do_GET(self):
        p = urllib.parse.urlparse(self.path)
        if p.path == "/status":
            return self._send(status_payload())
        if p.path == "/log":
            n = int(urllib.parse.parse_qs(p.query).get("n", ["40"])[0])
            try:
                lines = open(LOG).read().splitlines()[-n:]
            except Exception:
                lines = []
            return self._send({"lines": lines})
        self._send({"err": "unknown"}, 404)

    def do_POST(self):
        global STOP
        p = urllib.parse.urlparse(self.path)
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        if p.path == "/jobs":
            ep = int(body.get("ep", 1))
            shots = body.get("shots") or list(range(1, 16))
            cfg = {"width": body.get("width", 480), "height": body.get("height", 864),
                   "steps": body.get("steps", 6), "seed": body.get("seed", 0),
                   "hd": body.get("hd", True), "face": body.get("face", True),
                   "hd_mp": body.get("hd_mp", 1.0)}
            with db() as c:
                jid = c.execute("select coalesce(max(id),0)+1 from jobs").fetchone()[0]
                c.execute("insert into jobs(id,ep,stage,total,done,created,updated,note) values(?,?,?,?,0,?,?,?)",
                          (jid, ep, "RUNNING", len(shots), now(), now(), json.dumps(cfg)))
                for s in shots:
                    old = c.execute("select status from tasks where job=? and shot=?", (jid, s)).fetchone()
                    if old:
                        continue
                    c.execute("insert into tasks(job,shot,status,tries,secs,err,updated) values(?,?,'PENDING',0,0,'',?)",
                              (jid, s, now()))
            return self._send({"ok": True, "job": jid})
        if p.path == "/stop":
            STOP = True
            return self._send({"ok": True})
        self._send({"err": "unknown"}, 404)


def main():
    os.makedirs(OUT, exist_ok=True)
    init_db()
    threading.Thread(target=worker, daemon=True).start()
    log("agent 启动 端口8090  db=%s" % DB)
    ThreadingHTTPServer(("127.0.0.1", 8090), H).serve_forever()


if __name__ == "__main__":
    main()
