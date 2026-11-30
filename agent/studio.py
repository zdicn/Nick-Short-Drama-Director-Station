"""尼可短剧工作台（studio）—— 端口 8095

一个页面把「小说 → 集 → 分镜 → 资产 → 四视图/定妆」串起来。
两条泳道并行：text 泳道（2 worker，跑拆集/分镜/提资产），gpu 泳道（1 worker，跑生图）。
生图在跑的时候，text 泳道继续拆下一集。

关键文件：/root/nike/studio.db、/root/nike/studio/img/、/root/nike/providers.json
"""

import base64, json, os, re, shutil, sqlite3, subprocess, threading, time, urllib.request, urllib.error, urllib.parse, zlib
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from concurrent.futures import ThreadPoolExecutor

from settings import CFG as _CFG
import prompts as P
import boot
import nike_profile as PROJ
import director

ROOT = _CFG["paths"]["root"]
DB = ROOT + "/studio.db"
IMGDIR = ROOT + "/studio/img"
INDIR = _CFG["paths"]["comfy_input"]
UPDIR = ROOT + "/studio/up"
OUTDIR = ROOT + "/out"
PROVIDERS = ROOT + "/providers.json"
COMFY = _CFG["services"]["comfy"]
LIB = _CFG["services"]["lib"]
AGENT = _CFG["services"]["agent"]
PORT = int(_CFG["services"]["port"])

UNET = _CFG["image"]["unet"]
TE = _CFG["image"]["text_encoder"]
VAE = _CFG["image"]["vae"]
PW, PH = int(_CFG["image"].get("portrait_w") or 1064), int(_CFG["image"].get("portrait_h") or 1892)
SQ = int(_CFG["image"].get("square") or 1024)

os.makedirs(IMGDIR, exist_ok=True)
os.makedirs(INDIR, exist_ok=True)

EXPRESSIONS = ["平静", "微笑", "担心", "坚定"]
TAIL_HINT = {}          # 镜号 -> 上一镜末帧片段（导演台段间引导用）
os.makedirs(UPDIR, exist_ok=True)


# ---------- 基础 ----------

def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def db():
    con = sqlite3.connect(DB, timeout=30)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    con = db()
    con.executescript("""
    CREATE TABLE IF NOT EXISTS novels(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, text TEXT, created TEXT);
    CREATE TABLE IF NOT EXISTS eps(id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id INT, no INT, title TEXT,
                                   text TEXT, shots TEXT DEFAULT '', board TEXT DEFAULT '',
                                   assets_done INT DEFAULT 0, created TEXT);
    CREATE TABLE IF NOT EXISTS assets(id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id INT, kind TEXT, name TEXT,
                                      look TEXT, ref TEXT DEFAULT '', card TEXT DEFAULT '', portrait TEXT DEFAULT '',
                                      single TEXT DEFAULT '', status TEXT DEFAULT 'idle',
                                      locked INT DEFAULT 0, locked_at TEXT DEFAULT '', sex TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, ref INT, lane TEXT,
                                    status TEXT DEFAULT 'queued', note TEXT DEFAULT '', created TEXT, updated TEXT);
    CREATE TABLE IF NOT EXISTS logs(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, msg TEXT);
    CREATE TABLE IF NOT EXISTS shots(id INTEGER PRIMARY KEY AUTOINCREMENT, ep_id INT, no INT, dur INT,
                                     speaker TEXT, line TEXT, prompt TEXT, img TEXT DEFAULT '',
                                     vir TEXT DEFAULT '', status TEXT DEFAULT 'ready', updated TEXT);
    CREATE TABLE IF NOT EXISTS asset_variants(id INTEGER PRIMARY KEY AUTOINCREMENT, asset_id INT,
                                     label TEXT, look TEXT, path TEXT DEFAULT '', created TEXT);
    """)
    have = {r[1] for r in con.execute("PRAGMA table_info(assets)")}
    for c in ("ref", "single"):
        if c not in have:
            con.execute("ALTER TABLE assets ADD COLUMN %s TEXT DEFAULT ''" % c)
    if "locked" not in have:
        con.execute("ALTER TABLE assets ADD COLUMN locked INT DEFAULT 0")
        con.execute("ALTER TABLE assets ADD COLUMN locked_at TEXT DEFAULT ''")
    if "sex" not in have:
        con.execute("ALTER TABLE assets ADD COLUMN sex TEXT DEFAULT ''")
    for c in ("voice", "voice_text"):
        if c not in have:
            con.execute("ALTER TABLE assets ADD COLUMN %s TEXT DEFAULT ''" % c)
    if "expr" not in have:
        con.execute("ALTER TABLE assets ADD COLUMN expr TEXT DEFAULT ''")
    have = {r[1] for r in con.execute("PRAGMA table_info(novels)")}
    if "chapters" not in have:
        con.execute("ALTER TABLE novels ADD COLUMN chapters INT DEFAULT 0")
        con.execute("ALTER TABLE novels ADD COLUMN split_mode TEXT DEFAULT ''")
    have = {r[1] for r in con.execute("PRAGMA table_info(eps)")}
    if "src" not in have:
        con.execute("ALTER TABLE eps ADD COLUMN src TEXT DEFAULT ''")
    have = {r[1] for r in con.execute("PRAGMA table_info(shots)")}
    if "h3" not in have:
        con.execute("ALTER TABLE shots ADD COLUMN h3 TEXT DEFAULT ''")
    if "lines" not in have:
        con.execute("ALTER TABLE shots ADD COLUMN lines TEXT DEFAULT ''")
    if "meta" not in have:
        con.execute("ALTER TABLE shots ADD COLUMN meta TEXT DEFAULT ''")
    have = {r[1] for r in con.execute("PRAGMA table_info(eps)")}
    if "board" not in have:
        con.execute("ALTER TABLE eps ADD COLUMN board TEXT DEFAULT ''")
    con.commit()
    con.close()
    director.init()


def log(msg):
    con = db()
    con.execute("INSERT INTO logs(ts,msg) VALUES(?,?)", (now(), msg))
    con.commit()
    con.close()
    print(msg, flush=True)


# ---------- LLM ----------

def llm_cfg():
    try:
        conf = json.load(open(PROVIDERS))
    except Exception:
        return None
    items = conf if isinstance(conf, list) else list(conf.values())
    for v in items:
        if not isinstance(v, dict):
            continue
        if v.get("enabled") and v.get("base_url") and v.get("api_key") and v.get("cap") in ("llm", "all"):
            return v
    return None


def llm(system, user, timeout=300):
    cfg = llm_cfg()
    if not cfg:
        raise RuntimeError("LLM 未配置：在页面里填 base_url + key")
    body = {
        "model": cfg.get("model") or "gpt-4o-mini",
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0.3, "max_tokens": int(cfg.get("max_tokens") or 12000),
    }
    req = urllib.request.Request(
        cfg["base_url"].rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + cfg["api_key"]},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read())
    ch = d["choices"][0]
    txt = (ch["message"].get("content") or "").strip()
    if not txt:
        raise RuntimeError("LLM 空返回（finish=%s，可能是 max_tokens 用尽）" % ch.get("finish_reason"))
    return txt


def llm_json(system, user, tries=2):
    last = None
    for k in range(tries):
        txt = llm(system, user if k == 0 else user + "\n\n只输出 JSON 对象，不要任何解释。")
        m = re.search(r"\{[\s\S]*\}", txt)
        if not m:
            last = RuntimeError("LLM 未返回 JSON")
            continue
        raw = m.group(0)
        for cand in (raw, raw[:raw.rfind("}") + 1]):
            try:
                return json.loads(cand)
            except Exception as e:
                last = e
    raise last or RuntimeError("LLM 未返回 JSON")


# ---------- 生图 ----------

