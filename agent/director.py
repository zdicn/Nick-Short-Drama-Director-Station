# -*- coding: utf-8 -*-
"""导演台：项目 / 镜头 / 素材槽 / 队列 / 分段与合并。

数据与 studio.db 共用，表名统一 dir_ 前缀，不碰 novels/eps/shots/assets。
真出片由 studio 注入 runner（project, shot) -> 分段 mp4 路径；未注入时只能演练。
"""
import json
import os
import re
import sqlite3
import subprocess
import threading
import time
import urllib.parse
import urllib.request

ROOT = "/root/nike"
DBP = os.path.join(ROOT, "studio.db")
OUT = os.path.join(ROOT, "out", "director")
FPS = 24
IMG_EXT = (".png", ".jpg", ".jpeg", ".webp")

RUNNER = None
_LOCK = threading.Lock()


def set_runner(fn):
    global RUNNER
    RUNNER = fn


def db():
    con = sqlite3.connect(DBP, timeout=30)
    con.row_factory = sqlite3.Row
    return con


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def log(msg):
    try:
        con = db()
        con.execute("INSERT INTO logs(ts,msg) VALUES(?,?)", (now(), "[dir] " + msg))
        con.commit()
        con.close()
    except Exception:
        pass
    print("[dir]", msg, flush=True)


DEFAULT_META = {
    "fps": FPS,
    "aspect": "9:16",
    "mp": 0.4,
    "width": 480,
    "height": 832,
    "audio": "reference",          # reference | generate | silent
    "cont": {"on": True, "frames": 22},
    "adv": {
        "cfg": 1.0, "steps": 25, "sampler": "res_multistep", "scheduler": "simple",
        "shift_video": 12, "shift_audio": 3,
        "clear_vram": True, "export_src": False,
    },
}


def init():
    os.makedirs(OUT, exist_ok=True)
    con = db()
    con.executescript("""
    CREATE TABLE IF NOT EXISTS dir_projects(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT,
        novel_id INT DEFAULT 0, ep_id INT DEFAULT 0, meta TEXT DEFAULT '{}', created TEXT, updated TEXT);
    CREATE TABLE IF NOT EXISTS dir_shots(id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INT, ord INT,
        title TEXT, prompt TEXT DEFAULT '', negative TEXT DEFAULT '', dur REAL DEFAULT 5,
        continuity INT DEFAULT 1, run_enabled INT DEFAULT 1, status TEXT DEFAULT 'idle',
        video TEXT DEFAULT '', img TEXT DEFAULT '', note TEXT DEFAULT '', updated TEXT);
    CREATE TABLE IF NOT EXISTS dir_slots(id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INT,
        shot_id INT DEFAULT 0, kind TEXT, idx INT, path TEXT DEFAULT '', asset_id INT DEFAULT 0);
    CREATE TABLE IF NOT EXISTS dir_tasks(id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INT, mode TEXT,
        selection TEXT DEFAULT '[]', dry INT DEFAULT 1, status TEXT DEFAULT 'queued', progress INT DEFAULT 0,
        note TEXT DEFAULT '', log TEXT DEFAULT '', result TEXT DEFAULT '{}', cancel INT DEFAULT 0,
        created TEXT, updated TEXT);
    CREATE INDEX IF NOT EXISTS ix_dir_shots ON dir_shots(project_id, ord);
    CREATE INDEX IF NOT EXISTS ix_dir_slots ON dir_slots(project_id, shot_id);
    CREATE TABLE IF NOT EXISTS dir_registry(id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id INT,
        key TEXT, label TEXT, idx INT, path TEXT DEFAULT '', asset_id INT DEFAULT 0, code TEXT DEFAULT '',
        created TEXT, updated TEXT, UNIQUE(novel_id,key));
    """)
    con.commit()
    have = {r[1] for r in con.execute("PRAGMA table_info(dir_registry)")}
    if "code" not in have:
        con.execute("ALTER TABLE dir_registry ADD COLUMN code TEXT DEFAULT ''")
    con.commit()
    con.close()


PREFIX = {"character": "TP", "scene": "TP", "prop": "TP", "voice": "BM", "video": "MP"}


def _next_code(con, nid, kind):
    """编号分域：图 TP-001、声音 BM-001、成片 MP-001，各自从 1 连续，不混段。"""
    pre = PREFIX.get(kind, "TP")
    mx = 0
    for r in con.execute("SELECT code FROM dir_registry WHERE novel_id=? AND code LIKE ?",
                         (nid, pre + "-%")):
        try:
            mx = max(mx, int((r[0] or "").split("-")[1]))
        except Exception:
            pass
    return "%s-%03d" % (pre, mx + 1)


def _fill_codes(nid):
    """老数据补编号：按 idx 顺序、按资产类型分域补，补过的不动。"""
    con = db()
    kinds = {int(a["id"]): (a["kind"] or "character")
             for a in con.execute("SELECT id,kind FROM assets WHERE novel_id=?", (nid,))}
    rows = [dict(r) for r in con.execute(
        "SELECT id,idx,code,asset_id,key FROM dir_registry WHERE novel_id=? ORDER BY idx", (nid,))]
    mx = {}
    for r in rows:
        if r["code"]:
            try:
                p = r["code"].split("-")[0]
                mx[p] = max(mx.get(p, 0), int(r["code"].split("-")[1]))
            except Exception:
                pass
    for r in rows:
        if r["code"]:
            continue
        kind = kinds.get(int(r["asset_id"] or 0), "character")
        if ":var:" in (r["key"] or ""):
            kind = "character"
        pre = PREFIX.get(kind, "TP")
        mx[pre] = mx.get(pre, 0) + 1
        con.execute("UPDATE dir_registry SET code=?,updated=? WHERE id=?",
                    ("%s-%03d" % (pre, mx[pre]), now(), r["id"]))
    con.commit()
    con.close()


def registry(nid):
    _fill_codes(nid)
    con = db()
    rows = [dict(r) for r in con.execute(
        "SELECT * FROM dir_registry WHERE novel_id=? ORDER BY idx", (nid,))]
    ids = [int(r["asset_id"]) for r in rows if r["asset_id"]]
    ast = {}
    use = {}
    if ids:
        q = "SELECT id,kind,name,locked,status FROM assets WHERE id IN (%s)" % ",".join("?" * len(ids))
        for a in con.execute(q, ids):
            ast[int(a["id"])] = dict(a)
        con.close()
        con = db()
        pids = [int(p["id"]) for p in con.execute("SELECT id FROM dir_projects WHERE novel_id=?", (nid,))]
        if pids:
            q = ("SELECT path, COUNT(DISTINCT shot_id) c FROM dir_slots WHERE path!='' "
                 "AND project_id IN (%s) GROUP BY path" % ",".join("?" * len(pids)))
            for row in con.execute(q, pids):
                try:
                    use[str(row[0])] = int(row[1] or 0)
                except Exception:
                    continue
    con.close()
    for r in rows:
        a = ast.get(int(r["asset_id"] or 0)) or {}
        k = a.get("kind")
        if not k:
            key = r.get("key") or ""
            k = "video" if key.startswith("shot:") else ("voice" if key.startswith("voice:") else "character")
        r["kind"] = k
        r["asset_name"] = a.get("name") or ""
        r["locked"] = int(a.get("locked") or 0)
        r["status"] = a.get("status") or ""
        r["used"] = use.get(str(r["path"]), 0)
        r["has_img"] = bool(r["path"])
    return rows


FLOOR = {"character": 1, "scene": 100, "prop": 200}


def registry_add(nid, key, label, path, asset_id=0, kind="character"):
    """全局素材编号：同一 key 永远用同一个号；新状态才占新号，绝不覆盖旧号。
    人物从 image1 连续排，场景从 100、道具从 200 起，互不插队。"""
    con = db()
    row = con.execute("SELECT * FROM dir_registry WHERE novel_id=? AND key=?", (nid, key)).fetchone()
    if row:
        if path and path != row["path"]:
            con.execute("UPDATE dir_registry SET path=?, label=?, updated=? WHERE id=?",
                        (path, label, now(), row["id"]))
            con.commit()
        con.close()
        d = dict(row)
        d["path"] = path or d["path"]
        d["reused"] = True
        return d
    floor = FLOOR.get(kind, 1)
    used = {int(r["idx"]) for r in con.execute("SELECT idx FROM dir_registry WHERE novel_id=?", (nid,))}
    i = floor
    while i in used:
        i += 1
    code = _next_code(con, nid, kind)
    cur = con.execute("INSERT INTO dir_registry(novel_id,key,label,idx,path,asset_id,code,created,updated) "
                      "VALUES(?,?,?,?,?,?,?,?,?)",
                      (nid, key, label, i, path, asset_id, code, now(), now()))
    con.commit()
    con.close()
    return {"idx": i, "code": code, "key": key, "label": label, "path": path,
            "asset_id": asset_id, "reused": False}


