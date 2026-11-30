# -*- coding: utf-8 -*-
"""尼可短剧一条线 · 资产库（容器内常驻，127.0.0.1:8091）

分类存放 + 版本化 + 关联，供 S3（人设/资产）写、S4（出片）读。
  kind: character 角色 / scene 场景 / prop 道具 / voice 音色 / style 风格 /
        shot 单镜产物 / export 成片 / ref 参考
  目录: /root/ComfyUI/input/lib/<kind>/<name>_v<ver>.<ext>   （ComfyUI 可直接按相对路径读）
  表:   assets(id,kind,name,path,sha,ver,w,h,dur,provider,model,params,prompt,score,tags,status,derived_from,created,updated)
        links(src,dst,rel)   rel: uses_voice / appears_in / variant_of / derived_from / used_in

用法:
  python lib.py serve
  python lib.py ingest --path /root/ComfyUI/input/nike/suqingyuan.png --kind character --name suqingyuan --tags 苏清鸢,女主
  python lib.py manifest
"""
import hashlib, json, os, re, shutil, sqlite3, sys, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LIB = "/root/ComfyUI/input/lib"
DB = "/root/nike/lib.db"
KINDS = ("character", "scene", "prop", "voice", "style", "shot", "export", "ref")


def db():
    c = sqlite3.connect(DB, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def init():
    os.makedirs(LIB, exist_ok=True)
    with db() as c:
        c.execute("""create table if not exists assets(
            id text primary key, kind text, name text, path text, sha text, ver int,
            w int, h int, dur real, provider text, model text, params text, prompt text,
            score real, tags text, status text, derived_from text, created text, updated text)""")
        c.execute("""create table if not exists links(
            src text, dst text, rel text, created text, primary key(src,dst,rel))""")
        c.execute("create index if not exists ix_kind on assets(kind,name)")
        c.execute("create index if not exists ix_name on assets(name)")


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def sha256(p, n=1 << 20):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while True:
            b = f.read(n)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def meta(path):
    """返回 (w,h,dur)"""
    w = h = 0
    dur = 0.0
    if path.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
        try:
            from PIL import Image
            with Image.open(path) as im:
                w, h = im.size
        except Exception:
            pass
    return w, h, dur


def slug(s):
    s = re.sub(r"[^0-9a-zA-Z_\-\u4e00-\u9fa5]", "_", str(s)).strip("_")
    return s or "item"


def ingest(path, kind, name, tags="", provider="local", model="", params="",
           prompt="", score=0.0, derived_from="", copy_in=True):
    assert kind in KINDS, kind
    if not os.path.abspath(path).startswith(LIB) and not copy_in:
        pass
    sha = sha256(path)
    with db() as c:
        row = c.execute("select * from assets where kind=? and name=? and sha=?",
                        (kind, name, sha)).fetchone()
        if row:
            return dict(row), False
        old = c.execute("select * from assets where kind=? and name=? order by ver desc limit 1",
                        (kind, name)).fetchone()
        ver = (old["ver"] + 1) if old else 1
        ext = os.path.splitext(path)[1].lower() or ".bin"
        dst_rel = "lib/%s/%s_v%d%s" % (kind, slug(name), ver, ext)
        dst = os.path.join("/root/ComfyUI/input", dst_rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.abspath(path) != os.path.abspath(dst):
            shutil.copy2(path, dst)
        w, h, dur = meta(dst)
        aid = "%s:%s:v%d" % (kind, name, ver)
        c.execute("""insert into assets(id,kind,name,path,sha,ver,w,h,dur,provider,model,params,prompt,
                       score,tags,status,derived_from,created,updated)
                     values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (aid, kind, name, dst_rel, sha, ver, w, h, dur, provider, model, params, prompt,
                   float(score), tags, "approved", derived_from, now(), now()))
        if old:
            c.execute("update assets set status='archived',updated=? where id=?", (now(), old["id"]))
            c.execute("insert or ignore into links(src,dst,rel,created) values(?,?,?,?)",
                      (aid, old["id"], "variant_of", now()))
        if derived_from:
            c.execute("insert or ignore into links(src,dst,rel,created) values(?,?,?,?)",
                      (aid, derived_from, "derived_from", now()))
        return dict(c.execute("select * from assets where id=?", (aid,)).fetchone()), True


def link(src, dst, rel):
    with db() as c:
        c.execute("insert or ignore into links(src,dst,rel,created) values(?,?,?,?)",
                  (src, dst, rel, now()))


def manifest():
    out = ["# 尼可短剧资产库", "", "库根: `%s`" % LIB, ""]
    with db() as c:
        for k in KINDS:
            rows = c.execute("select * from assets where kind=? order by name,ver desc", (k,)).fetchall()
            if not rows:
                continue
            out += ["## %s (%d)" % (k, len(rows)), "",
                    "| id | 路径 | 尺寸 | 标签 | 状态 | sha |", "|---|---|---|---|---|---|"]
            for r in rows:
                out.append("| %s | %s | %s | %s | %s | %s |" % (
                    r["id"], r["path"], "%dx%d" % (r["w"], r["h"]), r["tags"], r["status"], r["sha"][:10]))
            out.append("")
        lk = c.execute("select * from links order by rel,src").fetchall()
        if lk:
            out += ["## 关联", ""]
            for r in lk:
                out.append("- `%s` -[%s]-> `%s`" % (r["src"], r["rel"], r["dst"]))
    return "\n".join(out)


def list_assets(kind=None, q=None, status=None):
    sql = "select * from assets where 1=1"
    a = []
    if kind:
        sql += " and kind=?"; a.append(kind)
    if status:
        sql += " and status=?"; a.append(status)
    if q:
        sql += " and (name like ? or tags like ? or prompt like ?)"; a += ["%" + q + "%"] * 3
    with db() as c:
        return [dict(r) for r in c.execute(sql + " order by kind,name,ver desc", a)]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj, code=200):
        if isinstance(obj, str):
            body, ct = obj.encode(), "text/markdown; charset=utf-8"
        else:
            body, ct = json.dumps(obj, ensure_ascii=False, indent=1).encode(), "application/json; charset=utf-8"
        self.send_response(code)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        p = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(p.query)
        if p.path == "/assets":
            return self._send(list_assets(qs.get("kind", [None])[0], qs.get("q", [None])[0],
                                          qs.get("status", [None])[0]))
        if p.path == "/manifest":
            return self._send(manifest())
        if p.path.startswith("/asset/"):
            aid = urllib.parse.unquote(p.path[7:])
            with db() as c:
                r = c.execute("select * from assets where id=?", (aid,)).fetchone()
            return self._send(dict(r) if r else {"err": "not found"}, 200 if r else 404)
        self._send({"err": "unknown"}, 404)

    def do_POST(self):
        p = urllib.parse.urlparse(self.path)
        if p.path == "/upload":
            return self._upload()
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        if p.path == "/ingest":
            a, new = ingest(**body)
            return self._send({"ok": True, "new": new, "asset": a})
        if p.path == "/link":
            link(body["src"], body["dst"], body["rel"])
            return self._send({"ok": True})
        self._send({"err": "unknown"}, 404)

    def _upload(self):
        """multipart/form-data 上传用户参考图（角色原图/表情/道具），直接入库 kind=ref
        field: file（图片）+ 可选 name / kind / tags
        """
        ct = self.headers.get("Content-Type", "")
        if "boundary=" not in ct:
            return self._send({"err": "需要 multipart/form-data"}, 400)
        bnd = ("--" + ct.split("boundary=")[1].strip('"')).encode()
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        fields, blob, fname = {}, None, ""
        for part in raw.split(bnd):
            if b"\r\n\r\n" not in part:
                continue
            head, _, data = part.partition(b"\r\n\r\n")
            h = head.decode("utf8", "ignore")
            if 'filename="' in h:
                fname = h.split('filename="')[1].split('"')[0]
                blob = data.rstrip(b"\r\n")
            elif 'name="' in h:
                k = h.split('name="')[1].split('"')[0]
                fields[k] = data.rstrip(b"\r\n").decode("utf8", "ignore")
        if not blob:
            return self._send({"err": "没有收到文件"}, 400)
        base = os.path.splitext(os.path.basename(fname))[0] or "upload"
        ext = (os.path.splitext(fname)[1] or ".png").lower()
        kind = fields.get("kind", "ref")
        tagdir = os.path.join(LIB, "ref")
        os.makedirs(tagdir, exist_ok=True)
        dst = os.path.join(tagdir, "%s_%d%s" % (base, int(time.time()), ext))
        with open(dst, "wb") as f:
            f.write(blob)
        a, new = ingest(dst, kind, fields.get("name") or base,
                        tags=fields.get("tags", "用户上传"), provider="upload")
        return self._send({"ok": True, "new": new, "asset": a}, 200)


def main():
    init()
    if len(sys.argv) > 1 and sys.argv[1] == "ingest":
        args = {}
        it = iter(sys.argv[2:])
        for k in it:
            if k.startswith("--"):
                args[k[2:]] = next(it)
        a, new = ingest(args["path"], args["kind"], args["name"],
                        tags=args.get("tags", ""), provider=args.get("provider", "local"),
                        model=args.get("model", ""), params=args.get("params", ""),
                        prompt=args.get("prompt", ""), score=float(args.get("score", 0)),
                        derived_from=args.get("derived_from", ""))
        print(("NEW " if new else "EXIST ") + a["id"] + " -> " + a["path"])
        return
    if len(sys.argv) > 1 and sys.argv[1] == "manifest":
        print(manifest())
        return
    ThreadingHTTPServer(("127.0.0.1", 8091), H).serve_forever()


if __name__ == "__main__":
    main()