def comfy_post(graph):
    req = urllib.request.Request(COMFY + "/prompt", data=json.dumps({"prompt": graph, "client_id": "studio"}).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.loads(r.read())
    if d.get("error"):
        raise RuntimeError(json.dumps(d, ensure_ascii=False)[:400])
    return d["prompt_id"]


def comfy_wait(pid, timeout=900, jid=None, tag="出图"):
    """等 ComfyUI 出结果；给 jid 时每 4 秒把已用时长写进任务备注，页面能看到进度。"""
    from datetime import datetime
    t0 = time.time()
    while time.time() - t0 < timeout:
        with urllib.request.urlopen(COMFY + "/history/" + pid, timeout=20) as r:
            h = json.loads(r.read())
        if pid in h:
            st = h[pid].get("status", {})
            if st.get("status_str") == "error":
                raise RuntimeError("%s失败: %s" % (tag, json.dumps(st, ensure_ascii=False)[:300]))
            if st.get("completed") or st.get("status_str") == "success":
                return h[pid]
        if jid:
            el = int(time.time() - t0)
            set_job(jid, None, "%s中 · 已用 %d:%02d · %s" % (tag, el // 60, el % 60, datetime.now().strftime("%H:%M:%S")))
        time.sleep(4)
    raise RuntimeError("%s超时" % tag)


def comfy_pull(h, out):
    for o in h["outputs"].values():
        for im in o.get("images", []):
            q = urllib.parse.urlencode({"filename": im["filename"], "subfolder": im.get("subfolder", ""),
                                        "type": im.get("type", "output")})
            with urllib.request.urlopen(COMFY + "/view?" + q, timeout=120) as r, open(out, "wb") as f:
                f.write(r.read())
            return out
    raise RuntimeError("没有产物")


def to_input(path):
    dst = os.path.join(INDIR, os.path.basename(path))
    if os.path.abspath(path) != os.path.abspath(dst):
        shutil.copyfile(path, dst)
    return "nike/" + os.path.basename(path)


def gen_graph(prompt, w, h, seed, ref=None):
    refs = [r for r in (ref or []) if r and os.path.exists(r)] if isinstance(ref, (list, tuple)) else (
        [ref] if ref and os.path.exists(ref) else [])
    im = _CFG["image"]
    g = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": im["unet"], "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": im["text_encoder"], "type": "qwen_image", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": im["vae"]}},
        "4": {"class_type": "EmptyLatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
        "5": {"class_type": "TextEncodeQwenImage21", "inputs": {
            "clip": ["2", 0], "prompt": prompt,
            "negative_prompt": im.get("negative_prompt") or "低分辨率，低画质，肢体畸形，手指畸形，蜡像感，人脸无细节，构图混乱",
            "resolution": int(im.get("resolution") or 1024)}},
        "6": {"class_type": "KSampler", "inputs": {
            "model": ["1", 0], "positive": ["5", 0], "negative": ["5", 1], "latent_image": ["4", 0],
            "seed": seed, "steps": int(im.get("steps") or 25), "cfg": float(im.get("cfg") or 1.0),
            "sampler_name": im.get("sampler") or "euler", "scheduler": im.get("scheduler") or "simple",
            "denoise": 1.0}},
        "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["3", 0]}},
        "8": {"class_type": "SaveImage", "inputs": {"images": ["7", 0], "filename_prefix": "nike/studio"}},
    }
    if refs:
        g["5"]["inputs"]["vae"] = ["3", 0]
        for i, r in enumerate(refs[:3], 1):
            nid = str(8 + i)
            g[nid] = {"class_type": "LoadImage", "inputs": {"image": to_input(r)}}
            g["5"]["inputs"]["images.image_%d" % i] = [nid, 0]
    return g


BG = P.BG_SHEET


def expr_prompt(name, look, expr):
    """表情表：只改表情，五官发型照定妆；头部到胸口，平光。"""
    return ("单人表情特写，竖幅，头部到胸口，人物居中，平光均匀，浅灰背景，无文字；"
            "<image1> 是该角色定妆照，为唯一身份基准：五官、脸型、眉形、眼型、发型发饰照它，不许改；"
            "只改表情：%s；服饰露出领口即可；" % expr) + name + "，" + (look or "二十岁上下古典东方人物")


def card_prompt(name, look):
    return ("专业角色四视图设定图。<image1> 是该角色的定妆照，是唯一形象基准：五官、脸型、发型、发饰、"
            "服装款式与配色、材质纹理、鞋全部照它，不许改。画面横向排版四列，从左到右依次为：第一列人物头部高清特写（头顶到胸口，"
            "头部占满该列，发型发饰完整）；第二列全身正面站立；第三列全身背面站立，背对镜头、看不到脸、后发收拢；"
            "第四列全身标准 90 度侧面站立，只露一只眼。四列人物为同一人，五官、脸型、发型、发饰、服装、材质、配色完全一致；"
            "四列等高，脚底在同一条基线上，每列居中，列间留白均匀；不添加分割线、边框、标注文字；" + BG +
            name + "，" + (look or "二十岁上下古典东方人物，素色古装"))


def portrait_prompt(name, look, has_ref=False):
    if has_ref:
        return ("单人定妆照，竖幅全身，人物居中，头顶与脚底留白充足，正面微侧 15 度站立，视线看向镜头，神情平静；"
                "<image1> 只提供这张脸：五官、脸型、眉眼神态、发型发长照它，不许改；"
                "服装鞋帽按下面描述重新穿，不要沿用参考图里的衣服："
                + (look or "素色古装长衫配长裙") + "；" + BG + name)
    return ("单人定妆照，竖幅全身，人物居中，头顶与脚底留白充足，正面微侧 15 度站立，视线看向镜头，神情平静，"
            + BG + name + "，" + (look or "二十岁上下古典东方人物，素色古装"))


def single_prompt(kind, name, look):
    if kind == "scene":
        return ("单张场景素材图，无人入镜，平视视角；" + (look or "古风室内，木质梁柱与青砖地面，窗棂漏光") +
                "；" + name + "；画面干净，光线均匀，无文字无人物")
    if kind == "character":
        return ("单张人物定妆素材图，全身立姿，人物居中，脚部完整入画，纯浅灰背景，平光均匀，无文字无道具；"
                + name + "；" + (look or "二十岁上下古典东方人物，古装"))
    return ("单张道具素材图，纯浅灰背景，正侧面 45 度视角，物件完整不裁切，材质与纹样清晰，无投影干扰；"
            + name + "；" + (look or "古风器物，做旧材质") + "；不写任何文字")


# ---------- 任务执行 ----------

POOL_TEXT = ThreadPoolExecutor(max_workers=2, thread_name_prefix="text")
POOL_GPU = ThreadPoolExecutor(max_workers=1, thread_name_prefix="gpu")
LOCK = threading.Lock()


def enqueue(kind, ref, lane, note=""):
    con = db()
    cur = con.execute("INSERT INTO jobs(kind,ref,lane,note,created,updated) VALUES(?,?,?,?,?,?)",
                      (kind, ref, lane, note, now(), now()))
    jid = cur.lastrowid
    con.commit()
    con.close()
    (POOL_TEXT if lane == "text" else POOL_GPU).submit(run_job, jid)
    log("入队 #%d %s lane=%s" % (jid, kind, lane))
    return jid


def set_job(jid, status=None, note=None):
    con = db()
    if status is not None:
        con.execute("UPDATE jobs SET status=?, updated=? WHERE id=?", (status, now(), jid))
    if note is not None:
        con.execute("UPDATE jobs SET note=?, updated=? WHERE id=?", (note[:400], now(), jid))
    con.commit()
    con.close()


def backfill_inframe(eid):
    """给已有分镜补【入画】：只按"镜头里真看得见的人"算，不要按全文人名扫。"""
    con = db()
    shots = [dict(r) for r in con.execute("SELECT * FROM shots WHERE ep_id=? ORDER BY no", (eid,))]
    con.close()
    if not shots:
        raise RuntimeError("该集还没有分镜")
    lines = []
    for s in shots:
        f = _fields(s["prompt"] or "")
        lines.append("镜%d｜景别:%s｜画面:%s｜台词:%s" % (
            s["no"], f.get("景别", ""), (f.get("画面内容") or "")[:70], (s["line"] or "")[:20]))
    names = []
    if shots:
        con = db()
        ep = con.execute("SELECT novel_id FROM eps WHERE id=?", (eid,)).fetchone()
        if ep:
            names = [r["name"] for r in con.execute(
                "SELECT name FROM assets WHERE kind='character' AND novel_id=? ORDER BY id DESC",
                (ep["novel_id"],))]
        con.close()
    sysmsg = "你是分镜场记。只输出 JSON，不要解释。只判断镜头画面里真正看得见的人。"
    usr = ("下面是一集的 12 镜。给每镜标“入画人物”：镜头画面里真正看得见的人；只在台词里被提到、"
           "只在画外带起风、只有背影露出、纯空镜道具镜，都算无人。\n"
           "输出 {\"shots\":[{\"no\":1,\"cast\":\"名字，多人用逗号分隔，无人写空\"}]}\n"
           "本片可用人名：%s\n\n%s" % ("、".join(names) or "苏清鸢、周子轩", "\n".join(lines)))
    data = llm_json(sysmsg, usr)
    got = {int(x["no"]): ("、".join(map(str, x.get("cast"))) if isinstance(x.get("cast"), (list, tuple))
                          else str(x.get("cast") or "")).strip()
           for x in (data.get("shots") or []) if x.get("no")}
    con = db()
    for s in shots:
        cast = got.get(int(s["no"]), "")
        pr = re.sub(r"【入画】[^；]*；?", "", s["prompt"] or "")
        pr = pr.replace("【动作节拍】", "【入画】%s；【动作节拍】" % (cast or "空镜，无人"), 1)
        con.execute("UPDATE shots SET prompt=?, updated=? WHERE ep_id=? AND no=?", (pr, now(), eid, s["no"]))
    con.commit()
    con.close()
    log("第 %d 集【入画】补齐 %d 镜" % (eid, len(shots)))


def do_inframe(jid, eid):
    return backfill_inframe(eid)


def run_job(jid):
    con = db()
    j = con.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
    con.close()
    set_job(jid, "running")
    fn = {"split": do_split, "shots": do_shots, "extract": do_extract, "gen": do_gen,
          "shotimg": do_shot_img, "auto": do_auto, "video": do_video, "inframe": do_inframe,
          "bootstrap": boot.do_bootstrap, "variant": do_variant}[j["kind"]]
    try:
        fn(jid, j["ref"])
        set_job(jid, "done")
    except Exception as e:
        set_job(jid, "error", str(e))
        log("任务 #%d 失败：%s" % (jid, e))


CHAP_RE = re.compile(r"^[　\s]*(第[一二三四五六七八九十百千零两0-9]+[章节回幕])([^\n]{0,24})", re.M)
TIME_JUMP = ("次日", "翌日", "第二日", "三日后", "三日之后", "半个月后", "半月后", "一个月后", "当晚", "夜里")
PLACE_JUMP = ("回到", "来到", "进了", "出了", "进了府", "出府", "进城", "后院", "前厅", "厅上", "堂上",
              "院里", "门口", "门外", "廊下")
SEP_RE = re.compile(r"^[※*＊—=]{2,}$", re.M)


def split_by_story(text):
    """按集/章/剧情单元拆，不按字数硬切。返回 [{'title','text','src'}]"""
    heads = list(CHAP_RE.finditer(text))
    if len(heads) >= 3:
        out = []
        for i, m in enumerate(heads):
            end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
            body = text[m.start():end].strip()
            out.append({"title": (m.group(2) or m.group(1)).strip()[:12] or "第%d集" % (i + 1),
                        "text": body, "src": m.group(1)})
        log("按章节标记拆出 %d 集" % len(out))
        return out
    para = [p.strip() for p in re.split(SEP_RE, text) if p.strip()]
    if len(para) >= 3:
        log("按场次分隔符拆出 %d 集" % len(para))
        return [{"title": p[:12], "text": p, "src": "场次%d" % (i + 1)} for i, p in enumerate(para)]

    # 无章节：以事件边界为断点，字数只在断不开时兜底
    blocks = [p for p in re.split(r"\n+", text) if p.strip()]
    out, buf, hard = [], [], 0

    def flush(tag):
        nonlocal buf
        if buf:
            out.append({"title": buf[0][:12], "text": "\n".join(buf), "src": tag})
            buf = []

    for i, p in enumerate(blocks):
        nxt = blocks[i + 1] if i + 1 < len(blocks) else ""
        buf.append(p)
        hard += len(p)
        boundary = nxt.startswith(TIME_JUMP) or nxt.startswith(PLACE_JUMP) or p.endswith(("。", "！", "？"))
        if hard >= 800 and boundary:
            flush("剧情%d" % (len(out) + 1))
            hard = 0
        elif hard >= 1600:  # 找不到边界时兜底，仍切在段落末
            flush("剧情%d(长)" % (len(out) + 1))
            hard = 0
    flush("剧情%d" % (len(out) + 1))
    log("按剧情单元拆出 %d 集" % len(out))
    return out


REQ_TAGS = ("【镜号】", "【段位】", "【时长】", "【景别】", "【运镜】", "【角度】", "【画面内容】", "【结束锁定】", "【转场】")


def check_ep(eid):
    """预处理区自检：不过关不进生产队列"""
    con = db()
    ep = con.execute("SELECT * FROM eps WHERE id=?", (eid,)).fetchone()
    shots = [dict(r) for r in con.execute("SELECT * FROM shots WHERE ep_id=? ORDER BY no", (eid,))]
    chars = [dict(r) for r in con.execute("SELECT * FROM assets WHERE kind='character' AND novel_id=?", (ep["novel_id"],))]
    scenes = [dict(r) for r in con.execute("SELECT * FROM assets WHERE kind='scene' AND novel_id=?", (ep["novel_id"],))]
    con.close()
    it = []

    def add(k, ok, hint):
        it.append({"k": k, "ok": bool(ok), "hint": hint})

    add("拆书", bool(ep["text"]), "本集有正文")
    add("分镜", shots and len(shots) >= 4, "至少 4 镜，实际 %d" % len(shots))
    miss = [s["no"] for s in shots if not all(t in (s["prompt"] or "") for t in REQ_TAGS)]
    add("分镜字段齐", shots and not miss, "缺字段的镜：%s" % ("、".join(map(str, miss)) if miss else "无"))
    total = sum(float(s["dur"] or 0) for s in shots)
    add("单集时长", 45 <= total <= 80, "合计 %.1fs（45–80s）" % total)
    gap = [s["no"] for s in shots if s["no"] > 1 and "【起始状态】" not in (s["prompt"] or "")]
    add("镜间对账", shots and not gap, "缺起始状态的镜：%s" % ("、".join(map(str, gap)) if gap else "无"))
    locked = [c for c in chars if c["portrait"]]
    unl = [c["name"] for c in locked if not c["locked"]]
    add("人物定妆", bool(locked), "已出定妆 %d/%d" % (len(locked), len(chars)))
    add("人物锁定", locked and not unl, "未锁：%s" % ("、".join(unl) if unl else "无"))
    add("场景底图", any(s["single"] for s in scenes), "已出场景图 %d/%d" % (sum(1 for s in scenes if s["single"]), len(scenes)))
    same = len({(c["look"] or "") for c in chars if c["portrait"]}) == len([c for c in chars if c["portrait"]])
    add("服装不撞", same, "同色同款会认不出人" )
    return {"items": it, "pass": all(x["ok"] for x in it)}


def do_split(jid, nid):
    con = db()
    nv = con.execute("SELECT * FROM novels WHERE id=?", (nid,)).fetchone()
    con.close()
    text = nv["text"]
    nchap = len(list(CHAP_RE.finditer(text)))
    mode = "chapter" if nchap >= 3 else "story"
    eps, how = [], "规则"
    if llm_cfg():
        try:
            data = llm_json(
                "你是短剧改编编辑。只输出 JSON，不许改写原文。",
                "把小说拆成竖屏短剧集。输出 {\"episodes\":[{\"no\":1,\"title\":\"4-8字\",\"text\":\"本集原文片段\"}]}。\n"
                "判定顺序：1) 原文有 3 个以上「第N章/回」→ 一章一集，章标题即集标题；"
                "2) 已有「第N集」标记 → 按原集；3) 有场次分隔块 → 一块一集；"
                "4) 都没有 → 按剧情单元切（一个目标→阻碍→转折算一集，卡点停在悬念上）。\n"
                "禁止按字数机械切；禁止把一场戏或一句对话劈成两半；text 必须是原文连续片段，"
                "按顺序覆盖全书，不重叠、不改写、不省略；每集 60-90 秒（约 800-1400 字）；总集数≤80。\n"
                "本文识别到章节数：%d。\n\n小说：\n%s" % (nchap, text[:30000]))
            cand = [e for e in (data.get("episodes") or []) if isinstance(e, dict) and (e.get("text") or "").strip()]
            eps, how = cand, "LLM"
        except Exception as ex:
            log("LLM 拆书失败，回落规则：%s" % str(ex)[:120])
    if eps:
        bad = []
        for e in eps:
            if e["text"].strip() not in text:
                bad.append("非原文")
        if bad:
            log("LLM 拆书校验失败（%d 集改写了原文），回落规则" % len(bad))
            eps, how = [], "规则"
    if not eps:
        for i, s in enumerate(split_by_story(text), 1):
            eps.append({"no": i, "title": s["title"], "text": s["text"]})
    con = db()
    for r in con.execute("SELECT id FROM eps WHERE novel_id=?", (nid,)):
        con.execute("DELETE FROM shots WHERE ep_id=?", (r[0],))
    con.execute("DELETE FROM eps WHERE novel_id=?", (nid,))
    for e in eps:
        con.execute("INSERT INTO eps(novel_id,no,title,text,src,created) VALUES(?,?,?,?,?,?)",
                    (nid, e["no"], e.get("title", ""), e["text"], e.get("src", ""), now()))
    con.execute("UPDATE novels SET chapters=?, split_mode=? WHERE id=?", (nchap, mode, nid))
    con.commit()
    con.close()
    log("拆书 %d 字 / 识别章节 %d / 拆出 %d 集 / 方式 %s / 引擎 %s" % (
        len(text), nchap, len(eps), "按章" if mode == "chapter" else "按剧情", how))


ACT_N = ("推门", "推开", "走进", "走入", "踏入", "坐下", "落座", "起身", "站起", "起身", "拍在", "拍到",
         "抬起", "抬眼", "抬头", "转身", "回头", "递", "接过", "收起", "退后", "后退", "跪下", "低头",
         "走近", "走到", "迈步", "抱住", "提", "端起", "放下", "落下", "拔出", "挥", "看向", "盯着",
         "皱眉", "沉下", "冷笑", "笑", "叹气", "探头", "缩回", "走出", "越过", "掀", "扶", "按住",
         "摩挲", "翻开", "合上", "压着", "甩", "砸", "握住")

SHOT_SIZE_RULE = [
    ("推门|推开|走进|走入|踏入|走出|迈步", "全景（交代环境与人物的进出）"),
    ("坐下|落座|起身|站起|走近|走到|退后|后退|跪下|转身|回头|扶|掀", "中景（带全身动作关系）"),
    ("拍在|递|接过|端起|放下|按住|握住|翻开|合上|压着|甩|砸|拔出|挥", "近景（手上动作与道具同框）"),
    ("抬眼|抬头|看向|盯着|皱眉|冷笑|叹气|缩回|沉下", "近景（胸口以上，视线明确）"),
    ("", "近景（胸口以上）"),
]

ANGLE_RULE = [
    ("拍在|砸|甩|放下|按住|压着", "机位：俯拍桌面视角，道具位于前景"),
    ("抬眼|抬头|看向|盯着|皱眉", "机位：正打，视线越过镜头指向对方"),
    ("转身|回头|退出|走出|探头|缩回", "机位：侧后三十度，人物转身带出空间"),
    ("跪下|低头", "机位：略低机位仰拍"),
    ("递|接过|端起", "机位：过肩，前景是接物一方的手与肩背"),
    ("", "机位：平视，正打"),
]


def _act_of(sent):
    for v in ACT_N:
        p = sent.find(v)
        if p >= 0:
            tail = re.sub(r"[「」『』\s]", "", sent[p:p + 9])
            return tail
    return ""


SHOT_SLOTS = [
    ("钩子", "大特写", "缓推", "平视", 4),
    ("建立", "全景", "固定", "平视", 3.5),
    ("建立", "中景", "固定", "正打", 5),
    ("建立", "近景", "固定", "反打", 5),
    ("建立", "过肩", "手持轻微晃动", "过肩", 5),
    ("激化", "近景", "缓推", "平视", 4.5),
    ("激化", "中景", "固定", "俯拍", 4),
    ("激化", "特写", "固定", "视线对齐", 4),
    ("反转", "近景", "缓推", "略仰", 5),
    ("反转", "大特写", "固定", "平视", 4),
    ("卡点", "特写", "固定", "俯拍", 3.5),
    ("卡点", "中景", "固定", "平视", 4),
]
SLOT_NEEDS_LINE = {3, 4, 5, 6, 9, 10}

# 镜间状态账本：每镜「结束锁定」就是下一镜「起始状态」，{P}=本集主道具，{L}/{R}=左右人物
LOCK_TPL = [
    ("双手持{P}举至胸前", "看向堂内坐着的人", "{P}在手上，边角翘起", "机位在门槛内侧，朝堂内"),
    ("两人站定，相距两步，一人左一人右", "互相对视", "{P}在{L}手里", "机位退至堂中，广角交代"),
    ("{L}站定，重心前压", "直视{R}", "右手把{P}按在案上", "正打，{L}肩线略前"),
    ("{R}略后仰，右手扶扶手", "回望{L}", "双手空，右手在扶手上", "反打，越{L}肩"),
    ("{L}前倾半步进入画面", "盯住{R}的眼睛", "右手把{P}推到两人之间", "过肩，前景压{R}肩背"),
    ("{P}停在案面中央", "目光随{P}下移", "右手压在{P}上未离开", "平视，缓推至手部"),
    ("右手离开{P}，纸面留下压痕", "抬头看向对方", "右手收回半寸悬停", "俯拍案面，{P}居中"),
    ("{R}的指腹落在{P}边缘", "低头看{P}", "左手食指压住纸角", "视线对齐，{P}占画面下三分之二"),
    ("{L}立直，下颌微抬", "平视对方", "双手落到身侧，掌心朝内", "略仰，{L}占画面上三分之二"),
    ("眼睫一压，眼神变冷", "视线不移", "双手不动", "大特写眼与眉"),
    ("{P}压在案面中央，旁边茶盏未动", "无人入画", "空镜", "俯拍，桌面占满画面"),
    ("{R}起身半寸又停住", "看向{L}", "右手停在{P}上方", "平视，动作悬停后切黑"),
]


def lock_chain(prop, left, right):
    """按本集主道具与人物生成 12 镜的锁链，避免每集都写成"婚书"""
    P = prop or "卷宗"
    return [(a.replace("{P}", P).replace("{L}", left).replace("{R}", right),
             b.replace("{P}", P).replace("{L}", left).replace("{R}", right),
             c.replace("{P}", P).replace("{L}", left).replace("{R}", right),
             d.replace("{P}", P).replace("{L}", left).replace("{R}", right))
            for a, b, c, d in LOCK_TPL]


def _h3_of(no, stage, size, move, angle, body, line, prop, start_lock, end_lock, dur, cast=None):
    """按 H3 Ref2VA 六段写终稿：字段名英文固定，正文中文，两级时间轴"""
    cast = cast or ["主角"]
    sd = "；".join("<Subject %d> 是 <Picture %d> 中的人物 %s，身份与服装保持 <Picture %d> 一致"
                   % (i + 1, min(i + 1, 3), c, min(i + 1, 3)) for i, c in enumerate(cast[:2]))
    head = "[Shot 1] At 0.00s"
    beats = ("0.00-%.2fs 建立：%s；%.2f-%.2fs 预备：重心与视线先动；"
             "核心：%s；末 %.2fs 保持：%s" % (dur * 0.25, start_lock, dur * 0.25, dur * 0.5,
                                          body, dur * 0.5, end_lock))
    cam = "运镜：%s，%s；角度：%s；景别：%s" % (move, "小幅" if "轻微" in move else "匀速", angle, size)
    dlg = ("（S1）<d>[Chinese] %s</d>" % line) if line else "无对白"
    return ("subject_definitions: " + sd + "\n"
            "summary: keyframe completion\n"
            "retention_analysis: <Picture 1> fully_preserved 场景空间与陈设；<Picture 2> fully_preserved 人物身份与服装\n"
            "detailed_description: %s，%s；%s；%s；%s；结束锁定：%s\n"
            "overall_soundscape: 室内环境底噪，衣料摩擦与脚步，无音乐\n"
            "non_diegetic_music: N/A" % (head, stage, beats, cam, dlg, end_lock))


REACT_N = [
    "右手把婚书推过半个桌面，纸角停在对方手边",
    "对方手掌落在纸面，指腹压住婚书的一角",
    "左侧人物收回手，袖口扫过茶盏，茶盏纹丝未动",
    "右侧人物起身半寸又停住，手悬在纸面上方",
    "视线从纸面移到对方脸上，下颌收紧",
    "手指在纸角来回摩挲，纸面留下折痕",
]


def _slots_from_plan(plan, ep_no, text, cast):
    """LLM 已经给全字段：只做格式组装与兜底，不补模板句。"""

    def g(row, k, d=""):
        v = row.get(k)
        if isinstance(v, (list, tuple)):
            v = "、".join(str(x) for x in v if x is not None)
        v = str(v if v is not None else "")
        return v.strip() or d

    out = []
    for i, row in enumerate(plan, 1):
        size = g(row, "size", "中景")
        move = g(row, "move", "固定")
        ang = g(row, "angle", "平视")
        try:
            dur = float(row.get("dur") or 5)
        except Exception:
            dur = 5.0
        body = re.sub(r"[；\n]+", "，", g(row, "body"))
        cast0 = g(row, "cast")
        line = re.sub(r"[；\n]+", " ", g(row, "line"))[:40]
        prop = re.sub(r"[；\n]+", "、", g(row, "prop"))
        start = re.sub(r"[；\n]+", "，", g(row, "start"))
        end = re.sub(r"[；\n]+", "，", g(row, "end"))
        beat = re.sub(r"[；\n]+", "，", g(row, "beat"))
        seg = ["【镜号】%02d-%02d" % (ep_no, i), "【段位】" + g(row, "stage"),
               "【时长】%.1f" % dur, "【景别】" + size, "【运镜】" + move, "【角度】" + ang]
        if start:
            seg.append("【起始状态】" + start)
        seg.append("【画面内容】" + body)
        seg.append("【入画】" + (cast0 or "空镜，无人"))
        seg.append("【动作节拍】" + (beat or "单镜只做一个主动作"))
        spk = g(row, "speaker")
        if line and spk:
            seg.append("【说话人】" + spk)
        if line:
            seg.append("【台词】角色正在说：“%s”" % line)
        frame = re.sub(r"[；\n]+", "，", g(row, "frame"))
        if frame:
            seg.append("【构图】" + frame)
        if prop:
            seg.append("【道具】" + prop)
        if end:
            seg.append("【结束锁定】" + end)
        seg.append("【转场】" + (row.get("trans") or ("黑场" if i == len(plan) else "切")))
        pr = "；".join(seg)
        out.append({"no": i, "dur": int(round(dur)), "speaker": spk or None, "line": line,
                    "lines": json.dumps(row.get("lines") or [], ensure_ascii=False) if (row.get("lines") or []) else "",
                    "prompt": pr,
                    "meta": json.dumps({"cast": row.get("cast_list") or [],
                                        "prop": [x for x in (prop.split("、") if prop else []) if x],
                                        "scene": g(row, "scene")}, ensure_ascii=False),
                    "h3": _h3_of(i, row.get("stage") or "", size, move, ang, body, line, prop,
                                 start, end, dur, cast)})
    return out


def _slots_of(text, ep_no=1, cast=None, plan=None):
    """有 LLM 计划 → 按 LLM 的 12 镜组稿；没有才走规则兜底（离线也能出稿）。"""
    plan = [p for p in (plan or []) if isinstance(p, dict) and p.get("body")]
    if len(plan) >= 4:
        return _slots_from_plan(plan, ep_no, text, cast or [])
    raw = [s.strip() for s in re.split(r"(?<=[。！？])", text) if s.strip()]
    merged = []
    for s in raw:
        if merged and len(merged[-1]) < 22:
            merged[-1] += s
        else:
            merged.append(s)
    items = []
    for sent in merged:
        q = re.findall(r"「(.+?)」", sent)
        items.append({"line": q[0] if q else "", "act": _act_of(sent),
                      "desc": re.sub(r"[「」]", "", sent).strip()[:44],
                      "prop": "、".join([p for p in PROP_N if p in sent][:2])})
    lines = [x for x in items if x["line"]]
    acts = [x for x in items if not x["line"]] or items
    out, li, ai, ri = [], 0, 0, 0
    prop0 = next((x["prop"] for x in items if x["prop"]), "")
    main_prop = (prop0.split("、")[0] if prop0 else "")
    LK = lock_chain(main_prop, "左侧人物", "右侧人物")
    react = [s.replace("婚书", main_prop or "卷宗") for s in REACT_N]
    plan = plan or []
    prev_end = ""
    for i, (stage, size, move, angle, dur) in enumerate(SHOT_SLOTS, 1):
        p = plan[i - 1] if i <= len(plan) else {}
        it = None
        if i == 1:
            it = {"line": "", "prop": prop0, "desc": "",
                  "act": ("%s的一角与按在纸上的手，纸边压着茶盏的杯沿" % main_prop) if main_prop
                  else "袖口与指尖的特写，衣料纹理清晰，背景只剩一片虚化的木色"}
        elif i == 2:
            it = {"line": "", "act": "两人站定，一人在左一人在右，中间隔着条案", "prop": prop0, "desc": ""}
        if it and p.get("body"):
            it["act"] = p["body"]
        if it is None:
            if i in SLOT_NEEDS_LINE and lines:
                it = dict(lines[li % len(lines)])
                li += 1
            else:
                it = dict(acts[ai] if ai < len(acts)
                          else {"line": "", "act": react[ri % len(react)], "prop": prop0, "desc": ""})
                ai += 1
                ri += 1
        if p.get("body"):
            it["act"] = p["body"]
        if p.get("line"):
            it["line"] = p["line"]
        if p.get("prop"):
            it["prop"] = p["prop"]
        body = it.get("act") or it.get("desc") or "两人对坐，谁都没有先开口"
        size2 = p.get("size") or size
        move2 = p.get("move") or move
        angle2 = p.get("angle") or angle
        if i > 1:
            prev_lock = prev_end
        else:
            prev_lock = ""
        cur = LK[i - 1]
        end_str = list(cur)
        if p.get("end"):
            end_str = [p["end"], cur[1], cur[2], cur[3]]
        end_join = "；".join(end_str)
        prev_end = end_join
        seg = ["【镜号】%02d-%02d" % (ep_no, i), "【段位】" + stage, "【时长】%.1f" % dur,
               "【景别】" + size2, "【运镜】" + move2, "【角度】" + angle2]
        if i > 1:
            seg.append("【起始状态】" + prev_lock)
        seg.append("【画面内容】" + body)
        seg.append("【入画】" + (it.get("cast") or "空镜，无人"))
        seg.append("【动作节拍】建立→预备→核心→保持，单镜只做一个主动作")
        if it.get("line"):
            seg.append("【台词】角色正在说：“%s”" % it["line"][:40])
        if it.get("prop"):
            seg.append("【道具】" + it["prop"] + "，位置与前后镜一致")
        seg.append("【结束锁定】" + end_join)
        seg.append("【转场】" + ("黑场" if i == len(SHOT_SLOTS) else "切"))
        pr = "；".join(seg)
        out.append({"no": i, "dur": dur, "speaker": None, "line": it.get("line") or "", "prompt": pr,
                    "h3": _h3_of(i, stage, size2, move2, angle2, body, it.get("line") or "",
                                 it.get("prop") or "", prev_lock, end_join, dur, cast)})
    return out


def llm_plan_shots(text, ep_no, cast, prop, prev_tail="", index_txt=""):
    """LLM 出整张分镜：字段全由 LLM 填，镜数按本集内容量推，代码只做校验。"""
    _s0, _s1 = (PROJ.P.get("shot_sec") or [3.0, 5.0])[:2]
    _est = max(10.0, len(text) / 12.0)
    _nmin, _nmax = max(3, int(_est / _s1)), max(4, int(_est / _s0) + 1)
    _sent = len(re.findall(r'。|！|？|；', text))
    _nmax = min(_nmax, max(4, _sent + 2))
    sysmsg = ("你是竖屏短剧分镜师，只输出 JSON。你写的每一句都会直接变成画面指令，所以："
              "不写'气氛紧张''互相对视'这类看不出画面的空话；不写解释；台词逐字取自原文。")
    schema = [
        '{"shots":[{"no":1,',
        '"stage":"段位，取下方可用段位之一",',
        '"dur":"按本镜台词字数或动作拍数算，3.0-5.0，别一律写 5",',
        '"size":"大特写|特写|近景|中景|过肩|全景",',
        '"move":"缓推|固定|手持轻微晃动|横移|拉|摇",',
        '"angle":"平视|俯拍|略仰|正打|反打|过肩|视线对齐",',
        '"frame":"本镜英文构图句一行，例如 close-up, her hand and the paper fill the lower half",',
        '"speaker":"本镜说话人，必须是 cast 里的名字；line 非空必填",',
        '"lines":"[{speaker,line}] 一镜多人对话用，最多 3 句；单人留空数组",',
        '"start":"第 0 秒入画那个人身上的具体状态",',
        '"body":"30-60字，只写这一镜唯一一个主动作",',
        '"cast":[{"name":"入画人物，只能从可用人物里选","costume":"这套衣服的名字，没换装就写基础装"}],',
        '"line":"原文台词逐字，没人说话留空",',
        '"prop":["本镜主道具，最多 2 个，只能取资产索引里已登记的道具名；没有就空数组"],',
        '"end":"本镜结束时最显眼的状态",',
        '"scene":"本镜发生的场景，取资产索引里已登记的场景名，同集尽量复用同一处",',
        '"beat":"动作节拍，写具体过程"}]}',
    ]
    usr = ("把下面这一集拆成若干镜。本集正文 %d 字，按中文叙事 12 字/秒估约 %d 秒；"
           "单镜 %s-%s 秒，所以镜数量级在 %d-%d 之间，按台词密度和动作拍数自己定，"
           "不许为凑数加空镜、加没人没动作的过场。可用段位：%s。\n"
           "输出 JSON 结构：%s\n"
           "硬规则：\n"
           "1) 相邻两镜不得同景别同机位，至少三成是大特写或特写；\n"
           "2) 每镜只做一个主动作，不许一镜两拍；\n"
           "3) start 的主语必须是本镜 cast 里的人；\n"
           "4) 台词逐字取自原文，不新编；\n"
           "5) 最后一镜停在悬念，动作悬停后切黑；\n"
           "6) 场景限定在同一处连续空间；\n"
           "7) cast 是对象数组，每人写清 name 和 costume（这套衣服，没换装写 基础装），"
           "name 写正文里出现的完整姓名，不许用「女主/男主」代称；索引里有这套衣服就沿用那个服装名，"
           "没有就按正文写这套衣服叫什么；禁止写 image 编号。\n"
           "可用人物：%s；本集主道具：%s。\n资产索引（编号＝每套图唯一对应，同人换装另占号）：\n%s\n上一集结尾（仅用于衔接）：%s\n本集剧情：\n%s"
           % (len(text), int(_est), _s0, _s1, _nmin, _nmax,
              "、".join(PROJ.P.get("stages") or []), "".join(schema),
              "、".join(cast) or "从正文里认人，写完整姓名", prop or "无", index_txt or "（暂无，先写名字即可）",
              prev_tail[-200:], text[:8000]))
    data = llm_json(sysmsg, usr)
    texts = lambda v: "".join(map(str, v)) if isinstance(v, (list, tuple)) else str(v or "")
    rows = [r for r in (data.get("shots") or []) if isinstance(r, dict) and r.get("body")]
    ok = []
    for r in rows:
        c = r.get("cast") or ""
        pairs = []
        if isinstance(c, list):
            for it in c:
                if isinstance(it, dict):
                    nm = str(it.get("name") or "").strip()
                    cost = str(it.get("costume") or "").strip()
                else:
                    nm, _, cost = str(it).strip().partition("·")
                    cost = cost.strip()
                if not nm:
                    continue
                nm = next((n for n in cast if n == nm or (n in nm and len(nm) <= len(n) + 6)), "")
                if not nm:
                    continue
                pairs.append((nm, "" if cost in ("", "基础装") else cost))
        else:
            c = re.sub(r"[（(]image\d+[）)]", "", str(c))
            for x in re.split(r"[、，,]+", c):
                x = x.strip("· ")
                if not x:
                    continue
                nm, _, cost = x.partition("·")
                nm = next((n for n in cast if n == nm.strip()), "")
                if nm:
                    pairs.append((nm, cost.strip()))
        keep = [p[0] for p in pairs]
        r["cast"] = "、".join(n + ("·" + c2 if c2 else "") for n, c2 in pairs)
        r["cast_list"] = [{"name": n, "costume": c2} for n, c2 in pairs]
        pp = r.get("prop")
        if isinstance(pp, list):
            pp = [str(x).strip() for x in pp if str(x).strip()]
        else:
            pp = [x.strip() for x in re.split(r"[、，,]+", str(pp or "")) if x.strip()]
        r["prop"] = "、".join(pp[:2])
        ln = texts(r.get("line")).strip().strip("「」“”")
        r["line"] = ln if ln and ln in text else ""
        st = texts(r.get("start")).strip()
        if st and not any(n in st for n in keep):
            st = ""                          # 起始状态的主语不是本镜入画的人 → 丢弃
        r["start"] = st
        # 说话人必须在 cast 内；多句里的每句也校验
        sp0 = texts(r.get("speaker")).strip()
        r["speaker"] = sp0 if sp0 in keep else ""
        if r["line"] and not r["speaker"]:
            r["line"] = ""              # 没人认领的台词不入镜，避免乱绑音色
        dl, keep2 = [], []
        for d in (r.get("lines") or []):
            if not isinstance(d, dict):
                continue
            who, txt = texts(d.get("speaker")).strip(), texts(d.get("line")).strip().strip("「」“”")
            if who in keep and txt and txt in text:
                keep2.append({"speaker": who, "line": txt})
        r["lines"] = keep2 if len(keep2) > 1 else []
        ok.append(r)
    return ok


def _match_shots(prompt):
    """给一集镜头配场景底图与人物定妆（一镜一主脸：只挂最近的主角脸 + 场景）"""
    return prompt


def do_shots(jid, eid):
    con = db()
    ep = con.execute("SELECT * FROM eps WHERE id=?", (eid,)).fetchone()
    names = [r["name"] for r in con.execute(
        "SELECT name FROM assets WHERE kind='character' AND novel_id=?", (ep["novel_id"],)).fetchall()]
    names.sort(key=lambda x: ep["text"].find(x) if ep["text"].find(x) >= 0 else 9999)
    cast = names[:int(PROJ.P.get("cast_max") or 3)]
    props = [p for p in PROP_N if p in ep["text"]]
    con.close()
    plan, how = [], "规则"
    idx_txt = ""
    try:
        idx_txt = (director.asset_index(int(ep["novel_id"] or 0)).get("text") or "")[:1600]
    except Exception as ex:
        log("取资产索引失败：%s" % str(ex)[:80])
    if llm_cfg():
        try:
            plan = llm_plan_shots(ep["text"], ep["no"], cast, props[0] if props else "", index_txt=idx_txt)
            how = "LLM"
        except Exception as ex:
            log("LLM 分镜失败，回落规则：%s" % str(ex)[:120])
    if len(plan) < 4:
        plan, how = [], "规则"
    try:
        shots = _slots_of(ep["text"], ep["no"], cast, plan)
    except Exception as ex:
        log("分镜组装失败，整体回落规则：%s" % str(ex)[:120])
        shots, how = _slots_of(ep["text"], ep["no"], cast, []), "规则"
    con = db()
    con.execute("UPDATE eps SET shots=? WHERE id=?", (json.dumps(shots, ensure_ascii=False), eid))
    con.execute("DELETE FROM shots WHERE ep_id=?", (eid,))
    for s in shots:
        con.execute("INSERT INTO shots(ep_id,no,dur,speaker,line,prompt,h3,lines,meta,updated) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (eid, s.get("no"), s.get("dur", 5), s.get("speaker") or "", s.get("line") or "",
                     s.get("prompt") or "", s.get("h3") or "", s.get("lines") or "",
                     s.get("meta") or "", now()))
    con.commit()
    con.close()
    log("第 %d 集分镜 %d 镜（%s）" % (ep["no"], len(shots), how))
    try:
        r = director.sync_ep(eid)
        log("导演台已同步：项目 %s，%s 镜%s" % (r.get("id"), r.get("shots"),
                                          "（新建）" if r.get("created") else ""))
    except Exception as ex:
        log("导演台同步失败：%s" % str(ex)[:120])