def registry_ensure(nid):
    """按资产表的既有顺序（提取时就按戏份排好，主角在前）依次占号。"""
    con = db()
    rows = [dict(r) for r in con.execute(
        "SELECT id,kind,name,single,portrait,voice FROM assets WHERE novel_id=? ORDER BY id", (nid,))]
    con.close()
    out = []
    for a in rows:
        img = a["single"]        # 只登记“出图完成”的资产；只上传了参考图的还没资格占号
        if not img:
            continue
        reg = registry_add(nid, "asset:%d" % a["id"], a["name"], img, a["id"], a["kind"])
        reg["kind"] = a["kind"]
        out.append(reg)
        if a.get("voice"):
            v = registry_add(nid, "voice:%d" % a["id"], "%s·音色" % a["name"], a["voice"], a["id"], "voice")
            v["kind"] = "voice"
            out.append(v)
    return out


# ---------- 小工具 ----------

def _j(raw, d=None):
    if not raw:
        return d if d is not None else {}
    try:
        return json.loads(raw)
    except Exception:
        return d if d is not None else {}


def _deep(a, b):
    if not isinstance(a, dict) or not isinstance(b, dict):
        return b
    out = dict(a)
    for k, v in b.items():
        out[k] = _deep(a.get(k), v) if isinstance(v, dict) else v
    return out


def meta_of(row):
    m = _deep(DEFAULT_META, _j(row["meta"] if row is not None else None, {}))
    for k in ("width", "height"):
        m[k] = int(m.get(k) or 0)
    m["mp"] = float(m.get("mp") or 0.4)
    return m


def frames_for(sec):
    """H3 帧数网格：5 + 17k。"""
    f = int(round(max(5.0 / FPS, float(sec or 0)) * FPS))
    if f < 5:
        return 5
    k = int(round((f - 5) / 17.0))
    return max(5, 5 + 17 * k)


SIZES = {
    ("9:16", 0.2): (320, 608), ("9:16", 0.3): (416, 736), ("9:16", 0.4): (480, 832),
    ("9:16", 0.5): (544, 928), ("9:16", 0.6): (576, 1024), ("9:16", 0.7): (640, 1120),
    ("9:16", 0.8): (672, 1184), ("9:16", 1.0): (736, 1344),
    ("16:9", 0.4): (864, 480), ("16:9", 0.6): (1056, 608), ("16:9", 0.8): (1216, 672),
    ("16:9", 1.0): (1376, 768),
    ("1:1", 0.4): (640, 640), ("1:1", 0.6): (768, 768), ("1:1", 0.8): (896, 896),
}


def size_of(m):
    key = (m.get("aspect") or "9:16", round(float(m.get("mp") or 0.4), 2))
    if key in SIZES:
        return SIZES[key]
    if m.get("width") and m.get("height"):
        return int(m["width"]), int(m["height"])
    return 480, 832


# ---------- 读 ----------

def list_projects():
    con = db()
    rows = [dict(r) for r in con.execute("SELECT * FROM dir_projects ORDER BY id DESC")]
    for r in rows:
        r["shots"] = con.execute("SELECT COUNT(*) c FROM dir_shots WHERE project_id=?", (r["id"],)).fetchone()["c"]
        r["done"] = con.execute("SELECT COUNT(*) c FROM dir_shots WHERE project_id=? AND status='done'", (r["id"],)).fetchone()["c"]
        r["meta"] = meta_of(r)
    con.close()
    return rows


def bundle(pid):
    con = db()
    p = con.execute("SELECT * FROM dir_projects WHERE id=?", (pid,)).fetchone()
    if not p:
        con.close()
        return None
    p = dict(p)
    m = meta_of(p)
    p["meta"] = m
    shots = [dict(r) for r in con.execute("SELECT * FROM dir_shots WHERE project_id=? ORDER BY ord", (pid,))]
    slots = [dict(r) for r in con.execute("SELECT * FROM dir_slots WHERE project_id=?", (pid,))]
    assets = [dict(r) for r in con.execute(
        "SELECT id,kind,name,look,ref,portrait,card,single,voice,locked FROM assets WHERE novel_id=? ORDER BY kind,id",
        (p["novel_id"],))] if p["novel_id"] else []
    con.close()

    smap = {}
    for s in slots:
        smap[(s["shot_id"], s["kind"], s["idx"])] = s

    def pack(shot_id):
        g = {}
        for kind, n in (("image", 9), ("video", 3), ("audio", 3)):
            g[kind] = []
            for i in range(1, n + 1):
                row = smap.get((shot_id, kind, i))
                g[kind].append({"idx": i, "path": (row or {}).get("path") or "",
                                "asset_id": (row or {}).get("asset_id") or 0})
        return g

    cont_on = bool(m["cont"]["on"])
    ov = float(m["cont"]["frames"]) / FPS
    end_prev = 0.0
    for i, s in enumerate(shots):
        dur = float(s["dur"] or 5)
        start = end_prev          # 分段各自独立出，合并即首尾相加；连续帧只作出片引导，不剪时间线
        s["start"] = round(start, 3)
        s["end"] = round(start + dur, 3)
        s["frames"] = frames_for(dur)
        end_prev = s["end"]
        s["slots"] = pack(s["id"])
    total = round(end_prev, 3)
    return {"project": p, "shots": shots, "common": pack(0), "total": total,
            "count": len(shots), "run": sum(1 for s in shots if s["run_enabled"]),
            "assets": assets, "out": OUT}


def task_get(tid):
    con = db()
    r = con.execute("SELECT * FROM dir_tasks WHERE id=?", (tid,)).fetchone()
    con.close()
    if not r:
        return None
    d = dict(r)
    d["selection"] = _j(d.get("selection"), [])
    d["result"] = _j(d.get("result"), {})
    return d


def tasks_of(pid):
    con = db()
    rows = [dict(r) for r in con.execute(
        "SELECT * FROM dir_tasks WHERE project_id=? ORDER BY id DESC LIMIT 30", (pid,))]
    con.close()
    for r in rows:
        r["selection"] = _j(r.get("selection"), [])
    return rows


def episodes():
    con = db()
    rows = [dict(r) for r in con.execute(
        """SELECT e.id,e.no,e.title,n.name novel_name,
           (SELECT COUNT(*) FROM shots s WHERE s.ep_id=e.id) shots
           FROM eps e LEFT JOIN novels n ON n.id=e.novel_id ORDER BY e.id""")]
    con.close()
    return rows


# ---------- 写 ----------

def save_project(body):
    pid = int(body.get("id") or 0)
    con = db()
    if pid:
        row = con.execute("SELECT * FROM dir_projects WHERE id=?", (pid,)).fetchone()
        if not row:
            con.close()
            return {"error": "no project"}
        meta = _deep(meta_of(row), body.get("meta") or {})
        name = body.get("name", row["name"])
        con.execute("UPDATE dir_projects SET name=?,novel_id=?,ep_id=?,meta=?,updated=? WHERE id=?",
                    (name, int(body.get("novel_id", row["novel_id"]) or 0),
                     int(body.get("ep_id", row["ep_id"]) or 0),
                     json.dumps(meta, ensure_ascii=False), now(), pid))
        con.commit()
        con.close()
        return {"id": pid}
    meta = _deep(DEFAULT_META, body.get("meta") or {})
    cur = con.execute("INSERT INTO dir_projects(name,novel_id,ep_id,meta,created,updated) VALUES(?,?,?,?,?,?)",
                      (body.get("name") or "导演台项目", int(body.get("novel_id") or 0),
                       int(body.get("ep_id") or 0), json.dumps(meta, ensure_ascii=False), now(), now()))
    pid = cur.lastrowid
    con.commit()
    con.close()
    add_shot(pid, 0)
    return {"id": pid}


def _reord(con, pid):
    for i, r in enumerate(con.execute("SELECT id FROM dir_shots WHERE project_id=? ORDER BY ord,id", (pid,))):
        con.execute("UPDATE dir_shots SET ord=? WHERE id=?", (i, r["id"]))