SUR = ("赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦许何吕施张孔曹严华金魏陶姜谢邹苏潘葛范彭鲁"
       "马苗方俞任袁柳唐罗薛雷贺汤殷郝安常于傅齐康伍余顾孟黄萧尹姚邵汪毛狄明宋庞熊舒项"
       "祝董梁杜阮蓝季贾江童颜郭梅盛林钟徐邱骆高夏蔡田樊胡凌霍虞万管卢莫房裘解应宗丁宣"
       "邓单杭洪包左石崔吉龚程邢裴陆荣翁羊甄曲封车侯")
ROLE = ("老管家", "管家", "账房先生", "账房", "少爷", "小姐", "夫人", "掌柜", "师父", "公子",
        "娘娘", "太后", "护卫", "侍女", "皇后", "王爷", "门房", "小厮")
SCENE_N = "院府堂厅房楼阁殿祠街市营寨桥渡"
NAME_STOP = set("的了着在是不和与也就都又还便却么这那有没很最更太比让我你他她它们把被给向从到手眼头身心家院门堂屋市进开出上下来前后里外中间开口说完道问看站坐走起转身脸上低声轻声一句长案条")
SCENE_BAD = ("她", "他", "着", "了", "在", "往", "朝", "把", "又", "便", "却", "站", "走", "看", "抬", "点",
             "家", "回", "进", "出", "这", "那", "按", "拍", "带", "拿", "打", "开", "查", "抄", "翻",
             "推", "拉", "收", "盖", "塞", "坐", "蹲", "靠", "躺", "盯", "望")