def add_shot(pid, at=None):
    con = db()
    n = con.execute("SELECT COUNT(*) c FROM dir_shots WHERE project_id=?", (pid,)).fetchone()["c"]
    ordv = n if at is None else max(0, min(int(at), n))
    con.execute("UPDATE dir_shots SET ord=ord+1 WHERE project_id=? AND ord>=?", (pid, ordv))
    cur = con.execute("INSERT INTO dir_shots(project_id,ord,title,prompt,dur,continuity,run_enabled,updated) "
                      "VALUES(?,?,?,?,?,?,?,?)",
                      (pid, ordv, "镜头 %02d" % (ordv + 1), "", 5.0, 1 if ordv else 0, 1, now()))
    sid = cur.lastrowid
    con.commit()
    con.close()
    return sid


def copy_shot(pid, sid):
    con = db()
    s = con.execute("SELECT * FROM dir_shots WHERE id=? AND project_id=?", (sid, pid)).fetchone()
    if not s:
        con.close()
        return {"error": "no shot"}
    con.execute("UPDATE dir_shots SET ord=ord+1 WHERE project_id=? AND ord>?", (pid, s["ord"]))
    cur = con.execute("INSERT INTO dir_shots(project_id,ord,title,prompt,negative,dur,continuity,run_enabled,updated) "
                      "VALUES(?,?,?,?,?,?,?,?,?)",
                      (pid, s["ord"] + 1, s["title"] + " 副本", s["prompt"], s["negative"],
                       s["dur"], s["continuity"], s["run_enabled"], now()))
    nid = cur.lastrowid
    for r in con.execute("SELECT kind,idx,path,asset_id FROM dir_slots WHERE project_id=? AND shot_id=?", (pid, sid)):
        con.execute("INSERT INTO dir_slots(project_id,shot_id,kind,idx,path,asset_id) VALUES(?,?,?,?,?,?)",
                    (pid, nid, r["kind"], r["idx"], r["path"], r["asset_id"]))
    _reord(con, pid)
    con.commit()
    con.close()
    return {"id": nid}


def del_shot(pid, sid):
    con = db()
    con.execute("DELETE FROM dir_shots WHERE id=? AND project_id=?", (sid, pid))
    con.execute("DELETE FROM dir_slots WHERE project_id=? AND shot_id=?", (pid, sid))
    _reord(con, pid)
    con.commit()
    con.close()
    return {"ok": True}


def save_shot(pid, body):
    sid = int(body["id"])
    fields = {}
    for k in ("title", "prompt", "negative", "note"):
        if k in body:
            fields[k] = body[k]
    if "dur" in body:
        fields["dur"] = max(1.0, float(body["dur"]))
    for k in ("continuity", "run_enabled"):
        if k in body:
            fields[k] = 1 if body[k] else 0
    if "img" in body:
        fields["img"] = body["img"]
    con = db()
    if fields:
        q = ",".join("%s=?" % k for k in fields)
        con.execute("UPDATE dir_shots SET %s,updated=? WHERE id=? AND project_id=?" % q,
                    (*fields.values(), now(), sid, pid))
    # 回写剧集：导演台改提示词/时长，shots 表跟着变，真出片用的就是改后的
    pr = con.execute("SELECT ep_id FROM dir_projects WHERE id=?", (pid,)).fetchone()
    sr = con.execute("SELECT ord FROM dir_shots WHERE id=?", (sid,)).fetchone()
    if pr and pr["ep_id"] and sr:
        sets, vals = [], []
        if "prompt" in fields:
            sets.append("prompt=?"); vals.append(fields["prompt"])
        if "dur" in fields:
            sets.append("dur=?"); vals.append(fields["dur"])
        if sets:
            vals += [now(), int(pr["ep_id"]), int(sr["ord"]) + 1]
            con.execute("UPDATE shots SET %s,updated=? WHERE ep_id=? AND no=?" % ",".join(sets), tuple(vals))
    con.commit()
    con.close()
    return {"ok": True}


def _chars_of(pid):
    con = db()
    p = con.execute("SELECT novel_id FROM dir_projects WHERE id=?", (pid,)).fetchone()
    rows = []
    if p and p["novel_id"]:
        rows = [dict(r) for r in con.execute(
            "SELECT id,name,single,portrait,card,ref FROM assets WHERE kind='character' AND novel_id=? ORDER BY locked DESC,id",
            (p["novel_id"],))]
    con.close()
    return rows


def _reg_pick(items, name, kinds):
    name = (name or "").strip()
    if not name:
        return None
    for it in items:
        if it["kind"] in kinds and it["path"] and it["label"] == name:
            return it
    for it in items:
        if it["kind"] in kinds and it["path"] and it["label"].startswith(name + "·"):
            return it
    return None


def _reg_costume(items, name, costume):
    name = (name or "").strip()
    if not costume:
        return _reg_pick(items, name, {"character"})
    key = name + "·" + costume.strip()
    for it in items:
        if it["label"] == key and it["path"]:
            return it
    for it in items:
        if (it["path"] and it["label"].startswith(name + "·")
                and (costume.strip() in it["label"] or it["label"].split("·", 1)[1] in costume)):
            return it
    return _reg_pick(items, name, {"character"})


def bind_from_prompt(pid, sid, prompt, note=None):
    """挂图：有结构化 meta 就按 meta 点名，一个名字查一次表；没有才回退到从提示词文本扫。"""
    con = db()
    p = con.execute("SELECT novel_id FROM dir_projects WHERE id=?", (pid,)).fetchone()
    con.close()
    nid = int((p["novel_id"] if p else 0) or 0)
    items = registry(nid)
    con = db()
    rows = [dict(r) for r in con.execute(
        "SELECT idx,asset_id,path FROM dir_slots WHERE project_id=? AND shot_id=? AND kind='image' AND path<>''",
        (pid, sid))]
    con.close()
    used = {int(r["idx"]) for r in rows}
    bound = {int(r["asset_id"] or 0) for r in rows if r["asset_id"]}
    seen, plan = set(), []

    def add(it):
        if not it or not it["path"]:
            return
        aid = int(it["asset_id"] or 0)
        if aid and aid in seen:
            return
        seen.add(aid)
        plan.append(it)

    segs = []
    for pat in (r"【入画】([^；]*)", r"【画面内容】([^；]*)"):
        mm = re.search(pat, prompt or "")
        if mm and "无人" not in mm.group(1) and "空镜" not in mm.group(1):
            segs.append(mm.group(1))
    segments = segs
    seg = "，".join(segs)
    meta = {}
    try:
        meta = json.loads(note) if note else {}
    except Exception:
        meta = {}
    if not isinstance(meta, dict):
        meta = {}

    def flush():
        k = 0
        for it in plan:
            aid = int(it["asset_id"] or 0)
            if aid and aid in bound:
                continue
            while (k + 1) in used and k < 9:
                k += 1
            if k >= 9:
                break
            k += 1
            set_slot(pid, {"shot_id": sid, "kind": "image", "idx": k,
                           "path": it["path"], "asset_id": aid})
            used.add(k)
            if aid:
                bound.add(aid)
        return k

    if meta.get("cast") or meta.get("prop") or meta.get("scene"):
        def _pick(label, kinds):
            for it in items:
                if it["kind"] in kinds and it["path"] and it["label"] == label:
                    return it
            return None
        sc = (meta.get("scene") or "").strip()
        if sc:
            it = _pick(sc, {"scene"})
            if not it:
                it = next((x for x in items if x["kind"] == "scene" and x["path"]
                           and sc[:2] and (sc[:2] in x["label"] or x["label"][:2] in sc)), None)
            add(it)
        for c in (meta.get("cast") or []):
            nm = (c or {}).get("name") or ""
            cost = (c or {}).get("costume") or ""
            key = nm + ("·" + cost if cost and cost != "基础装" else "")
            add(_pick(key, {"character"}) or _pick(nm, {"character"}))
        for pn in (meta.get("prop") or []):
            if pn:
                add(_pick(pn, {"prop"}))
        return flush()

    # 分镜里 LLM 已经写死的编号优先，直接查表取图，不做语义猜
    for nm, num in re.findall(r"([^\s、，,（(：:]+)[（(]image(\d+)[）)]", prompt or ""):
        it = next((x for x in items if int(x["idx"]) == int(num) and x["path"]), None)
        if it:
            add(it)

    allb = {x["label"].split("·")[0] for x in items if x["kind"] == "character"}

    def scan(kinds):
        hit = []
        for it in items:
            if it["kind"] not in kinds or not it["path"]:
                continue
            base = it["label"].split("·")[0]
            if not _name_hit(seg, base, allb):
                continue
            cost = it["label"].partition("·")[2]
            if cost and cost not in seg:
                continue
            hit.append((seg.find(base), -len(it["label"]), it))
        hit.sort(key=lambda x: (x[0], x[1]))
        out, got = [], set()
        for _, _, it in hit:
            b = it["label"].split("·")[0]
            if b in got:
                continue
            got.add(b)
            out.append(it)
        return out

    if seg:
        for it in scan({"character"}):
            add(it)

    dm = re.search(r"【道具】([^；]*)", prompt or "")
    dseg = dm.group(1) if dm else ""
    if dseg and "无" not in dseg:
        for it in [i for i in items if i["kind"] == "prop" and i["path"] and i["label"] in dseg]:
            add(it)

    for it in [i for i in items if i["kind"] == "scene" and i["path"]]:
        if it["label"] and it["label"] in (prompt or ""):
            add(it)
            break

    return flush()


def sync_ep(eid, name=None):
    """把剧集的最新分镜同步进导演台项目：有则更新，没有则新建，多出来的删掉。
    已有片子的镜头保留 video/status/slots，只更新提示词和时长。"""
    con = db()
    ep = con.execute("SELECT * FROM eps WHERE id=?", (eid,)).fetchone()
    if not ep:
        con.close()
        return {"error": "no ep"}
    ep = dict(ep)
    proj = con.execute("SELECT * FROM dir_projects WHERE ep_id=? ORDER BY id LIMIT 1", (eid,)).fetchone()
    shots = [dict(r) for r in con.execute("SELECT * FROM shots WHERE ep_id=? ORDER BY no", (eid,))]
    con.close()
    if not proj:
        r = project_from_ep(eid, name)
        r["created"] = True
        return r
    pid = int(proj["id"])
    con = db()
    have = {int(r["ord"]): dict(r) for r in con.execute("SELECT * FROM dir_shots WHERE project_id=?", (pid,))}
    con.close()
    nold = len(have)
    for i, s in enumerate(shots):
        if i in have:
            save_shot(pid, {"id": have[i]["id"], "prompt": s.get("prompt") or "",
                            "dur": float(s.get("dur") or 5), "note": s.get("meta") or ""})
            bind_from_prompt(pid, have[i]["id"], s.get("prompt") or "", s.get("meta") or "")
        else:
            sid = add_shot(pid, nold)
            con = db()
            con.execute("UPDATE dir_shots SET ord=?,title=?,prompt=?,dur=?,continuity=?,note=?,updated=? WHERE id=?",
                        (i, "镜 %02d" % s["no"], s.get("prompt") or "", float(s.get("dur") or 5),
                         1 if i else 0, s.get("meta") or "", now(), sid))
            con.commit()
            con.close()
            nold += 1
            bind_from_prompt(pid, sid, s.get("prompt") or "")
    for ordv, row in have.items():
        if ordv >= len(shots):
            del_shot(pid, row["id"])
    # 重新压平 ord
    con = db()
    _reord(con, pid)
    con.commit()
    con.close()
    return {"id": pid, "shots": len(shots), "created": False}


def move_shot(pid, sid, delta):
    con = db()
    s = con.execute("SELECT ord FROM dir_shots WHERE id=? AND project_id=?", (sid, pid)).fetchone()
    if not s:
        con.close()
        return {"error": "no shot"}
    a = s["ord"]
    b = max(0, a + int(delta))
    other = con.execute("SELECT id FROM dir_shots WHERE project_id=? AND ord=?", (pid, b)).fetchone()
    if other:
        con.execute("UPDATE dir_shots SET ord=? WHERE id=?", (a, other["id"]))
        con.execute("UPDATE dir_shots SET ord=? WHERE id=?", (b, sid))
    _reord(con, pid)
    con.commit()
    con.close()
    return {"ok": True}


def set_slot(pid, body):
    sid = int(body.get("shot_id") or 0)
    kind = body.get("kind") or "image"
    idx = int(body.get("idx") or 0)
    path = body.get("path") or ""
    con = db()
    if not path:
        con.execute("DELETE FROM dir_slots WHERE project_id=? AND shot_id=? AND kind=? AND idx=?",
                    (pid, sid, kind, idx))
        con.commit()
        con.close()
        return {"ok": True, "path": ""}
    con.execute("DELETE FROM dir_slots WHERE project_id=? AND shot_id=? AND kind=? AND idx=?",
                (pid, sid, kind, idx))
    con.execute("INSERT INTO dir_slots(project_id,shot_id,kind,idx,path,asset_id) VALUES(?,?,?,?,?,?)",
                (pid, sid, kind, idx, path, int(body.get("asset_id") or 0)))
    con.commit()
    con.close()
    return {"ok": True, "path": path}


def project_from_ep(eid, name=None):
    con = db()
    ep = con.execute("SELECT * FROM eps WHERE id=?", (eid,)).fetchone()
    if not ep:
        con.close()
        return {"error": "no ep"}
    ep = dict(ep)
    shots = [dict(r) for r in con.execute("SELECT * FROM shots WHERE ep_id=? ORDER BY no", (eid,))]
    chars = [dict(r) for r in con.execute(
        "SELECT id,name,single,portrait,card,ref,voice FROM assets WHERE kind='character' AND novel_id=? ORDER BY locked DESC,id",
        (ep["novel_id"],))]
    con.close()
    pid = save_project({"name": name or ("第%d集 · %s" % (ep["no"], ep["title"])),
                        "novel_id": ep["novel_id"], "ep_id": eid}).get("id")
    con = db()
    con.execute("DELETE FROM dir_shots WHERE project_id=?", (pid,))
    con.commit()
    con.close()
    for i, s in enumerate(shots):
        sid = add_shot(pid, i)
        con = db()
        con.execute("UPDATE dir_shots SET title=?,prompt=?,negative=?,dur=?,continuity=?,run_enabled=?,img=?,"
                    "video=?,status=?,ord=?,updated=? WHERE id=?",
                    ("镜 %02d" % s["no"], s.get("prompt") or "", "", float(s.get("dur") or 5),
                     1 if i else 0, 1, s.get("img") or "",
                     s.get("vir") or ("done" if s.get("status") == "video" else ""),
                     "done" if s.get("status") == "video" else "idle", i, now(), sid))
        con.commit()
        con.close()
        cast = (s.get("speaker") or "").strip()
        pic = 1
        for c in chars:
            if cast and c["name"] == cast:
                p = c.get("single") or c.get("portrait") or c.get("card") or c.get("ref") or ""
                if p:
                    set_slot(pid, {"shot_id": sid, "kind": "image", "idx": pic, "path": p, "asset_id": c["id"]})
                    pic += 1
        if s.get("img") and pic <= 9 and os.path.exists(s["img"]):
            set_slot(pid, {"shot_id": sid, "kind": "image", "idx": pic, "path": s["img"]})
    return {"id": pid, "shots": len(shots)}


# ---------- 任务 ----------

def _task_set(tid, **kw):
    with _LOCK:
        con = db()
        sets = ", ".join("%s=?" % k for k in kw)
        con.execute("UPDATE dir_tasks SET %s,updated=? WHERE id=?" % sets, (*kw.values(), now(), tid))
        con.commit()
        con.close()


def _task_log(tid, line):
    with _LOCK:
        con = db()
        r = con.execute("SELECT log FROM dir_tasks WHERE id=?", (tid,)).fetchone()
        old = (r["log"] if r else "") or ""
        lines = (old + "\n" + line).strip().splitlines()[-60:]
        con.execute("UPDATE dir_tasks SET log=?,updated=? WHERE id=?", ("\n".join(lines), now(), tid))
        con.commit()
        con.close()