PROP_N = tuple(PROJ.P.get("props") or ())


MALE_ROLE = ("管家", "少爷", "公子", "护卫", "侍卫", "王爷", "掌柜", "师父", "将军", "陛下", "公公", "小厮")
FEMALE_ROLE = ("小姐", "夫人", "侍女", "太后", "皇后", "娘娘", "公主", "姑娘", "嬷嬷")


def guess_sex(name, text):
    """从正文里的人称判性别：名字前后各 26 字内 她/他 谁多，就按谁"""
    f = m = 0
    for mt in re.finditer(re.escape(name), text):
        w = text[max(0, mt.start() - 26):mt.start()] + text[mt.end():mt.end() + 26]
        f += w.count("她")
        m += w.count("他") - (1 if "其他" in w else 0)
    if f > m:
        return "f"
    if m > f:
        return "m"
    return ""


def look_for(name, sex=""):
    """同一个名字永远得到同一段外形描述，保证定妆与四视图文字一致。sex: m/f/空（按角色词猜）"""
    guess_m = (any(r in name for r in MALE_ROLE) and not any(r in name for r in FEMALE_ROLE)) \
        or name.endswith(("先生", "掌柜", "管家", "公公", "小厮", "门房", "师父", "大人", "老爷"))
    male = sex == "m" or (sex != "f" and guess_m)
    old = ("老" in name) or ("嬷嬷" in name) or ("公" in name and "公" != name)
    key = sum(ord(c) for c in name)
    age = "六十岁上下，皱纹清晰，须发花白" if old else ("二十岁上下，面容清瘦" if male else "二十岁上下，鹅蛋脸细眉")
    hair = (["束发戴玉冠，鬓角利落", "半束发配银冠，余发披肩",
             "全发束起，发绳素色"][key % 3] if male else
            ["高髻盘发，发丝梳得发亮", "半披长发，发尾束辫", "高髻加垂发",
             "双环望仙髻，鬓角贴花"][key % 4])
    orn = (["白玉冠配素银簪", "黑铁发扣配皮绳"][(key // 3) % 2] if male else
           ["珍珠花冠配金枝发簪", "银质花钿配玉钗", "珠串步摇垂至肩",
            "素银簪配细金链"][(key // 3) % 4])
    c1, c2 = [("米白", "月白"), ("藕荷", "浅青"), ("黛青", "灰白"),
              ("茶褐", "赭红"), ("霜白", "鸦青")][(key // 7) % 5]
    if old:
        c1, c2 = "茶褐", "灰白"
    if male:
        return (age + "，方脸剑眉，肤色偏麦色；" + hair + "，配" + orn +
                "；上身" + c1 + "色交领右衽长衫，窄袖收口；腰间" + c2 + "色布带，佩玉扣；"
                "下身" + c2 + "色长裤，黑色布靴")
    sex = "四十岁上下，眼角有细纹" if old else age
    outer = ["大袖纱质外袍，袖口垂落至膝", "披帛斜搭左肩", "对襟褙子外罩"][(key // 11) % 3]
    return (sex + "，皮肤偏白，浅淡妆；" + hair + "，配" + orn +
            "；上身" + c1 + "色交领右衽长衫，" + outer + "；腰间" + c2 + "色束带，垂双穗；"
            "下身" + c2 + "色长裙，裙摆及地，白色布鞋")


def rule_extract(text):
    items, seen = [], set()

    def add(kind, name, look, sex=""):
        if name in seen or len(name) < 2:
            return
        seen.add(name)
        items.append({"kind": kind, "name": name, "look": look, "sex": sex})

    for r in ROLE:
        if text.count(r) >= 1:
            sx = guess_sex(r, text)
            add("character", r, look_for(r, sx), sx)
    cnt = {}
    for i, ch in enumerate(text):
        if ch in SUR and i + 2 <= len(text):
            for k in (3, 4):
                cand = text[i:i + k]
                if len(cand) == k and all("\u4e00" <= c <= "\u9fa5" for c in cand):
                    cnt[cand] = cnt.get(cand, 0) + 1
    for n, c in sorted(cnt.items(), key=lambda x: -x[1]):
        need = 1 if (len(n) == 3 and n[0] in SUR) else 2
        if len(n) == 3 and (n[1] in NAME_STOP or n[2] in NAME_STOP):
            continue
        if c >= need and not any(r in n for r in ROLE) and not n.endswith(("先生", "姑娘", "公子")):
            sx = guess_sex(n, text)
            add("character", n, look_for(n, sx), sx)
        if len(items) >= 10:
            break
    sc = {}
    for ch in SCENE_N:
        for m in re.finditer(r"[\u4e00-\u9fa5]{0,2}" + ch, text):
            n = m.group(0)
            if n[0] in SCENE_BAD or any(b in n[1:] for b in SCENE_BAD):
                continue
            sc[n] = sc.get(n, 0) + 1
    for n, c in sorted([x for x in sc.items() if (len(x[0]) >= 2 and x[1] >= 1) or (len(x[0]) == 1 and x[1] >= 2)],
                       key=lambda x: (-x[1], -len(x[0])))[:4]:
        add("scene", n, "古风场景，木质梁柱与青砖地面，窗棂漏光，暖色侧光")
    for p in PROP_N:
        if p in text:
            add("prop", p, "古风器物，做旧材质，细节清晰")
    keep = []
    for it in items:
        if any(o["kind"] == it["kind"] and o["name"] != it["name"] and it["name"] in o["name"]
               for o in items):
            continue
        keep.append(it)
    return keep[:12]


def do_extract(jid, eid):
    con = db()
    ep = con.execute("SELECT * FROM eps WHERE id=?", (eid,)).fetchone()
    con.close()
    items = []
    # 资产库按「书」为单位，所以抽一次就覆盖全书所有集，避免一集抽完把上一集刚抽的条目冲掉
    con0 = db()
    alltext = "\n".join(r["text"] for r in con0.execute(
        "SELECT text FROM eps WHERE novel_id=? ORDER BY no", (ep["novel_id"],)))
    n_ep = con0.execute("SELECT COUNT(*) c FROM eps WHERE novel_id=?", (ep["novel_id"],)).fetchone()["c"]
    con0.close()
    if llm_cfg():
        data = llm_json(
            "你是短剧美术。从剧本里提取人物、场景、道具，并为每个写生图用的外形描述。只输出 JSON。",
            "返回 JSON：{\"items\":[{\"kind\":\"character|scene|prop\",\"name\":\"名称\",\"sex\":\"m|f（人物必填）\","
            "\"look\":\"外形描述：年龄/脸型五官/发型发饰/服装颜色款式材质/鞋，200字内；场景写空间结构+材质+光源\"}]}。"
            "人物必出，按戏份排序，主角在前；男性写长衫长裤布靴，女性写长衫长裙布鞋，不得男女颠倒；"
            "场景取实际出现的场所，道具只取推动剧情的。\n\n剧本：\n" + alltext[:20000])
        items = data.get("items", [])
    if not items:
        items = rule_extract(alltext)
    con = db()
    # 只在第 1 集触发清理：清掉「房先生／她往前／按市」这类历史脏数据；已出图或已锁定的保留
    if ep["no"] == 1:
        for r in con.execute("SELECT id,locked,portrait,card,single FROM assets WHERE novel_id=? AND kind IN "
                             "('character','scene','prop')", (ep["novel_id"],)).fetchall():
            if r["locked"] or r["portrait"] or r["card"] or r["single"]:
                continue
            con.execute("DELETE FROM assets WHERE id=?", (r["id"],))
    for it in items:
        sx = it.get("sex") or ""
        row = con.execute("SELECT * FROM assets WHERE novel_id=? AND name=?",
                          (ep["novel_id"], it["name"])) .fetchone()
        if row:
            # 性别判错会导致定妆画成异性（周子轩被画成女人），发现就改外形并作废旧图
            bad = sx == "m" and "长裙" in (row["look"] or "") or sx == "f" and "长裤" in (row["look"] or "")
            if bad:
                con.execute("UPDATE assets SET look=?, sex=?, portrait='', card='', single='', locked=0, locked_at='' "
                            "WHERE id=?", (it.get("look", ""), sx, row["id"]))
                log("人物 %s 性别判错（原外形为异性），已重写外形并清空旧定妆，请重出" % it["name"])
            elif sx and not (row["sex"] or ""):
                con.execute("UPDATE assets SET sex=? WHERE id=?", (sx, row["id"]))
            continue
        con.execute("INSERT INTO assets(novel_id,kind,name,look,sex) VALUES(?,?,?,?,?)",
                    (ep["novel_id"], it.get("kind", "character"), it["name"], it.get("look", ""), sx))
    for r in con.execute("SELECT id FROM eps WHERE novel_id=?", (ep["novel_id"],)):
        con.execute("UPDATE eps SET assets_done=1 WHERE id=?", (r["id"],))
    con.commit()
    con.close()
    log("第 %d 集触发提取：全书 %d 集、%d 字，入库 %d 个资产" % (ep["no"], n_ep, len(alltext), len(items)))


def do_variant(jid, aid):
    con = db()
    j = con.execute("SELECT note FROM jobs WHERE id=?", (jid,)).fetchone()
    con.close()
    try:
        tag = json.loads(j["note"] or "{}")
    except Exception:
        tag = {}
    run_variant(aid, tag.get("label") or "变体", tag.get("look") or "")


def run_variant(aid, label, look_add):
    """同一人物换装：拿基准定妆图当身份锚，只改服装；seed 与基准一致，尽量不换脸。"""
    con = db()
    a = con.execute("SELECT * FROM assets WHERE id=?", (aid,)).fetchone()
    con.close()
    base = a["single"] or a["portrait"] or ""
    if not base:
        raise RuntimeError("%s 还没有基准定妆图，先出定妆再出换装" % a["name"])
    look = (a["look"] or look_for(a["name"], a["sex"])) + "。服装状态：" + (look_add or label) + "，发型与脸部保持不变"
    prompt = ("以 <image1> 里的同一人物为准：脸型、五官、发型发饰、身形、站姿、镜头角度、浅灰背景全部照抄不变，"
              "只把身上的衣服替换为：「%s」；全身立姿，双脚完整入画；画面内不出现任何文字" % (look_add or label))
    safe = re.sub(r"[^\w]", "", label)[:12]
    out = os.path.join(IMGDIR, "a%02d_%s_var_%s.png" % (aid, re.sub(r"[^\w]", "", a["name"]), safe))
    pid = comfy_post(gen_graph(prompt, SQ, SQ,
                               seed=1000 + aid + zlib.crc32(label.encode()) % 997, ref=[base]))
    h_ = comfy_wait(pid)
    comfy_pull(h_, out)
    con = db()
    con.execute("INSERT INTO asset_variants(asset_id,label,look,path,created) VALUES(?,?,?,?,?)",
                (aid, label, look_add or label, out, now()))
    con.commit()
    con.close()
    log("资产 %s 换装图 %s 完成" % (a["name"], label))


def do_gen(jid, aid):
    con = db()
    j = con.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
    con.close()
    mode = (j["note"] or "card").split("|")[0] or "card"
    set_job(jid, None, mode)
    run_gen(aid, mode)


def run_gen(aid, mode):
    con = db()
    a = con.execute("SELECT * FROM assets WHERE id=?", (aid,)).fetchone()
    con.close()
    name, look = a["name"], a["look"] or look_for(a["name"], a["sex"] if "sex" in a.keys() else "")
    if a["locked"] and mode in ("portrait", "card"):
        raise RuntimeError("%s 已锁定，先解锁再重出" % name)
    if mode == "expr":
        base = a["portrait"] if a["portrait"] and os.path.exists(a["portrait"]) else ""
        if not base:
            raise RuntimeError("%s 还没有定妆，先出定妆再出表情" % name)
        paths = []
        for k, e in enumerate(EXPRESSIONS):
            out = os.path.join(IMGDIR, "a%02d_%s_expr%d.png" % (aid, re.sub(r"[^\w]", "", name), k))
            pid = comfy_post(gen_graph(expr_prompt(name, look, e), SQ, SQ, seed=2000 + aid * 7 + k, ref=[base]))
            h_ = comfy_wait(pid, jid=None, tag="表情 %s" % e)
            comfy_pull(h_, out)
            if os.path.exists(out):
                paths.append(out)
            log("资产 %s 表情 %s 出图完成" % (name, e))
        con = db()
        con.execute("UPDATE assets SET expr=?, status='done' WHERE id=?", (json.dumps(paths, ensure_ascii=False), aid))
        con.commit()
        con.close()
        return
    if mode == "portrait":
        ref = a["ref"] if a["ref"] and os.path.exists(a["ref"]) else []
        prompt, w, h = portrait_prompt(name, look, bool(ref)), PW, PH
        out = os.path.join(IMGDIR, "a%02d_%s_portrait.png" % (aid, re.sub(r"[^\w]", "", name)))
    elif mode == "single":
        ref = a["ref"] if a["ref"] and os.path.exists(a["ref"]) else []
        prompt = single_prompt(a["kind"], name, look)
        w = h = SQ
        out = os.path.join(IMGDIR, "a%02d_%s_single.png" % (aid, re.sub(r"[^\w]", "", name)))
    else:
        prompt, w, h = card_prompt(name, look), 1936, 1290
        ref = []
        for c in (a["portrait"], a["ref"]):
            if c and os.path.exists(c):
                ref = [c]
                break
        out = os.path.join(IMGDIR, "a%02d_%s_card.png" % (aid, re.sub(r"[^\w]", "", name)))
    pid = comfy_post(gen_graph(prompt, w, h, seed=1000 + aid, ref=ref))
    h_ = comfy_wait(pid)
    comfy_pull(h_, out)
    con = db()
    col = {"portrait": "portrait", "card": "card", "single": "single"}[mode]
    con.execute("UPDATE assets SET %s=?, status='done' WHERE id=?" % col, (out, aid))
    con.commit()
    con.close()
    log("资产 %s %s 出图完成" % (name, mode))
    # 出一张图 = 一份资产 = 一个 TP 号，立刻进索引，不等整条链跑完
    try:
        import director as _d
        con = db()
        a = con.execute("SELECT name,kind,novel_id,single FROM assets WHERE id=?", (aid,)).fetchone()
        con.close()
        img = a["single"] if a else ""
        if img:
            _d.registry_add(int(a["novel_id"]), "asset:%d" % aid, a["name"], img, aid, a["kind"])
    except Exception as e:
        log("登记 TP 号失败：%s" % str(e)[:100])


# ---------- 分镜 / 整集 ----------

SHOT_SIZES = ["全景（交代环境）", "中景（半身动作）", "近景（胸口以上）",
              "特写（面部情绪）", "中景（半身动作）", "特写（眼神与手上细节）"]
ANGLES = ["机位：正面中轴线，%s 面向镜头",
          "机位：越肩过肩，前景用 %s 的肩背做虚化",
          "机位：侧后三十度反打，%s 半侧脸",
          "机位：略高俯拍，%s 位于画面左三分之一",
          "机位：平视正打，%s 视线朝画面右侧",
          "机位：近距平视，%s 占画面三分之二"]
STYLE = PROJ.P.get("style_prompt") or P.STYLE

# 中式厅堂的"匾额/立轴/字画"是模型的强先验：场景名一提"正堂"，背景就自己挂一幅带字立轴，
# 到 i2v 会被逐帧放大成竖排"字幕"（实测镜9）。出图前一律从场景描述与画面内容里抹掉这些词。
SCENE_JUNK = re.compile("|".join(re.escape(w) for w in (PROJ.P.get("set_dressing") or ["匾额", "立轴"])))


def clean_scene(t):
    t = SCENE_JUNK.sub("", t or "")
    t = re.sub(r"[，、；]{2,}", "，", t)
    return t.strip("，、； 。")


def cn_of(s):
    t = re.sub(r"<[^>]+>", "", s["prompt"] or "")
    cn = "".join(re.findall(r"[\u4e00-\u9fa5，、：；！？]", t))
    return re.sub(r"[，、]+$", "", cn)[:70]


def seam_cols(path):
    """检出左右拼版接缝：整列几乎同一暗值，说明画面被竖切成两格"""
    from PIL import Image
    im = Image.open(path).convert("L").resize((256, 64))
    px = im.load()
    bad = 0
    for x in range(24, 232):
        v = [px[x, y] for y in range(64)]
        if max(v) - min(v) < 14 and sum(v) / 64.0 < 32:
            bad += 1
    return bad > 3


def seam_rows(path):
    """检出上下拼版接缝：整行几乎全黑且无变化，说明模型把画面切成了多格"""
    from PIL import Image
    im = Image.open(path).convert("L").resize((64, 256))
    px = im.load()
    bad = 0
    for y in range(24, 232):
        v = [px[x, y] for x in range(64)]
        if max(v) - min(v) < 14 and sum(v) / 64.0 < 32:
            bad += 1
    return bad > 3


def shot_image(eid, no):
    con = db()
    ep = con.execute("SELECT * FROM eps WHERE id=?", (eid,)).fetchone()
    s = con.execute("SELECT * FROM shots WHERE ep_id=? AND no=?", (eid, no)).fetchone()
    chars = [dict(c) for c in con.execute(
        "SELECT id,name,portrait,card,ref,expr,locked,look,sex,voice,voice_text FROM assets WHERE kind='character' AND novel_id=? ORDER BY locked DESC, id",
        (ep["novel_id"],))]
    scen = [dict(c) for c in con.execute(
        "SELECT name,look,single FROM assets WHERE kind='scene' AND novel_id=? ORDER BY id",
        (ep["novel_id"],))]
    prev = con.execute("SELECT img FROM shots WHERE ep_id=? AND no=?", (eid, no - 1)).fetchone()
    ep_txt = "".join(((r["prompt"] or "") + (r["line"] or ""))
                     for r in con.execute("SELECT prompt,line FROM shots WHERE ep_id=?", (eid,)))
    con.close()
    if not s:
        raise RuntimeError("没有镜 %s" % no)
    txt = (s["prompt"] or "") + (s["line"] or "")
    f = {}
    for m in re.finditer(r"【(.+?)】\s*([^；\n]*)", s["prompt"] or ""):
        f[m.group(1).strip()] = m.group(2).strip(" ；;，,")
    # 挂谁以【入画】为准：空镜/无人 → 一张人像都不挂
    in_ = f.get("入画", "")
    nobody = bool(re.search(r"无人|空镜|无人出入|没有人物", in_)) if in_ else False
    names = [c for c in chars if c["name"] in in_] if in_ else [c for c in chars if c["name"] in txt]
    if in_ and not names:
        nobody = True
    pick = names[:int(PROJ.P.get("cast_max") or 3)]
    prev_img = prev["img"] if prev and prev["img"] and os.path.exists(prev["img"]) else ""
    # 场景按本镜文字挑最合适的一张底图（以前固定取第一张，会把整集都画进同一个院子）
    sc = None
    for c in scen:
        key = re.sub(r"^(%s)" % "|".join(PROJ.P.get("scene_prefix") or []), "", c["name"] or "").strip() if PROJ.P.get("scene_prefix") else (c["name"] or "").strip()
        if key and key in txt:
            sc = c
            break
    if sc is None and scen:
        RULES = [(a, b) for a, b in (PROJ.P.get("scene_rules") or [])]
        for shot_re, scene_re in RULES:
            if re.search(shot_re, txt):
                for c in scen:
                    if re.search(scene_re, c["name"] or ""):
                        sc = c
                        break
            if sc:
                break
    if sc is None and scen:
        sc = scen[0]
    scene_img = ""
    if sc and sc["single"] and os.path.exists(sc["single"]):
        scene_img = sc["single"]

    # 空间基准：只用场景底图 + 人物定妆，不挂上一镜，避免机位被锁死
    refs, notes = [], []
    who = "、".join(c["name"] for c in pick)
    lead = pick[0] if pick else None
    other = pick[1] if len(pick) > 1 else None
    size = f.get("景别") or SHOT_SIZES[(no - 1) % len(SHOT_SIZES)]
    angle = f.get("角度") or "平视"
    for k, v in P.ANGLE_REWRITE.items():
        if k in angle:      # "过肩"会让模型在前景凭空补一个人的肩背（实测镜5 出现粉衣第三人）
            angle = angle.replace(k, v)
    move = f.get("运镜") or "固定"
    # 特写/大特写不挂场景底图：底图自带的前景桌案与纸卷会被一起搬进来，越近景越明显
    close_up = any(k in size for k in ("特写", "大特"))
    if scene_img and not close_up:
        refs.append(scene_img)
        notes.append("空间、陈设、材质与光源以 <image{n}> 为准，房间结构不得改变")
    if lead:
        p = lead["portrait"] or lead["ref"]
        if p and os.path.exists(p):
            refs.append(p)
            notes.append("<image{n}> 是 %s 的唯一定妆基准：五官、脸型、发型、这套服装照它，不得换衣" % lead["name"])
    if other:
        p2 = other["portrait"] or other["ref"]
        if p2 and os.path.exists(p2) and len(refs) < 3:
            refs.append(p2)
            notes.append("<image{n}> 是 %s 的脸和这身衣服，与上一位是两个人，两张脸不得互换、不得融合" % other["name"])
    env = clean_scene((sc["look"] if sc else "") or "")[:70] or (sc["name"] if sc else "古风室内")
    body = clean_scene(f.get("画面内容") or cn_of(s))
    # 只出现一个人时，把画面内容里其他人的名字换成"对方"，否则模型会照名字再补一个人（实测镜9 双头）
    if lead and not other:
        for c in sorted(chars, key=lambda x: -len(x["name"])):
            if c["name"] != lead["name"] and c["name"] in body:
                body = body.replace(c["name"], "对方")
    # "探出半张脸"会被模型理解成"再画一张探出来的脸"，结果同一个人出现两次
    if lead and not other:
        body = re.sub(r"从?门框后?探出[^，。；]*脸", "半个身子藏在门框后", body)
        body = re.sub(r"只露(?:出)?[^，。；]*眼", "被门框挡住一侧", body)
    if nobody or not lead:
        # 空镜/道具镜：只画现象，不写人名、不写因果，避免模型补手补人
        for cn in {c["name"] for c in chars}:
            body = body.replace(cn, "")
        prompt = P.FRAME_EMPTY % (env, size, angle, move, body)
        prompt += P.GUARD_EMPTY
    else:
        # 结构化分镜只取画面需要的字段；"分镜"二字会诱导模型画多格漫画，必须换成剧照口径
        prompt = P.FRAME_SHOT % (env, size, angle, move, body)
        if other:
            prompt += "；画面中只有这两个人：%s 在画面左侧，%s 在画面右侧，两人长相不同、不换边、不融合" % (
                lead["name"], other["name"])
        else:
            prompt += "；画面中只出现一个人：%s，只此一张脸，其他人不入镜" % lead["name"]
    pp = [p for p in PROP_N if p in txt][:3]
    prompt += ("；画面内道具仅限：" + "、".join(pp)) if pp else "；画面内不出现剧本未提及的道具"
    prompt += "；本镜按上述景别与机位重新取景，人体比例正常，手脚完整不外翻，不要复刻参考图的全身正面构图，不要拼贴、不要多格"
    # 首帧画的是"动作起手那一瞬"，不是动作完成的姿势；否则模型只画一个立正站桩的人
    # 起始状态只在本镜入画人物身上成立时才用（分镜里常残留上一镜的状态，会把人画错）
    st0 = (f.get("起始状态") or "").strip(" 。")
    if st0 and lead and lead["name"] not in st0:
        st0 = ""
    if st0:
        prompt += P.GUARD_POSE_START % st0
    else:
        prompt += P.GUARD_POSE_PLAIN
    if not nobody:
        prompt += P.GUARD_STANCE
    # 纸面/卷轴/灯笼一律不准带字：字会被视频阶段当成字幕逐帧放大烧上去
    prompt += P.GUARD_PAPER_SMALL
    if re.search(r"婚书|书信|信纸|手札|纸页|纸角|卷轴|文书|契", txt):
        prompt += P.GUARD_PAPER_SINGLE
    if re.search(r"灯", txt):
        prompt += P.GUARD_LANTERN
    prompt += P.GUARD_NO_EXTRA_PAPER
    if close_up and lead:
        prompt += P.GUARD_CLOSEUP
    prompt += P.GUARD_BG_PLAIN
    if re.search(r"门框|门外|门口|廊|檐", txt) and lead:
        prompt += P.GUARD_DOOR_BG
    for i, n in enumerate(notes, 1):
        prompt += "；" + n.replace("{n}", str(i))
    prompt += "；" + STYLE

    out = os.path.join(IMGDIR, "ep%02d_s%02d.png" % (ep["no"], no))
    # 首帧重出时用偏移量换种子（ComfyUI 对同 seed 会命中缓存）；调试时把提示词落盘
    try:
        seed_off = int(open("/root/nike/tmp/seedoff.txt").read().strip())
    except Exception:
        seed_off = 0
    try:
        open("/root/nike/tmp/last_img_prompt_%02d.txt" % no, "w", encoding="utf-8").write(prompt)
    except Exception:
        pass
    for k in range(4):
        pid = comfy_post(gen_graph(prompt, 864, 1536, seed=97 * ep["no"] + 13 * no + 419 * k + seed_off, ref=refs[:3]))
        comfy_pull(comfy_wait(pid), out)
        hit = seam_rows(out) or seam_cols(out)
        if not hit:
            break
        log("镜%d 出成拼贴（%s），换种子重出（第 %d 次）" % (no, hit, k + 2))
    con = db()
    con.execute("UPDATE shots SET img=?, status='frame', updated=? WHERE ep_id=? AND no=?",
                (out, now(), eid, no))
    con.commit()
    con.close()
    return out


def do_shot_img(jid, eid):
    con = db()
    j = con.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
    con.close()
    no = int((j["note"] or "1").split("|")[0])
    set_job(jid, None, "镜%d 出图中" % no)
    shot_image(eid, no)
    log("第 %d 集 镜%d 首帧出图完成" % (eid, no))


def agent_post(ep_no, shots):
    req = urllib.request.Request(AGENT + "/jobs",
                                 data=json.dumps({"ep": ep_no, "shots": shots}).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def do_auto(jid, eid):
    con = db()
    ep = con.execute("SELECT * FROM eps WHERE id=?", (eid,)).fetchone()
    n_shot = con.execute("SELECT count(*) FROM shots WHERE ep_id=?", (eid,)).fetchone()[0]
    con.close()
    if not n_shot:
        set_job(jid, None, "1/5 分镜")
        do_shots(jid, eid)
    set_job(jid, None, "2/5 资产")
    do_extract(jid, eid)
    con = db()
    chars = [dict(c) for c in con.execute(
        "SELECT id,name,portrait,locked FROM assets WHERE kind='character' AND novel_id=? ORDER BY id",
        (ep["novel_id"],))]
    con.close()
    for c in chars:
        if c["locked"] or c["portrait"]:
            set_job(jid, None, "3/5 人物 %s 已定妆，跳过" % c["name"])
            continue
        set_job(jid, None, "3/5 人物 %s 定妆" % c["name"])
        run_gen(c["id"], "portrait")
        set_job(jid, None, "3/5 人物 %s 四视图" % c["name"])
        run_gen(c["id"], "card")
        con = db()
        con.execute("UPDATE assets SET locked=1, locked_at=? WHERE id=?", (now(), c["id"]))
        con.commit()
        con.close()
        set_job(jid, None, "3/5 人物 %s 已出图并锁定" % c["name"])
    con = db()
    nos = [r[0] for r in con.execute("SELECT no FROM shots WHERE ep_id=? ORDER BY no", (eid,))]
    con.close()
    for i, no in enumerate(nos, 1):
        set_job(jid, None, "4/5 首帧 %d/%d 镜%d" % (i, len(nos), no))
        shot_image(eid, no)
    set_job(jid, None, "5/5 出片 %d 镜（H3 导演台）" % len(nos))
    render_ep_video(eid, jid=jid)
    log("第 %d 集整集自动跑完，视频已由 H3 导演台生成" % ep["no"])


# ---------- 出视频：MiniMax H3 导演台（10 册口径） ----------

_V = _CFG["video"]
H3_UNET_I2V = _V["unet_i2v"]
H3_UNET_R2V = _V["unet_r2v"]
H3_CLIP = _V["clip"]
H3_VVAE = _V["vae_video"]
H3_AVAE = _V["vae_audio"]
H3_W, H3_H, H3_FPS = int(_V["width"]), int(_V["height"]), int(_V["fps"])

TTS_URL = os.getenv("NDS_TTS", (_CFG.get("services") or {}).get("tts", "http://127.0.0.1:8182"))
VOICE_DIR = os.path.join(ROOT, "voices", "ref")


def tts_synth(text, ref_wav, ref_text="", name="v", speed=1.0):
    """按角色音色合成一句台词，返回 (wav 路径, 时长)。音色 = 角色的参考音频，不是全局默认。"""
    payload = json.dumps({"text": text, "ref_wav": ref_wav, "ref_text": ref_text,
                          "speed": speed, "name": name}, ensure_ascii=False).encode()
    req = urllib.request.Request(TTS_URL + "/tts", data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=900) as r:
        d = json.loads(r.read().decode())
    if not d.get("ok"):
        raise RuntimeError("TTS 失败: %s" % d)
    return d["path"], float(d.get("dur") or 0.0)
VIDDIR = os.path.join("/root/ComfyUI", _CFG["paths"]["comfy_output"])


def _fields(p):
    f = {}
    for t in (p or "").split("；"):
        if t.startswith("【") and "】" in t:
            k, v = t[1:].split("】", 1)
            f[k] = v.strip()
    return f


def snap_frames(sec):
    n = int(round(max(0.2, float(sec)) * H3_FPS))
    n = max(n, 5)
    while (n - 5) % 17:
        n += 1
    return n


def idblock(c):
    """固定身份描述：每个镜头原样复用，不得改写（改了就会漂）。"""
    raw = (c.get("look") or "").replace("。", "，").strip("，")
    cut = raw[:110]
    if len(raw) > 110 and "，" in cut:
        cut = cut[:cut.rfind("，")]
    role = "女子" if (c.get("sex") or "") == "f" else "男子"
    return "保持同一角色：%s，%s，%s。不得改变脸型、发式、衣色与配饰" % (c["name"], role, cut or "外形以参考图为准")


def video_prompt_official(s, blocks, scene_name="", audio_note="", dialogue=False, n_audio=1,
                          scene_pic=1, prop_lines=None):
    """按官方 r2v / 多帧参考模板的组织：subject_definitions → detailed_description([Shot N]) → soundscape → music。
    blocks: [(角色dict, 脸图编号, 四视图编号)]，编号即 <Picture N> 的 N；场景固定 <Picture 1>。"""
    f = _fields(s["prompt"] or "")
    size = f.get("景别") or "中景"
    angle = f.get("角度") or "平视"
    move = f.get("运镜") or "固定"
    body = f.get("画面内容") or (cn_of(s) if s["prompt"] else "")
    lines = [P.VIDEO_HEADER, "subject_definitions:"]
    if scene_name:
        lines.append("<Picture %d> is the scene reference: %s，空镜，无人。" % (scene_pic, scene_name))
    for k, b in enumerate(blocks, 1):
        c, left, right = b[0], b[1], b[2]
        cost = b[3] if len(b) > 3 else ""
        role = "女子" if (c.get("sex") or "") == "f" else "男子"
        if left is None:   # i2v：没有人像参考图，只用文字把人钉在首帧里那个人身上
            lines.append("<Subject %d> is the %s in the first frame, %s。" % (
                k, "woman" if (c.get("sex") or "") == "f" else "man",
                (c.get("look") or "").replace("\n", " ")[:110]))
            continue
        look = cost or (c.get("look") or "").replace("\n", " ")[:110]
        en = "woman" if (c.get("sex") or "") == "f" else "man"
        lines.append("<Subject %d> is the %s in <Picture %d>, featuring %s，%s。"
                     % (k, en, left, role, look))
        if right:
            lines.append("<Picture %d> is the four-view turnaround of <Subject %d>，same costume and palette。"
                         % (right, k))
    for x in (prop_lines or []):
        lines.append(x)
    if audio_note:
        lines.append(audio_note)
    lines.append("")
    lines.append("detailed_description:")
    lines.append("[Shot 1] At 00:00.000，%s" % (body if body.endswith(("。", "，", "；")) else body + "。"))
    ang = angle
    for k, v in P.ANGLE_REWRITE.items():
        if k in ang:
            # "过肩"会让模型在画面前景凭空补一个人的肩背，且衣色随机（实测镜5 出现粉衣陌生人）
            ang = ang.replace(k, v)
    size_en = P.SHOT_EN.get(size, "medium shot")
    ang_en = P.ANGLE_EN.get(ang, ang)
    for k, v in P.ANGLE_EN.items():
        if k in ang:
            ang_en = v
            break
    move_en = P.MOVE_EN.get(move, "static camera")
    frame_llm = (f.get("构图") or "").strip()
    lines.append("Composition: %s，%s，%s。" % (size_en, ang_en, move_en))
    if frame_llm:
        lines.append(frame_llm if frame_llm.endswith(".") else frame_llm + ".")
    lines.append(P.FRAME_LOCK)
    # 功能句一律英文：中文里的"不切镜""不加字"会被模型当作字幕画上去（实测烧字）
    lines.append(P.VIDEO_RULES)
    lines.append("")
    if dialogue:
        aud_lbl = "、".join("<Audio %d>" % (k + 1) for k in range(max(1, n_audio)))
        lines.append("overall_soundscape: 只有 %s 的人物对白原声，环境底噪压到极轻，无旁人说话。" % aud_lbl)
        lines.append("non_diegetic_music: 无")
    else:
        lines.append(P.SOUNDSCAPE)
        lines.append(P.MUSIC)
    neg = P.VIDEO_NEG
    if not blocks:
        neg += ", no people, no hands"
    lines.append(neg + ".")
    return "\n".join(lines)


def video_prompt(s, idblocks=None, scene_name="", use_names=False):
    """按 H3 一致性指南组织：固定身份段 → 场景 → 只改动作 → 镜头 → 收尾。"""
    f = _fields(s["prompt"] or "")
    size = f.get("景别") or "中景"
    angle = f.get("角度") or "平视"
    move = f.get("运镜") or "固定"
    body = f.get("画面内容") or (cn_of(s) if s["prompt"] else "")
    if body and not body.endswith(("。", "，", "；")):
        body += "。"
    parts = []
    for b in (idblocks or []):
        parts.append(b + "。")
    if scene_name:
        parts.append("场景：%s。" % scene_name)
    parts.append("只改动作：%s" % body)
    parts.append("%s镜头，%s，运镜%s。One continuous take, no cuts, no on-screen text." % (size, angle, move))
    return "".join(parts)


def video_graph(ep, shots, chars, scene_img, use_r2v, seed, scene_name="", use_expr=True, fmt="v4", slots_map=None):
    g = {
        "1": {"class_type": "UNETLoader",
              "inputs": {"unet_name": H3_UNET_R2V if use_r2v else H3_UNET_I2V, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": H3_CLIP, "type": "minimax", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": H3_VVAE}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": H3_AVAE}},
        "28": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["1", 0],
                 "shift_video": float(_V.get("shift_video") or 12.0),
                 "shift_audio": float(_V.get("shift_audio") or 3.0)}},
    }
    groups, total = {}, 0
    for i, s in enumerate(shots):
        dur = min(max(float(s["dur"] or 4.0), 4.0), 5.0)
        gid = "g%d" % i
        f0 = _fields(s["prompt"] or "")
        slots = (slots_map or {}).get(int(s["no"]))
        if use_r2v:
            # 槽位即图号：导演台把图挂到哪个槽位，就按 <Picture 1..N> 顺序送 H3，
            # 提示词只说「第 N 张是谁/哪套衣服/哪个场景/什么道具」，动作归正文。
            pl, scene_pic = [], 1
            if slots:
                refs, blocks, idblocks = [], [], []
                for kind, label, look, path in slots[:9]:
                    if not (path and os.path.exists(path)):
                        continue
                    refs.append(to_input(path))
                    real = len(refs)
                    name, cost = (label.split("·", 1) + [""])[:2] if "·" in label else (label, "")
                    if kind == "scene":
                        scene_pic, scene_name = real, label
                        continue
                    if kind == "prop":
                        pl.append("<Picture %d> is the prop %s，形制、材质、色以这张为准。" % (real, label))
                        continue
                    c = next((x for x in chars if x["name"] == name), None)
                    if c:
                        blocks.append((c, real, None, cost))
                        idblocks.append(idblock(c))
                    else:
                        pl.append("<Picture %d> is %s。" % (real, label))
                if not refs:
                    raise RuntimeError("第 %d 集镜 %s 的图位全是空的，先挂图" % (ep["no"], s["no"]))
                # 人名一律换「她/他」：中文名会被当字幕烧到画面上
                s2 = dict(s)
                p2 = s["prompt"] or ""
                for c in chars:
                    cn = c["name"] or ""
                    if cn and cn in p2:
                        p2 = p2.replace(cn, "她" if (c.get("sex") or "") == "f" else "他")
                s2["prompt"] = p2
            else:
                refs, idblocks, blocks = [], [], []
                if not (scene_img and os.path.exists(scene_img)):
                    raise RuntimeError("第 %d 集没有场景底图；r2v 的参考第 1 张必须是场景。先出场景图，或缺首帧的镜改用 i2v" % ep["no"])
                refs.append(to_input(scene_img))
                txt = (s["prompt"] or "") + (s["line"] or "")
                size = f0.get("景别", "中景")
                inf = f0.get("入画")   # 有【入画】就只认它，不再按全文扫人名
                best = {}
                for c in chars:  # 同名只认最新一条（id 最大），避免挂旧版定妆
                    if inf is not None:
                        hit = (c["name"] in inf) and ("无人" not in inf)
                    else:
                        hit = c["name"] in txt
                    if hit and (c["name"] not in best or c["id"] > best[c["name"]]["id"]):
                        best[c["name"]] = c
                for c in sorted(best.values(), key=lambda c: c["id"])[:3]:
                    ex = []
                    try:
                        ex = json.loads(c.get("expr") or "[]")
                    except Exception:
                        ex = []
                    # 特写/大特写 用表情表里那张头胸像当脸基准（比全身定妆更近），其余用定妆 + 四视图
                    face = (ex[0] if (use_expr and ex and "特写" in size) else c["portrait"])
                    idxs = []
                    for p in (face, c["card"]):
                        if p and os.path.exists(p) and to_input(p) not in refs:
                            refs.append(to_input(p))
                            idxs.append(len(refs))
                    idblocks.append(idblock(c))
                    if idxs:
                        blocks.append((c, idxs[0], idxs[1] if len(idxs) > 1 else idxs[0]))
                if not idblocks:
                    log("第 %d 集 镜 %d 没点名任何人物，本段只挂场景" % (ep["no"], s["no"]))
            rmap = {}
            for k, p in enumerate(refs[:9]):
                nid = "r%d_%d" % (i, k)
                g[nid] = {"class_type": "LoadImage", "inputs": {"image": p}}
                rmap["ref_image_%d" % k] = [nid, 0]
            vmap = {}
            tail = TAIL_HINT.get(int(s["no"]))
            if tail and os.path.exists(tail):
                tid = "tv%d" % i
                g[tid] = {"class_type": "VHS_LoadVideoPath",
                          "inputs": {"video": to_input(tail), "force_rate": 24,
                                     "custom_width": 0, "custom_height": 0,
                                     "frame_load_cap": 0, "skip_first_frames": 0,
                                     "select_every_nth": 1}}
                vmap["ref_video_0"] = [tid, 0]
            # 本镜对白：一句一轨，最多 3 句（官方 ref_audios 上限），按顺序交替开口
            dl = []
            try:
                dl = [d for d in (json.loads(s.get("lines") or "[]") or []) if (d.get("line") or "").strip()]
            except Exception:
                dl = []
            if not dl and (s.get("speaker") or "").strip() and (s.get("line") or "").strip():
                dl = [{"speaker": s["speaker"], "line": s["line"]}]
            amap, notes, adurs, unbound = {}, [], [], []
            for j, d in enumerate(dl[:3]):
                spk = (d.get("speaker") or "").strip()
                cand = [c for c in chars if c["name"] == spk and (c.get("voice") or "")
                        and os.path.exists(c["voice"])]
                vc = max(cand, key=lambda x: x["id"]) if cand else None
                if not vc:
                    unbound.append(spk or "?")
                    continue
                wav, adur = tts_synth(d["line"].strip(), vc["voice"], vc.get("voice_text") or "",
                                      "e%02d_s%02d_%d" % (ep["no"], s["no"], j))
                adurs.append(adur)
                aud = "a%d_%d" % (i, j)
                g[aud] = {"class_type": "LoadAudio", "inputs": {"audio": to_input(wav)}}
                amap["ref_audio_%d" % j] = [aud, 0]
                subj = next((k for k, b in enumerate(blocks, 1) if b[0]["name"] == spk), None)
                notes.append("<Audio %d> is the live voice track of <Subject %s>，第 %d 句台词原声，口型逐字对齐这一轨声音。" % (j + 1, subj or "speaker", j + 1))
            audio_note = ""
            if amap:
                if unbound:
                    log("镜 %d 说话人 %s 未绑音色，这几句没有声音" % (s["no"], "、".join(unbound)))
                audio_note = "\n".join(notes)
                if len(amap) > 1:
                    audio_note = audio_note + "\n多句对白按顺序交替开口：前一句说完后一句才张嘴，两人不重叠、不抢话，各自嘴动与自己的那一轨对齐。"
                need = sum(adurs)
                if need > 4.9:
                    log("镜 %d 台词合计 %.2fs 超 5 秒，按官方口径要拆镜" % (s["no"], need))
                lo, hi = (PROJ.P.get("shot_sec") or [3.0, 5.0])[:2]
                dur = round(snap_frames(min(max(need + 0.2, lo), hi)) / float(H3_FPS), 3)
            pr = (video_prompt_official(s2 if slots else s, blocks, scene_name, audio_note=audio_note,
                                        dialogue=bool(amap), n_audio=len(amap),
                                        scene_pic=scene_pic, prop_lines=pl)
                  if (fmt == "h3" or slots) else video_prompt(s, idblocks, scene_name))
            if vmap:
                pr = pr + ("\n<Video 1> is the last 24 frames of the previous shot. Continue its motion and posture exactly; "
                           "the opening frame matches the previous shot's final frame. Do not reset stance, do not re-enter, no cut.")
            try:
                open(os.path.join(ROOT, "tmp", "last_prompt.txt"), "w").write(pr)
            except Exception:
                pass
            g[gid] = {"class_type": "MiniMaxH3DirectorGroupReferenceToVideo",
                      "inputs": dict({"prompt": pr,
                                      "duration_sec": dur,
                                      "ref_image_size": "match", "ref_images": rmap},
                                     **({"ref_videos": vmap} if vmap else {}),
                                     **({"ref_audios": amap} if amap else {}))}
        else:
            # i2v：首帧已经锁死画面，提示词只补"这个人是谁 + 这五秒做什么"
            lid = "l%d" % i
            g[lid] = {"class_type": "LoadImage", "inputs": {"image": to_input(s["img"])}}
            inf = _fields(s["prompt"] or "").get("入画") or ""
            blocks = []
            if inf and "无人" not in inf:
                best = {}
                for c in chars:
                    if c["name"] in inf and (c["name"] not in best or c["id"] > best[c["name"]]["id"]):
                        best[c["name"]] = c
                for c in sorted(best.values(), key=lambda c: c["id"])[:2]:
                    blocks.append((c, None, None))
            s2 = dict(s)
            p2 = s2["prompt"] or ""
            for cn in {c["name"] for c in chars}:      # 中文人名一律换"她/他"：名字会被当字幕烧上去
                if cn and cn in p2:
                    sx = "她" if any(c["name"] == cn and (c.get("sex") or "") == "f" for c in chars) else "他"
                    p2 = p2.replace(cn, sx)
            p2 = p2.replace("一遍又一遍", "反复").replace("一遍", "反复")
            s2["prompt"] = p2
            pr = video_prompt_official(s2, blocks, scene_name) if fmt == "h3" else video_prompt(s2)
            try:
                open(os.path.join(ROOT, "tmp", "last_prompt_%d.txt" % s["no"]), "w").write(pr)
            except Exception:
                pass
            g[gid] = {"class_type": "MiniMaxH3DirectorGroupImageToVideo",
                      "inputs": {"prompt": pr, "duration_sec": dur, "first_frame": [lid, 0]}}
        groups["groups.group_%d" % i] = [gid, 0]
        total += snap_frames(dur)
    g["150"] = {"class_type": "MiniMaxH3DirectorGroupsCombine", "inputs": groups}
    g["5"] = {"class_type": "MiniMaxH3Director", "inputs": {
        "model": ["28", 0], "video_vae": ["3", 0], "audio_vae": ["4", 0], "clip": ["2", 0],
        "task_type": "r2v — 参考主体生视频(Reference to Video)" if use_r2v else "i2v — 图生视频(Image to Video)",
        "global_prompt": "", "bd_grp_sample": "采样设置", "cfg": float(_V.get("cfg") or 1.0), "seed": seed,
        "frame_rate": H3_FPS, "width": H3_W, "height": H3_H, "ref_max_size": int(_V.get("ref_max_size") or 864),
        "total_frames": total, "timeline_data": "",
        "steps": int(_V.get("steps") or 25), "sampler": _V.get("sampler") or "res_multistep",
        "scheduler": _V.get("scheduler") or "simple",
        "shift_video": float(_V.get("shift_video") or 12.0), "shift_audio": float(_V.get("shift_audio") or 3.0),
        "clear_vram_between_segments": bool(_V.get("clear_vram_between_segments", True)),
        ("r2v_groups" if use_r2v else "i2v_groups"): ["150", 0],
    }}
    g["6"] = {"class_type": "CreateVideo", "inputs": {"images": ["5", 0], "audio": ["5", 1], "fps": ["5", 2]}}
    g["7"] = {"class_type": "SaveVideo", "inputs": {"video": ["6", 0],
                                                    "filename_prefix": "video/nike_ep%02d_%d" % (ep["no"], seed),
                                                    "format": "auto", "codec": "auto"}}
    return g, total


def comfy_pull_video(h, out):
    os.makedirs(os.path.dirname(out), exist_ok=True)
    for o in (h.get("outputs") or {}).values():
        for key in ("images", "gifs", "video", "files"):
            for it in (o.get(key) or []):
                fn = it.get("filename") or ""
                if not fn.lower().endswith((".mp4", ".webm", ".mkv")):
                    continue
                q = urllib.parse.urlencode({"filename": fn, "subfolder": it.get("subfolder", ""),
                                            "type": it.get("type", "output")})
                with urllib.request.urlopen(COMFY + "/view?" + q, timeout=300) as r, open(out, "wb") as f:
                    f.write(r.read())
                return out
    raise RuntimeError("没有视频产物")


def render_ep_video(eid, nos=None, mode="auto", jid=None, use_expr=True, fmt="v4", slot_map=None):
    con = db()
    ep = con.execute("SELECT * FROM eps WHERE id=?", (eid,)).fetchone()
    all_shots = [dict(r) for r in con.execute(
        "SELECT * FROM shots WHERE ep_id=? ORDER BY no", (eid,))]
    chars = [dict(c) for c in con.execute(
        "SELECT id,name,portrait,card,ref,expr,locked,look,sex,voice,voice_text FROM assets WHERE kind='character' AND novel_id=? ORDER BY locked DESC, id",
        (ep["novel_id"],))]
    scen = [dict(c) for c in con.execute(
        "SELECT name,look,single FROM assets WHERE kind='scene' AND novel_id=? ORDER BY id", (ep["novel_id"],))]
    con.close()
    shots = [s for s in all_shots if (not nos or s["no"] in nos)]
    if not shots:
        raise RuntimeError("没有可出片的镜")
    sc = next((c for c in scen if c.get("single") and os.path.exists(c["single"])), None)
    scene_img = sc["single"] if sc else ""
    scene_name = (sc["name"] if sc else "")
    missing = [s["no"] for s in shots if not (s["img"] and os.path.exists(s["img"]))]
    use_r2v = (mode == "r2v") or bool(missing)
    if use_r2v and missing:
        log("第 %d 集 有 %d 镜没有首帧，整集走 r2v 多图参考" % (ep["no"], len(missing)))
    graph, total = video_graph(ep, shots, chars, scene_img, use_r2v, int(time.time()) % 99991 + ep["no"],
                               scene_name, use_expr, fmt, slots_map=slot_map)
    if jid:
        set_job(jid, None, "H3 出片中：%d 段 / %d 帧 / %s" % (len(shots), total, "r2v" if use_r2v else "i2v"))
    pid = comfy_post(graph)
    log("第 %d 集 出片提交 H3 导演台 %s（%d 段 %d 帧）" % (ep["no"], pid[:8], len(shots), total))
    h = comfy_wait(pid, timeout=3600 + 240 * len(shots), jid=jid, tag="H3 出片 %d 段" % len(shots))
    if len(shots) > 1:
        out = os.path.join(OUTDIR, "ep%02d" % ep["no"], "ep%02d_h3.mp4" % ep["no"])
    else:
        out = os.path.join(OUTDIR, "ep%02d" % ep["no"], "shot%02d_h3.mp4" % shots[0]["no"])
    comfy_pull_video(h, out)
    con = db()
    for s in shots:
        con.execute("UPDATE shots SET vir=?, status='video', updated=? WHERE ep_id=? AND no=?",
                    (out, now(), eid, s["no"]))
    con.commit()
    con.close()
    log("第 %d 集 出片完成 %s（%d 段）" % (ep["no"], out, len(shots)))
    return out


def do_video(jid, eid):
    con = db()
    j = con.execute("SELECT note FROM jobs WHERE id=?", (jid,)).fetchone()
    con.close()
    note = (j["note"] or "").strip()
    nos, mode, fmt = [], "auto", "v4"
    use_expr = True
    if note.startswith("{"):
        try:
            cfg = json.loads(note)
            nos = [int(x) for x in (cfg.get("nos") or [])]
            mode = cfg.get("mode") or "auto"
            use_expr = bool(cfg.get("expr", 1))
            fmt = cfg.get("fmt") or "v4"
        except Exception:
            pass
    return render_ep_video(eid, nos or None, mode=mode, jid=jid, use_expr=use_expr, fmt=fmt)


def dir_slots_of(pid, sid):
    """导演台该镜挂的图 → [(kind,label,look,path)]，按图位升序，就是 H3 的 <Picture 1..N>。
    人物/服装名从 dir_registry 按 asset_id 取（不是按图位号取），场景/道具同理。"""
    con = db()
    rows = [dict(r) for r in con.execute(
        "SELECT s.idx,s.path,s.asset_id,a.kind,a.look,a.name FROM dir_slots s "
        "LEFT JOIN assets a ON a.id=s.asset_id "
        "WHERE s.project_id=? AND s.shot_id=? AND s.kind='image' AND s.path<>'' ORDER BY s.idx",
        (pid, sid))]
    reg = {}
    for r in con.execute("SELECT asset_id,label FROM dir_registry WHERE asset_id IN "
                         "(SELECT asset_id FROM dir_slots WHERE project_id=? AND shot_id=?)",
                         (pid, sid)):
        if r["asset_id"]:
            reg[int(r["asset_id"])] = r["label"]
    con.close()
    out = []
    for r in rows:
        aid = int(r["asset_id"] or 0)
        lb = reg.get(aid) or r["name"] or ""
        out.append((r["kind"] or "character", lb, r["look"] or "", r["path"]))
    return out


def dir_runner(project, shot):
    """导演台真出片：项目绑定的剧集 + 本镜序号，出单镜分段，返回 mp4 路径。"""
    eid = int(project.get("ep_id") or 0)
    if not eid:
        raise RuntimeError("项目没有绑定剧集，真出片需要 ep_id")
    no = int(shot["ord"]) + 1
    TAIL_HINT.clear()
    if int(shot.get("continuity") or 0) and int(shot["ord"]) > 0:
        con = db()
        prev = con.execute("SELECT video FROM dir_shots WHERE project_id=? AND ord=?",
                           (int(project["id"]), int(shot["ord"]) - 1)).fetchone()
        con.close()
        ev = (prev["video"] if prev else "") or ""
        if ev and os.path.exists(ev):
            tail = os.path.join(ROOT, "tmp", "tail_p%03d_s%02d.mp4" % (int(project["id"]), no))
            os.makedirs(os.path.dirname(tail), exist_ok=True)
            r = subprocess.run(["ffmpeg", "-y", "-sseof", "-1.05", "-i", ev, "-an",
                                "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", tail],
                               capture_output=True, text=True)
            if r.returncode == 0 and os.path.exists(tail):
                TAIL_HINT[no] = tail
                log("导演台：镜 %d 挂上一镜末帧作为段间引导" % no)
    try:
        slots = dir_slots_of(int(project["id"]), int(shot["id"]))
        if slots:
            log("导演台：镜 %d 按图位送 %d 张参考（%s）" % (
                no, len(slots), "、".join(x[1] for x in slots)))
        return render_ep_video(eid, nos=[no], mode="r2v", jid=None, use_expr=True, fmt="v4",
                               slot_map={no: slots})
    finally:
        TAIL_HINT.clear()


director.set_runner(dir_runner)


# ---------- HTTP ----------

HTMLF = os.path.join(os.path.dirname(os.path.abspath(__file__)), "studio.html")
def page():
    """每次请求现读，改完 HTML 刷新即生效，不用重启。"""
    with open(HTMLF, "rb") as f:
        return f.read()


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        b = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def _json(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def log_message(self, *a):
        pass

    def do_GET(self):
        p = urllib.parse.urlparse(self.path)
        if p.path == "/":
            return self._send(200, page(), "text/html; charset=utf-8")
        if p.path == "/api/state":
            return self._send(200, self.state())
        if p.path == "/api/voices":
            out = []
            if os.path.isdir(VOICE_DIR):
                for f in sorted(os.listdir(VOICE_DIR)):
                    if f.lower().endswith(".wav"):
                        fp = os.path.join(VOICE_DIR, f)
                        out.append({"name": os.path.splitext(f)[0], "path": fp,
                                    "size": os.path.getsize(fp)})
            return self._send(200, {"voices": out})
        if p.path == "/api/ep":
            eid = int(urllib.parse.parse_qs(p.query).get("id", ["0"])[0])
            con = db()
            row = con.execute("SELECT id,no,title,shots FROM eps WHERE id=?", (eid,)).fetchone()
            con.close()
            if not row:
                return self._send(404, {"error": "no ep"})
            return self._send(200, {"id": row["id"], "no": row["no"], "title": row["title"],
                                    "shots": json.loads(row["shots"]) if row["shots"] else []})
        if p.path == "/api/file":
            fp = urllib.parse.parse_qs(p.query).get("p", [""])[0]
            if not fp.startswith(ROOT) or not os.path.exists(fp):
                return self._send(404, {"error": "no file"})
            ctype = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
                     "webp": "image/webp", "mp4": "video/mp4", "wav": "audio/wav",
                     "mp3": "audio/mpeg"}.get(fp.rsplit(".", 1)[-1].lower(), "application/octet-stream")
            size = os.path.getsize(fp)
            rng = self.headers.get("Range") or ""
            if rng.startswith("bytes="):
                a, _, b = rng[6:].partition("-")
                start = int(a) if a.strip() else 0
                end = int(b) if b.strip() else size - 1
                end = max(start, min(end, size - 1))
                self.send_response(206)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(end - start + 1))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                with open(fp, "rb") as f:
                    f.seek(start)
                    self.wfile.write(f.read(end - start + 1))
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            with open(fp, "rb") as f:
                self.wfile.write(f.read())
            return
        if p.path == "/api/sys":
            out = {}
            try:
                import subprocess
                q = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu",
                                    "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=8)
                line = (q.stdout or "").strip().splitlines()
                if line:
                    parts = [x.strip() for x in line[0].split(",")]
                    out = {"gpu": parts[0], "vram_used": int(parts[1]), "vram_total": int(parts[2]),
                           "util": int(float(parts[3]))}
            except Exception as e:
                out = {"error": str(e)}
            try:
                out["disk"] = int(round(__import__("shutil").disk_usage(ROOT).free / 1e9, 1))
            except Exception:
                pass
            return self._send(200, out)
        if p.path == "/api/agent":
            try:
                with urllib.request.urlopen(AGENT + "/status", timeout=10) as r:
                    return self._send(200, json.loads(r.read()))
            except Exception as e:
                return self._send(200, {"error": str(e), "jobs": [], "tasks": []})
        if p.path == "/director":
            fp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "director.html")
            if os.path.exists(fp):
                return self._send(200, open(fp, "rb").read(), "text/html; charset=utf-8")
            return self._send(404, {"error": "director.html 不存在"})
        if p.path.startswith("/api/dir/"):
            r = director.api_get(p.path, p.query)
            if r is not None:
                return self._send(200, r)
        self._send(404, {"error": "not found"})

    def do_POST(self):
        p = urllib.parse.urlparse(self.path).path
        body = self._json()
        try:
            if p.startswith("/api/dir/"):
                r = director.api_post(p, body)
                if r is not None:
                    return self._send(200, r)
            if p == "/api/novel":
                con = db()
                cur = con.execute("INSERT INTO novels(name,text,created) VALUES(?,?,?)",
                                  (body.get("name", "未命名小说"), body.get("text", ""), now()))
                nid = cur.lastrowid
                con.commit()
                con.close()
                log("小说入库 #%d %s %d 字" % (nid, body.get("name"), len(body.get("text", ""))))
                return self._send(200, {"id": nid})
            if p == "/api/split":
                return self._send(200, {"job": enqueue("split", int(body["novel_id"]), "text")})
            if p == "/api/bootstrap":
                return self._send(200, {"job": enqueue("bootstrap", int(body["novel_id"]), "text")})
            if p == "/api/shots":
                return self._send(200, {"job": enqueue("shots", int(body["ep_id"]), "text")})
            if p == "/api/extract":
                return self._send(200, {"job": enqueue("extract", int(body["ep_id"]), "text")})
            if p == "/api/upload":
                raw = body.get("data", "")
                if "," in raw:
                    raw = raw.split(",", 1)[1]
                nm = re.sub(r"[^\w\-]|\.\w+$", "", body.get("name", "ref"))[:24] or "ref"
                ext = (body.get("ext") or "png").lower()
                # 上传素材统一落 UPDIR，统一命名 u_<时间戳>_<名字>.<ext>，不参与资产索引
                fn = "u_%s_%s.%s" % (time.strftime("%Y%m%d%H%M%S"), nm, ext)
                dst = os.path.join(UPDIR, fn)
                open(dst, "wb").write(base64.b64decode(raw))
                log("上传素材 %s（只作参考，不入索引）" % fn)
                return self._send(200, {"path": dst})
            if p == "/api/asset":
                con = db()
                aid = body.get("id")
                fields = {k: body[k] for k in ("kind", "name", "look", "ref", "sex") if k in body}
                if aid:
                    if fields:
                        sets = ",".join("%s=?" % k for k in fields)
                        con.execute("UPDATE assets SET %s WHERE id=?" % sets,
                                    (*fields.values(), int(aid)))
                else:
                    cur = con.execute(
                        "INSERT INTO assets(novel_id,kind,name,look,ref) VALUES(?,?,?,?,?)",
                        (body.get("novel_id"), body.get("kind", "character"), body.get("name", "未命名"),
                         body.get("look", ""), body.get("ref", "")))
                    aid = cur.lastrowid
                con.commit()
                con.close()
                return self._send(200, {"id": aid})
            if p == "/api/asset/lock":
                con = db()
                locked = 1 if body.get("locked") else 0
                con.execute("UPDATE assets SET locked=?, locked_at=? WHERE id=?",
                            (locked, now() if locked else "", int(body["id"])))
                con.commit()
                con.close()
                log("人物 %s 锁定" % body["id"] if locked else "人物 %s 解锁" % body["id"])
                return self._send(200, {"ok": True, "locked": locked})
            if p == "/api/asset/variant":
                note = json.dumps({"label": body.get("label") or "变体",
                                   "look": body.get("look") or ""}, ensure_ascii=False)
                return self._send(200, {"job": enqueue("variant", int(body["asset_id"]), "gpu", note)})
            if p == "/api/asset/voice":
                con = db()
                con.execute("UPDATE assets SET voice=?, voice_text=? WHERE id=?",
                            (body.get("voice") or "", body.get("voice_text") or "", int(body["id"])))
                con.commit()
                con.close()
                log("人物 %s 绑定音色 %s" % (body["id"], os.path.basename(body.get("voice") or "")))
                try:
                    import director as _d
                    con = db()
                    a = con.execute("SELECT name,novel_id,voice FROM assets WHERE id=?", (int(body["id"]),)).fetchone()
                    con.close()
                    if a and a["voice"]:
                        _d.registry_add(int(a["novel_id"]), "voice:%d" % int(body["id"]),
                                        "%s·音色" % a["name"], a["voice"], int(body["id"]), "voice")
                except Exception as e:
                    log("登记 BM 号失败：%s" % str(e)[:80])
                return self._send(200, {"ok": True})
            if p == "/api/asset/del":
                con = db()
                con.execute("DELETE FROM assets WHERE id=?", (int(body["asset_id"]),))
                con.commit()
                con.close()
                return self._send(200, {"ok": True})
            if p == "/api/shot/save":
                con = db()
                if "h3" in body:
                    con.execute("UPDATE shots SET prompt=?, h3=?, updated=? WHERE ep_id=? AND no=?",
                                (body.get("prompt", ""), body.get("h3", ""), now(), int(body["ep_id"]), int(body["no"])))
                else:
                    con.execute("UPDATE shots SET prompt=?, updated=? WHERE ep_id=? AND no=?",
                                (body.get("prompt", ""), now(), int(body["ep_id"]), int(body["no"])))
                con.commit()
                con.close()
                log("第 %s 集 镜%s 分镜已手改" % (body["ep_id"], body["no"]))
                return self._send(200, {"ok": True})
            if p == "/api/shot/img":
                return self._send(200, {"job": enqueue("shotimg", int(body["ep_id"]), "gpu",
                                                       note=str(body.get("no", 1)))})
            if p == "/api/shot/redo":
                note = json.dumps({"mode": body.get("mode", "auto"), "nos": [int(body["no"])]})
                return self._send(200, {"job": enqueue("video", int(body["ep_id"]), "gpu", note)})
            if p == "/api/check":
                return self._send(200, check_ep(int(body["ep_id"])))
            if p == "/api/ep/auto":
                ck = check_ep(int(body["ep_id"]))
                if not ck["pass"]:
                    return self._send(200, {"error": "预处理未过关，不进生产队列", "items": ck["items"]})
                return self._send(200, {"job": enqueue("auto", int(body["ep_id"]), "gpu")})
            if p == "/api/ep/video":
                note = json.dumps({"mode": body.get("mode", "auto"),
                                   "nos": [int(x) for x in (body.get("nos") or [])],
                                   "expr": int(body.get("expr", 1)),
                                   "fmt": body.get("fmt") or "v4"})
                return self._send(200, {"job": enqueue("video", int(body["ep_id"]), "gpu", note)})
            if p == "/api/ep/inframe":
                return self._send(200, {"job": enqueue("inframe", int(body["ep_id"]), "text", "")})
            if p == "/api/gen":
                mode = body.get("mode", "card")
                con = db()
                cur = con.execute("INSERT INTO jobs(kind,ref,lane,created,updated,note) VALUES(?,?,?,?,?,?)",
                                  ("gen", int(body["asset_id"]), "gpu", now(), now(), mode))
                jid = cur.lastrowid
                con.commit()
                con.close()
                POOL_GPU.submit(run_job, jid)
                log("入队 #%d gen asset=%s %s" % (jid, body["asset_id"], mode))
                return self._send(200, {"job": jid})
            if p == "/api/llm":
                conf = json.load(open(PROVIDERS))
                items = conf if isinstance(conf, list) else list(conf.values())
                hit = None
                for v in items:
                    if v.get("id") == "openai":
                        hit = v
                        break
                payload = {"base_url": body.get("base_url", ""), "api_key": body.get("api_key", ""),
                           "model": body.get("model", ""), "enabled": True}
                if hit is None:
                    items.append({"id": "openai", "cap": "llm", "label": "OpenAI 兼容",
                                  "probe": "models", **payload})
                else:
                    hit.update(payload)
                json.dump(items, open(PROVIDERS, "w"), ensure_ascii=False, indent=1)
                os.chmod(PROVIDERS, 0o600)
                log("LLM 配置已更新：%s / %s" % (body.get("base_url"), body.get("model")))
                return self._send(200, {"ok": True})
            self._send(404, {"error": "not found"})
        except Exception as e:
            self._send(500, {"error": str(e)})

    def state(self):
        con = db()
        novels = [dict(r) for r in con.execute(
            "SELECT id,name,length(text) AS chars,chapters,split_mode,created FROM novels ORDER BY id DESC")]
        eps = [dict(r) for r in con.execute(
            "SELECT e.id,e.novel_id,e.no,e.title,e.src,e.shots,e.board,e.assets_done,n.name AS novel_name "
            "FROM eps e LEFT JOIN novels n ON n.id=e.novel_id ORDER BY e.novel_id,e.no")]
        assets = [dict(r) for r in con.execute(
            "SELECT id,novel_id,kind,name,look,ref,card,portrait,single,expr,status,locked,locked_at,sex "
            "FROM assets ORDER BY id DESC")]
        jobs = [dict(r) for r in con.execute(
            "SELECT id,kind,ref,lane,status,note,created,updated FROM jobs ORDER BY id DESC LIMIT 30")]
        logs = [dict(r) for r in con.execute("SELECT ts,msg FROM logs ORDER BY id DESC LIMIT 40")]
        shots = [dict(r) for r in con.execute(
            "SELECT id,ep_id,no,dur,speaker,line,prompt,h3,img,vir,status FROM shots ORDER BY ep_id,no")]
        con.close()
        outs = []
        if os.path.isdir(OUTDIR):
            for d in sorted(os.listdir(OUTDIR)):
                epdir = os.path.join(OUTDIR, d)
                if not os.path.isdir(epdir):
                    continue
                for f in sorted(os.listdir(epdir)):
                    if not f.endswith(".mp4"):
                        continue
                    p = os.path.join(epdir, f)
                    merged = not f.startswith("shot")
                    outs.append({"ep": d, "file": f, "path": p,
                                 "mb": round(os.path.getsize(p) / 1e6, 1),
                                 "merged": merged})
        for e in eps:
            rows = [s for s in shots if s["ep_id"] == e["id"]]
            e["shots_n"] = len(rows)
            e["frames"] = sum(1 for s in rows if s["img"])
            e["filmed"] = sum(1 for s in rows if s["vir"])
            if e["shots_n"] and e["filmed"] >= e["shots_n"]:
                e["stage"] = "已成片"
            elif e["shots_n"] and e["frames"] >= e["shots_n"]:
                e["stage"] = "首帧齐"
            elif e["shots_n"]:
                e["stage"] = "分镜完成"
            else:
                e["stage"] = "未分镜"
            e.pop("shots", None)
        per = []
        for n in novels:
            mine = [e for e in eps if e["novel_id"] == n["id"]]
            per.append({"id": n["id"], "name": n["name"], "chapters": int(n.get("chapters") or 0),
                        "mode": n.get("split_mode") or "", "eps": len(mine),
                        "split": sum(1 for e in mine if e["shots_n"]),
                        "frame": sum(1 for e in mine if e["shots_n"] and e["frames"] >= e["shots_n"]),
                        "done": sum(1 for e in mine if e["shots_n"] and e["filmed"] >= e["shots_n"])})
        st = {"novels": len(novels), "chapters": sum(int(n.get("chapters") or 0) for n in novels),
              "eps": len(eps), "eps_split": sum(1 for e in eps if e["shots_n"]),
              "eps_frame": sum(1 for e in eps if e["frames"] and e["frames"] >= e["shots_n"] and e["shots_n"]),
              "eps_done": sum(1 for e in eps if e["filmed"] and e["filmed"] >= e["shots_n"] and e["shots_n"]),
              "shots": len(shots), "shots_frame": sum(1 for s in shots if s["img"]),
              "shots_video": sum(1 for s in shots if s["vir"]),
              "shots_todo": sum(1 for s in shots if not s["img"]),
              "chars": sum(1 for a in assets if a["kind"] == "character"),
              "chars_portrait": sum(1 for a in assets if a["kind"] == "character" and a["portrait"]),
              "chars_locked": sum(1 for a in assets if a["kind"] == "character" and a["locked"]),
              "scenes": sum(1 for a in assets if a["kind"] == "scene"),
              "scenes_img": sum(1 for a in assets if a["kind"] == "scene" and a["single"]),
              "props": sum(1 for a in assets if a["kind"] == "prop"),
              "props_img": sum(1 for a in assets if a["kind"] == "prop" and a["single"]),
              "jobs_running": sum(1 for j in jobs if j["status"] in ("queued", "running")),
              "jobs_error": sum(1 for j in jobs if j["status"] == "error"),
              "per_novel": per,
              "dups": sorted({"%s:%s" % (a["kind"], a["name"]) for a in assets
                              if sum(1 for b in assets if b["kind"] == a["kind"] and b["name"] == a["name"]) > 1})}
        return {"novels": novels, "eps": eps, "assets": assets, "jobs": jobs, "log": logs,
                "shots": shots, "outs": outs, "stats": st,
                "llm": bool(llm_cfg()), "model": (llm_cfg() or {}).get("model", "")}


if __name__ == "__main__":
    init_db()
    log("studio 启动 端口%d" % PORT)
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