def _dry_clip(path, w, h, sec, label):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    base = ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x14141c:s=%dx%d:r=%d:d=%.3f" % (w, h, FPS, sec),
            "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", "%.3f" % sec]
    vf = ("drawtext=text='%s':fontcolor=0xE8C070:fontsize=%d:x=(w-text_w)/2:y=(h-text_h)/2,"
          "drawtext=text='%.2fs':fontcolor=0x8f7b66:fontsize=%d:x=(w-text_w)/2:y=h*0.62"
          % (label, max(22, h // 16), sec, max(14, h // 34)))
    with_mark = base + ["-vf", vf, "-c:v", "libx264", "-crf", "23", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-shortest", path]
    r = subprocess.run(with_mark, capture_output=True, text=True)
    if r.returncode == 0:
        return path
    r = subprocess.run(base + ["-c:v", "libx264", "-crf", "23", "-pix_fmt", "yuv420p",
                               "-c:a", "aac", "-shortest", path], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg 演练片失败: " + (r.stderr or "")[-300:])
    return path


def _name_hit(seg, base, allb):
    """名字命中判定：防止短名吃掉长名（如「苏清」误命中「苏清鸢」）。"""
    if not seg or not base:
        return False
    longer = [b for b in allb if b != base and b.startswith(base)]
    for m in re.finditer(re.escape(base), seg):
        i = m.start()
        if any(seg[i:i + len(o)] == o for o in longer):
            continue
        return True
    return False


def _probe(path):
    try:
        r = subprocess.run(["ffprobe", "-v", "quiet", "-print_format", "json",
                            "-show_format", "-show_streams", path],
                           capture_output=True, text=True, timeout=20)
        d = json.loads(r.stdout or "{}")
        v = next((x for x in d.get("streams") or [] if x.get("codec_type") == "video"), {})
        a = next((x for x in d.get("streams") or [] if x.get("codec_type") == "audio"), {})
        return {"dur": float((d.get("format") or {}).get("duration") or 0),
                "w": int(v.get("width") or 0), "h": int(v.get("height") or 0),
                "audio": bool(a), "fps": (v.get("r_frame_rate") or "")}
    except Exception:
        return {}


def preflight(pid, media=True):
    """合成前体检：分镜 → 素材 → 成片；返回 issues（error 阻断，warn 提示）。"""
    b = bundle(pid)
    if not b:
        return {"ok": False, "error": "no project", "issues": []}
    p, shots = b["project"], b["shots"]
    m = p["meta"]
    w, h = size_of(m)
    nid = int(p.get("novel_id") or 0)
    items = registry(nid)
    iss = []

    def add(level, shot, msg):
        iss.append({"level": level, "shot": shot, "msg": msg})

    if not shots:
        add("error", 0, "分镜为空，先同步分镜")
    else:
        ords = [int(s.get("ord") or 0) for s in shots]
        if sorted(ords) != list(range(len(shots))):
            add("error", 0, "镜号不连续或重复：%s" % ords)
    for i, s in enumerate(shots):
        no = i + 1
        pr = s.get("prompt") or ""
        if not pr.strip():
            add("error", no, "提示词为空")
        if not re.search(r"【画面内容】", pr):
            add("warn", no, "缺【画面内容】，模型会自行发挥画面")
        dur = float(s.get("dur") or 0)
        if dur < 3 or dur > 10:
            add("error", no, "时长 %.1fs 超限：单镜必须在 3–10s" % dur)
        if int(s.get("run_enabled") or 0) == 0:
            continue
        slots = {int(x["idx"]): x for x in (s["slots"]["image"] or []) if x.get("path")}
        for idx, it in slots.items():
            if not os.path.exists(it["path"]):
                add("error", no, "图%d 文件不存在：%s" % (idx, os.path.basename(it["path"])))
        seg = []
        for pat in (r"【入画】([^；]*)", r"【画面内容】([^；]*)"):
            mm = re.search(pat, pr)
            if mm and "无人" not in mm.group(1) and "空镜" not in mm.group(1):
                seg.append(mm.group(1))
        seg = "，".join(seg)
        for nm, cost in re.findall(r"([^\s、，,·：:（）()【】]+)·([^\s、，,；;（）()【】]+)", pr):
            key = nm + "·" + cost
            if not any(x["label"] == key and x["path"] for x in items):
                add("error", no, "分镜要「%s」，资产库没有这套图，先出这套换装再跑" % key)
        nums = [int(n) for n in re.findall(r"[（(]image(\d+)[）)]", pr)]
        if nums:
            for n in nums:
                it = next((x for x in items if int(x["idx"]) == n), None)
                if not it or not it["path"]:
                    add("error", no, "提示词要 image%d，资产库没有这张图" % n)
                elif not any(int(x["asset_id"] or 0) == int(it["asset_id"] or 0)
                             for x in slots.values()):
                    add("error", no, "image%d（%s）没挂到图位" % (n, it["label"]))
                else:
                    for pos, x in slots.items():
                        if int(x["asset_id"] or 0) == int(it["asset_id"] or 0) and x["path"] != it["path"]:
                            add("error", no, "图%d 挂的是另一套图，分镜要 image%d（%s）"
                                % (pos, n, it["label"]))
        else:
            im = re.search(r"【入画】([^；]*)", pr)
            inhu = im.group(1) if im and "无人" not in im.group(1) and "空镜" not in im.group(1) else ""
            allb = {x["label"].split("·")[0] for x in items if x["kind"] == "character"}
            for it in items:
                if it["kind"] != "character" or not it["path"]:
                    continue
                base = it["label"].split("·")[0]
                if not _name_hit(inhu, base, allb):
                    continue
                if not any(x["asset_id"] and int(x["asset_id"]) == int(it["asset_id"] or 0)
                           for x in slots.values()):
                    add("error", no, "%s 在【入画】里但没挂图（资产库对应 %s）" % (base, it["label"]))
        if media:
            v = s.get("video") or ""
            if not v or not os.path.exists(v):
                add("error", no, "还没有成片分段")
            else:
                meta = _probe(v)
                if meta:
                    if abs(float(meta["dur"]) - dur) > 0.6:
                        add("warn", no, "分段 %.2fs 与分镜 %.2fs 不符" % (meta["dur"], dur))
                    if (meta["w"], meta["h"]) != (w, h):
                        add("warn", no, "分段 %dx%d 与项目 %dx%d 不同（合成会补边）"
                            % (meta["w"], meta["h"], w, h))
                    if not meta["audio"]:
                        add("warn", no, "分段没有音轨")

    # 同一人物跨镜一致性
    use = {}
    for i, s in enumerate(shots):
        if int(s.get("run_enabled") or 0) == 0:
            continue
        for it in (s["slots"]["image"] or []):
            if not it.get("path") or not it.get("asset_id"):
                continue
            use.setdefault(int(it["asset_id"]), []).append(i + 1)
    for it in items:
        if it["kind"] != "character" or not it["path"]:
            continue
        if int(it["asset_id"] or 0) not in use:
            continue
    # 反向：同一 asset 的多套图是否被混用
    by_base = {}
    for it in items:
        if it["kind"] == "character" and it["path"] and it["idx"] in [x["idx"] for x in items]:
            by_base.setdefault(it["label"].split("·")[0], []).append(it)
    for base, lst in by_base.items():
        if len(lst) < 2:
            continue
        paths = [x["path"] for x in lst]
        hit = {}
        for i, s in enumerate(shots):
            for it in (s["slots"]["image"] or []):
                if it.get("path") in paths:
                    hit.setdefault(it["path"], []).append(i + 1)
        if len(hit) > 1:
            label = {x["path"]: x["label"] for x in lst}
            detail = "；".join("%s 用于镜 %s" % (label[k], ",".join(str(v) for v in vs))
                              for k, vs in hit.items())
            add("warn", 0, "%s 多套图并用：%s（确认换装镜已写明服装）" % (base, detail))

    errs = [x for x in iss if x["level"] == "error"]
    return {"ok": not errs, "error": ("%d 个问题阻断合成" % len(errs)) if errs else "",
            "issues": iss, "count": len(iss), "error_count": len(errs)}


def need_costumes(pid, nid):
    """分镜里写到、索引里还没有的服装：全自动补图用。返回 [(名字, 服装, 基准asset_id)]。"""
    items = registry(nid)
    have = {it["label"] for it in items if it["path"]}
    base = {}
    for it in items:
        if it["kind"] == "character":
            base.setdefault(it["label"].split("·")[0], int(it["asset_id"] or 0))
    need, seen = [], set()
    con = db()
    for r in con.execute("SELECT prompt FROM dir_shots WHERE project_id=? AND run_enabled=1", (pid,)):
        for nm, cost in re.findall(r"([^\s、，,·：:（）()【】]+)·([^\s、，,；;（）()【】]+)", r["prompt"] or ""):
            key = nm + "·" + cost
            if key in have or key in seen or nm not in base or not base[nm]:
                continue
            seen.add(key)
            need.append((nm, cost, base[nm]))
    con.close()
    return need


def needs_of(pid, nid):
    items = registry(nid)
    have = {i["label"] for i in items if i["path"]}
    need = {"character": [], "prop": [], "scene": []}
    seen = set()
    con = db()
    rows = [dict(r) for r in con.execute(
        "SELECT note,prompt FROM dir_shots WHERE project_id=? AND run_enabled=1", (pid,))]
    con.close()
    for r in rows:
        meta = _j(r["note"], {}) if r["note"] else {}
        if not isinstance(meta, dict):
            meta = {}
        for c in (meta.get("cast") or []):
            nm = (c or {}).get("name") or ""
            cost = (c or {}).get("costume") or ""
            key = nm + ("·" + cost if cost else "")
            if not nm or key in have or key in seen:
                continue
            seen.add(key)
            need["character"].append((nm, cost))
        for p in (meta.get("prop") or []):
            if p and p not in have and p not in seen:
                seen.add(p)
                need["prop"].append((p, ""))
        sc = (meta.get("scene") or "").strip()
        if sc and sc not in have and sc not in seen:
            seen.add(sc)
            need["scene"].append((sc, ""))
    return need


def _asset_id_of(nid, name):
    con = db()
    r = con.execute("SELECT id FROM assets WHERE novel_id=? AND name=? AND kind='character' "
                    "ORDER BY id LIMIT 1", (nid, name)).fetchone()
    con.close()
    return int(r["id"]) if r else 0


def make_asset(kind, name, look, nid):
    aid = _asset_id_of(nid, name) if kind == "character" else 0
    if not aid:
        a = _hpost(BASE + "/api/asset", {"novel_id": nid, "kind": kind, "name": name,
                                         "look": look or "", "sex": ""})
        aid = int(a.get("id") or 0)
    if not aid:
        raise RuntimeError("建资产失败：%s" % name)
    j = int(_hpost(BASE + "/api/gen", {"asset_id": aid, "mode": "single"}).get("job") or 0)
    return aid, j


def asset_index(nid):
    """AI 可读索引：每个编号出场在哪些集哪镜；每镜成片是否已落盘。"""
    nid = int(nid or 0)
    con = db()
    items = registry(nid)
    proj = {int(r["id"]): dict(r) for r in con.execute(
        "SELECT id,name,ep_id FROM dir_projects WHERE novel_id=?", (nid,))}
    epno = {}
    try:
        for e in con.execute("SELECT id,no FROM eps"):
            epno[int(e["id"])] = int(e["no"] or 0)
    except Exception:
        pass
    where = {}
    q = ("SELECT st.path p, s.ord o, s.project_id pid, s.title t "
         "FROM dir_slots st JOIN dir_shots s ON st.shot_id=s.id "
         "JOIN dir_projects dp ON s.project_id=dp.id "
         "WHERE st.kind='image' AND st.path<>'' AND dp.novel_id=? ORDER BY dp.id, s.ord")
    for r in con.execute(q, (nid,)):
        pj = proj.get(int(r["pid"])) or {}
        ep = epno.get(int(pj.get("ep_id") or 0)) or (pj.get("name") or "项目%s" % r["pid"])
        where.setdefault(str(r["p"]), []).append("第%s集·镜%02d" % (ep, int(r["o"]) + 1))
    outs = []
    q2 = ("SELECT s.id sid, dp.name pn, dp.ep_id eid, s.ord o, s.title t, s.video v, s.status st "
          "FROM dir_shots s JOIN dir_projects dp ON s.project_id=dp.id WHERE dp.novel_id=? ORDER BY "
          "dp.id, s.ord")
    for r in con.execute(q2, (nid,)):
        outs.append({"id": int(r["sid"]), "project": r["pn"], "ep": epno.get(int(r["eid"] or 0)) or str(r["eid"]),
                     "shot": int(r["o"]) + 1, "title": r["t"] or "",
                     "video": r["v"] or "", "status": r["st"] or ""})
    con.close()
    for it in items:
        got = where.get(str(it["path"]), [])
        it["shots"] = got
        it["used"] = len(set(got))
    kt = {"character": "人物", "scene": "场景", "prop": "道具", "voice": "声音"}
    lines = ["# 资产索引（书 %d）" % nid]
    for kind in ("character", "scene", "prop", "voice"):
        rows = [x for x in items if x["kind"] == kind]
        if not rows:
            continue
        lines.append("## %s" % kt[kind])
        for x in rows:
            tag = x.get("code") or ("%s-%03d" % (PREFIX.get(kind, "TP"), x["idx"]))
            lines.append("%s %s%s 出场：%s" % (tag, x["label"], "［锁］" if x["locked"] else "",
                                              "、".join(x["shots"]) if x["shots"] else "尚未使用"))
    done = [o for o in outs if o["video"]]
    lines.append("## 成片")
    if done:
        for o in done:
            reg = registry_add(nid, "shot:%d" % o["id"], "第%s集·镜%02d" % (o["ep"], o["shot"]),
                               o["video"], 0, "video")
            o["code"] = reg.get("code") or ""
            lines.append("%s 第%s集·镜%02d %s → %s" % (o["code"], o["ep"], o["shot"], o["title"], o["video"]))
    else:
        lines.append("（还没有成片分段）")
    miss = [x for x in items if not (x["path"] and os.path.exists(x["path"]))]
    npic = sum(1 for x in items if x["kind"] in ("character", "scene", "prop"))
    nvoz = sum(1 for x in items if x["kind"] == "voice")
    lines.append("## 索引核对")
    lines.append("图 %d / 声音 %d / 成片 %d（一一对应），缺文件 %d 条" % (npic, nvoz, len(done), len(miss)))
    for x in miss[:20]:
        lines.append("缺 %s %s" % (x.get("code") or x["idx"], x["label"]))
    return {"novel": nid, "assets": items, "outputs": outs, "text": "\n".join(lines)}


def merge(pid, segs=None, w=None, h=None):
    con = db()
    shots = [dict(r) for r in con.execute("SELECT * FROM dir_shots WHERE project_id=? ORDER BY ord", (pid,))]
    p = con.execute("SELECT * FROM dir_projects WHERE id=?", (pid,)).fetchone()
    con.close()
    if not p:
        return {"error": "no project"}
    pf = preflight(pid, media=True)
    if not pf["ok"]:
        return {"error": "合成前检查没过：" + pf["error"], "issues": pf["issues"]}
    m = meta_of(p)
    w, h = (w, h) if (w and h) else size_of(m)
    files = segs or [s["video"] for s in shots if s["video"] and os.path.exists(s["video"])]
    if not files:
        return {"error": "没有可合并的分段"}
    d = os.path.join(OUT, "p%03d" % pid)
    os.makedirs(d, exist_ok=True)
    lst = os.path.join(d, "concat.txt")
    with open(lst, "w") as f:
        for x in files:
            f.write("file '%s'\n" % x.replace("'", "'\\''"))
    out = os.path.join(d, "merged.mp4")
    r = subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", out],
                       capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(out) or os.path.getsize(out) < 1024:
        inputs = []
        for x in files:
            inputs += ["-i", x]
        filt = "".join("[%d:v]scale=%d:%d:force_original_aspect_ratio=decrease,pad=%d:%d:(ow-iw)/2:(oh-ih)/2,setsar=1[v%d];"
                       % (i, w, h, w, h, i) for i in range(len(files)))
        filt += "".join("[v%d]" % i for i in range(len(files))) + "concat=n=%d:v=1:a=0[v]" % len(files)
        r = subprocess.run(["ffmpeg", "-y"] + inputs + ["-filter_complex", filt, "-map", "[v]",
                                                        "-c:v", "libx264", "-crf", "20", "-pix_fmt", "yuv420p",
                                                        out], capture_output=True, text=True)
        if r.returncode != 0:
            return {"error": "合并失败: " + (r.stderr or "")[-300:]}
    for s in shots:
        pass
    return {"path": out, "n": len(files)}


BASE = "http://127.0.0.1:8095"


def _hget(url):
    return json.loads(urllib.request.urlopen(url, timeout=15).read().decode("utf-8"))


def _hpost(url, obj):
    req = urllib.request.Request(url, data=json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=30).read().decode("utf-8"))


def _ep_shot_count(eid):
    con = db()
    c = con.execute("SELECT COUNT(*) c FROM shots WHERE ep_id=?", (eid,)).fetchone()["c"]
    con.close()
    return int(c)


def start_auto(body):
    """一键：没分镜就先跑分镜 → 同步导演台 → 逐镜出片 → 合并。断就直接报错，不静默。"""
    pid = int(body["project_id"])
    dry = 1 if body.get("dry", 1) else 0
    con = db()
    p = con.execute("SELECT * FROM dir_projects WHERE id=?", (pid,)).fetchone()
    con.close()
    if not p:
        return {"error": "no project"}
    eid = int(p["ep_id"] or 0)
    if not eid:
        return {"error": "这个项目没挂剧集，先从剧集导入"}
    con = db()
    cur = con.execute("INSERT INTO dir_tasks(project_id,mode,selection,dry,status,note,created,updated) "
                      "VALUES(?,?,?,?,?,?,?,?)",
                      (pid, "auto", "[]", dry, "queued", "自动：分镜→同步→出片→合并", now(), now()))
    tid = cur.lastrowid
    con.commit()
    con.close()
    threading.Thread(target=_auto, args=(tid, pid, eid, dry), daemon=True).start()
    log("导演台自动任务 #%d：项目 %d 集 %d" % (tid, pid, eid))
    return {"task": tid, "ep_id": eid, "dry": dry}


def _wait_job(jid, tid, tag, timeout=1200):
    t0 = time.time()
    while True:
        st = _hget(BASE + "/api/state")
        row = next((x for x in (st.get("jobs") or []) if int(x["id"]) == jid), None)
        if row and row["status"] in ("done", "error"):
            _task_log(tid, "%s 任务 #%d %s %s" % (tag, jid, row["status"], row.get("note") or ""))
            if row["status"] == "error":
                raise RuntimeError("%s失败：%s" % (tag, row.get("note") or ""))
            return True
        if time.time() - t0 > timeout:
            raise RuntimeError("%s超时" % tag)
        time.sleep(6)


def _assets_of(nid):
    con = db()
    rows = [dict(r) for r in con.execute(
        "SELECT id,kind,name,single,portrait FROM assets WHERE novel_id=? ORDER BY id", (nid,))]
    con.close()
    return rows


def _auto(tid, pid, eid, dry):
    """并行工序：文本路（提取→出人设图→锁定）与 分镜路（LLM 写镜头）同时跑，最后汇合出片。"""
    _task_set(tid, status="running", note="准备", progress=2)
    try:
        con = db()
        row = con.execute("SELECT novel_id FROM dir_projects WHERE id=?", (pid,)).fetchone()
        nid = int((row["novel_id"] if row else 0) or 0)
        con.close()

        assets = _assets_of(nid) if nid else []
        need_extract = not assets
        need_shots = _ep_shot_count(eid) == 0

        j_shots = 0
        if need_shots:
            j_shots = int(_hpost(BASE + "/api/shots", {"ep_id": eid}).get("job") or 0)
            _task_log(tid, "分镜脚本已提交（文本路并行跑）")
        else:
            _task_log(tid, "分镜已有 %d 镜，直接复用" % _ep_shot_count(eid))

        errs = []

        def lane_asset():
            try:
                if need_extract:
                    _task_log(tid, "提取人物与场景（文本路）")
                    j = int(_hpost(BASE + "/api/extract", {"ep_id": eid}).get("job") or 0)
                    _wait_job(j, tid, "提取", 900)
                a_all = _assets_of(nid)
                _task_log(tid, "资产 %d 条（人物 %d）" % (len(a_all), sum(1 for a in a_all if a["kind"] == "character")))
                todo = [a for a in a_all if not a["single"]]
                if todo:
                    _task_log(tid, "出人设图 %d 张（GPU 路，与分镜并行）" % len(todo))
                    for k, a in enumerate(todo):
                        try:
                            j = int(_hpost(BASE + "/api/gen", {"asset_id": a["id"], "mode": "single"}).get("job") or 0)
                            _wait_job(j, tid, "人设 %s" % a["name"], 600)
                        except Exception as e:
                            _task_log(tid, "人设 %s 失败跳过：%s" % (a["name"], str(e)[:100]))
                        _task_set(tid, progress=10 + int(28 * (k + 1) / max(1, len(todo))), note="出人设图")
                for a in _assets_of(nid):
                    if a["single"]:
                        _hpost(BASE + "/api/asset/lock", {"id": a["id"], "locked": True})
                _task_log(tid, "资产已锁定")
                try:
                    regs = registry_ensure(nid)
                    _task_log(tid, "全局编号：" + "，".join(
                        "%s=%s" % (r.get("code") or r["idx"], r["label"]) for r in regs))
                except Exception as e:
                    _task_log(tid, "编号登记失败：%s" % str(e)[:100])
            except Exception as e:
                errs.append(e)

        def lane_shots():
            try:
                _wait_job(j_shots, tid, "分镜", 1500)
                _task_log(tid, "分镜完成 %d 镜" % _ep_shot_count(eid))
            except Exception as e:
                errs.append(e)

        t1 = threading.Thread(target=lane_asset, daemon=True)
        t1.start()
        t2 = None
        if j_shots:
            t2 = threading.Thread(target=lane_shots, daemon=True)
            t2.start()
        t1.join()
        if t2:
            t2.join()
        if errs:
            raise errs[0]

        r = sync_ep(eid)
        _task_log(tid, "导演台同步：%d 镜（新建 %s）" % (r.get("shots") or 0, r.get("created")))

        # 分镜要什么就按需求补图；索引齐了才继续，缺一项就停
        try:
            need = needs_of(pid, nid)
            todo = sum(len(v) for v in need.values())
            if todo:
                _task_log(tid, "按分镜需求补图 %d 项：%s" % (todo, "、".join(
                    [("%s·%s" % (n, c)) if c else n for n, c in
                     need["character"] + need["prop"] + need["scene"]])))
                k = 0
                for nm, cost in need["character"]:
                    if cost:
                        aid = _asset_id_of(nid, nm)
                        if not aid:
                            aid, j = make_asset("character", nm, "", nid)
                            _wait_job(j, tid, "补人物 %s" % nm, 600)
                        v = make_variant({"asset_id": aid, "novel_id": nid,
                                          "label": cost, "look": cost})
                        _task_log(tid, "补 %s·%s → %s" % (nm, cost,
                                                          ("image%s" % v["idx"]) if v.get("idx") else v.get("error")))
                    else:
                        aid, j = make_asset("character", nm, "", nid)
                        _wait_job(j, tid, "补人物 %s" % nm, 600)
                        _task_log(tid, "补人物 %s（资产 %d）" % (nm, aid))
                    k += 1
                    _task_set(tid, progress=45 + int(9 * k / max(1, todo)), note="按分镜补图")
                for nm, _c in need["prop"]:
                    aid, j = make_asset("prop", nm, "", nid)
                    _wait_job(j, tid, "补道具 %s" % nm, 600)
                    _task_log(tid, "补道具 %s（资产 %d）" % (nm, aid))
                    k += 1
                for nm, _c in need["scene"]:
                    aid, j = make_asset("scene", nm, "", nid)
                    _wait_job(j, tid, "补场景 %s" % nm, 600)
                    _task_log(tid, "补场景 %s（资产 %d）" % (nm, aid))
                    k += 1
                registry_ensure(nid)
            left = needs_of(pid, nid)
            missing = [x[0] + ("·" + x[1] if x[1] else "")
                       for x in left["character"] + left["prop"] + left["scene"]]
            if missing:
                raise RuntimeError("资产索引不完整，缺：" + "、".join(missing))
            _task_log(tid, "资产索引完整，重挂图位")
            con = db()
            rows = [dict(x) for x in con.execute(
                "SELECT id,prompt FROM dir_shots WHERE project_id=? AND run_enabled=1", (pid,))]
            con.close()
            for x in rows:
                con2 = db()
                con2.execute("DELETE FROM dir_slots WHERE project_id=? AND shot_id=? AND kind='image'",
                             (pid, x["id"]))
                con2.commit()
                con2.close()
                bind_from_prompt(pid, x["id"], x["prompt"] or "", x.get("note") or "")
        except Exception as e:
            raise RuntimeError("资产准备失败：%s" % str(e)[:200])

        _task_set(tid, progress=55, note="逐镜出片")

        con = db()
        ids = [x["id"] for x in con.execute(
            "SELECT id FROM dir_shots WHERE project_id=? AND run_enabled=1 ORDER BY ord", (pid,))]
        con.close()
        if not ids:
            raise RuntimeError("没有参与运行的镜头")
        _task_set(tid, progress=55, note="逐镜出片 %d 镜" % len(ids))
        _run(tid, pid, ids, dry)
    except Exception as e:
        _task_set(tid, status="error", note=str(e)[:300], progress=100)
        _task_log(tid, "自动流程中断：" + str(e)[:300])


def make_variant(body):
    """换装：同一人物新出一张，全局编号只增不覆盖；穿回旧装时沿用原号。"""
    aid = int(body["asset_id"])
    label = body.get("label") or "变体"
    look = body.get("look") or ""
    j = int(_hpost(BASE + "/api/asset/variant",
                   {"asset_id": aid, "label": label, "look": look}).get("job") or 0)
    t0 = time.time()
    while True:
        st = _hget(BASE + "/api/state")
        row = next((x for x in (st.get("jobs") or []) if int(x["id"]) == j), None)
        if row and row["status"] in ("done", "error"):
            if row["status"] == "error":
                return {"error": row.get("note") or "换装出图失败"}
            break
        if time.time() - t0 > 300:
            return {"error": "换装出图超时"}
        time.sleep(3)
    con = db()
    r = con.execute("SELECT path FROM asset_variants WHERE asset_id=? AND label=? ORDER BY id DESC",
                    (aid, label)).fetchone()
    a = con.execute("SELECT name,novel_id,kind FROM assets WHERE id=?", (aid,)).fetchone()
    con.close()
    if not r:
        return {"error": "没拿到换装图"}
    nid = int(body.get("novel_id") or (a["novel_id"] if a else 0) or 0)
    base = (a["name"] if a else "角色")
    # 一套衣服就是一张图、一个 TP 号：按新资产入账，不挂"变体"二级编号
    con = db()
    cur = con.execute("INSERT INTO assets(novel_id,kind,name,look,single,status,locked) VALUES(?,?,?,?,?,?,?)",
                      (nid, "character", base, look or label, r["path"], "done", 1))
    new_id = int(cur.lastrowid)
    con.commit()
    con.close()
    reg = registry_add(nid, "asset:%d" % new_id, "%s·%s" % (base, label), r["path"], new_id, "character")
    return {"ok": True, "idx": reg["idx"], "code": reg.get("code"), "asset_id": new_id,
            "path": reg["path"], "label": reg["label"], "reused": reg["reused"]}


def start_run(body):
    pid = int(body["project_id"])
    mode = body.get("mode") or "all"
    sel = [int(x) for x in (body.get("only") or [])]
    dry = 1 if body.get("dry", 1) else 0
    con = db()
    p = con.execute("SELECT * FROM dir_projects WHERE id=?", (pid,)).fetchone()
    if not p:
        con.close()
        return {"error": "no project"}
    shots = [dict(r) for r in con.execute("SELECT * FROM dir_shots WHERE project_id=? ORDER BY ord", (pid,))]
    con.close()
    if mode == "one" and sel:
        picks = [s for s in shots if s["ord"] in sel]
    else:
        picks = [s for s in shots if s["run_enabled"]]
    if not picks:
        return {"error": "没有参与运行的镜头"}
    con = db()
    cur = con.execute("INSERT INTO dir_tasks(project_id,mode,selection,dry,status,note,created,updated) "
                      "VALUES(?,?,?,?,?,?,?,?)",
                      (pid, mode, json.dumps([s["ord"] for s in picks]), dry, "queued", "已入队", now(), now()))
    tid = cur.lastrowid
    con.commit()
    con.close()
    threading.Thread(target=_run, args=(tid, pid, [s["id"] for s in picks], dry), daemon=True).start()
    log("导演台任务 #%d 入队：项目 %d，%d 镜，%s" % (tid, pid, len(picks), "演练" if dry else "真出片"))
    return {"task": tid, "shots": len(picks), "dry": dry}


def _run(tid, pid, sids, dry):
    con = db()
    p = dict(con.execute("SELECT * FROM dir_projects WHERE id=?", (pid,)).fetchone())
    m = meta_of(p)
    w, h = size_of(m)
    con.close()
    d = os.path.join(OUT, "p%03d" % pid)
    os.makedirs(d, exist_ok=True)
    _task_set(tid, status="running", note="开始", progress=0)
    segs = []
    try:
        for k, sid in enumerate(sids):
            con = db()
            t = con.execute("SELECT cancel FROM dir_tasks WHERE id=?", (tid,)).fetchone()
            s = dict(con.execute("SELECT * FROM dir_shots WHERE id=?", (sid,)).fetchone())
            con.close()
            if t and t["cancel"]:
                _task_set(tid, status="cancelled", note="已取消")
                _task_log(tid, "取消于第 %d/%d 镜" % (k + 1, len(sids)))
                log("导演台任务 #%d 取消" % tid)
                return
            dur = float(s["dur"] or 5)
            seg = os.path.join(d, "seg%02d.mp4" % (s["ord"] + 1))
            _task_set(tid, note="镜 %02d 生成中" % (s["ord"] + 1),
                      progress=int(k * 100 / len(sids)))
            _task_log(tid, "镜 %02d · %s · %.2fs · %d 帧 · %s"
                      % (s["ord"] + 1, s["title"], dur, frames_for(dur), "演练" if dry else "真出片"))
            if dry:
                _dry_clip(seg, w, h, dur, "SHOT %02d" % (s["ord"] + 1))
                note = "演练"
            else:
                if RUNNER is None:
                    raise RuntimeError("真出片未接 runner")
                got = RUNNER(p, s)
                if not got or not os.path.exists(got):
                    raise RuntimeError("runner 没有返回分段文件")
                seg = got
                note = "已出片"
            con = db()
            con.execute("UPDATE dir_shots SET video=?,status='done',note=?,updated=? WHERE id=?",
                        (seg, note, now(), sid))
            con.commit()
            con.close()
            segs.append(seg)
            _task_log(tid, "镜 %02d 完成" % (s["ord"] + 1))
        mg = merge(pid, w=w, h=h)
        if mg.get("error"):
            _task_set(tid, status="error", note=mg["error"], progress=100)
            _task_log(tid, "合并失败：" + mg["error"])
            return
        _task_set(tid, status="done", note="完成", progress=100,
                  result=json.dumps({"merged": mg["path"], "segs": segs}, ensure_ascii=False))
        _task_log(tid, "合并完成 %s（%d 段）" % (mg["path"], mg["n"]))
        log("导演台任务 #%d 完成，%d 段" % (tid, mg["n"]))
    except Exception as e:
        _task_set(tid, status="error", note=str(e)[:300], progress=100)
        _task_log(tid, "失败：" + str(e)[:300])
        log("导演台任务 #%d 失败：%s" % (tid, e))


# ---------- 路由 ----------

def api_get(path, qs):
    q = {k: v[0] for k, v in urllib.parse.parse_qs(qs).items()}
    if path == "/api/dir/list":
        return {"projects": list_projects(), "eps": episodes()}
    if path == "/api/dir/project":
        pid = int(q.get("id") or 0)
        return bundle(pid) or {"error": "no project"}
    if path == "/api/dir/task":
        return task_get(int(q.get("id") or 0)) or {"error": "no task"}
    if path == "/api/dir/tasks":
        return {"tasks": tasks_of(int(q.get("project_id") or 0))}
    if path == "/api/dir/preview":
        pid = int(q.get("id") or 0)
        return merge(pid)
    if path == "/api/dir/registry":
        return {"items": registry(int(q.get("novel") or 0))}
    if path == "/api/dir/preflight":
        return preflight(int(q.get("id") or 0), media=str(q.get("media") or "1") != "0")
    if path == "/api/dir/index":
        return asset_index(int(q.get("novel") or 0))
    return None


def api_post(path, body):
    if path == "/api/dir/project":
        return save_project(body)
    if path == "/api/dir/project/del":
        pid = int(body.get("id") or 0)
        con = db()
        con.execute("DELETE FROM dir_projects WHERE id=?", (pid,))
        con.execute("DELETE FROM dir_shots WHERE project_id=?", (pid,))
        con.execute("DELETE FROM dir_slots WHERE project_id=?", (pid,))
        con.commit()
        con.close()
        return {"ok": True}
    if path == "/api/dir/project/from_ep":
        return project_from_ep(int(body["ep_id"]), body.get("name"))
    if path == "/api/dir/project/sync_ep":
        return sync_ep(int(body["ep_id"]), body.get("name"))
    if path == "/api/dir/shot":
        pid = int(body["project_id"])
        op = body.get("op") or "add"
        if op == "add":
            return {"id": add_shot(pid, body.get("at"))}
        if op == "copy":
            return copy_shot(pid, int(body["id"]))
        if op == "del":
            return del_shot(pid, int(body["id"]))
        if op == "save":
            return save_shot(pid, body)
        if op == "move":
            return move_shot(pid, int(body["id"]), int(body.get("delta") or 0))
        return {"error": "bad op"}
    if path == "/api/dir/slot":
        return set_slot(int(body["project_id"]), body)
    if path == "/api/dir/run":
        return start_run(body)
    if path == "/api/dir/auto":
        return start_auto(body)
    if path == "/api/dir/variant":
        return make_variant(body)
    if path == "/api/dir/registry":
        return registry_add(int(body["novel_id"]), body["key"], body.get("label") or "",
                            body.get("path") or "", int(body.get("asset_id") or 0))
    if path == "/api/dir/cancel":
        tid = int(body["task_id"])
        con = db()
        con.execute("UPDATE dir_tasks SET cancel=1,updated=? WHERE id=?", (now(), tid))
        con.commit()
        con.close()
        return {"ok": True}
    if path == "/api/dir/merge":
        return merge(int(body["project_id"]))
    return None
