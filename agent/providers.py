# -*- coding: utf-8 -*-
"""尼可短剧一条线 · 能力路由 / 付费 API 配置（127.0.0.1:8092）

规则：
  · 付费能力必须用户自己填「基址 + key」才启用；没填 = 禁用，不报错、不阻塞
  · 未启用的能力自动回落本地免费引擎（千问出图 / H3 出片 / H3 原生音色）
  · key 只落容器本地 providers.json（600），接口只回掩码

能力(capability)：llm 剧本·分镜·打分 | image 定妆/改图 | video 出片 | tts 配音 | vlm 质检
"""
import json, os, stat, sys, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CFG = "/root/nike/providers.json"
FREE = {
    "llm": ("local_none", "无（需自填 key 才启用剧本/分镜自动生成）"),
    "image": ("qwen_image_2.1_local", "本地千问 2.1 turbo int8"),
    "video": ("minimax_h3_ref2va_local", "本地 MiniMax H3 ref2va + Star7"),
    "tts": ("h3_native_voice", "H3 原生出声 + 音色参考（免费）"),
    "vlm": ("local_face_check", "yolov8m 人脸/构图规则校验（免费）"),
}
TPL = [
    dict(id="openai", cap="llm", label="OpenAI 兼容（任何 OpenAI 格式中转都行）",
         base_url="", api_key="", model="", enabled=False, probe="models"),
    dict(id="openrouter", cap="llm", label="OpenRouter（一 key 多模型）",
         base_url="https://openrouter.ai/api/v1", api_key="", model="", enabled=False, probe="models"),
    dict(id="gemini", cap="image", label="Gemini / 大香蕉 Nano Banana（改图强）",
         base_url="https://generativelanguage.googleapis.com/v1beta", api_key="", model="", enabled=False, probe="none"),
    dict(id="comfy_cloud", cap="all", label="Comfy 官方 partner（需 comfy.org API key）",
         base_url="https://api.comfy.org", api_key="", model="", enabled=False, probe="none"),
]


def load():
    if not os.path.exists(CFG):
        save(TPL)
        return json.loads(json.dumps(TPL))
    with open(CFG) as f:
        return json.load(f)


def save(items):
    tmp = CFG + ".tmp"
    with open(tmp, "w") as f:
        json.dump(items, f, ensure_ascii=False, indent=1)
    os.replace(tmp, CFG)
    os.chmod(CFG, stat.S_IRUSR | stat.S_IWUSR)


def mask(k):
    if not k:
        return ""
    return k[:3] + "*" * 6 + k[-4:] if len(k) > 10 else "***"


def public(items):
    out = []
    for it in items:
        d = dict(it)
        d["api_key"] = mask(it.get("api_key", ""))
        d["usable"] = bool(it.get("enabled") and it.get("base_url") and it.get("api_key"))
        out.append(d)
    return out


def route(cap):
    """返回该能力实际使用的引擎：先用已启用的付费，否则本地免费"""
    items = load()
    for it in items:
        if it.get("cap") in (cap, "all") and it.get("enabled") and it.get("base_url") and it.get("api_key"):
            return {"engine": it["id"], "mode": "paid", "base_url": it["base_url"], "model": it.get("model", "")}
    free = FREE.get(cap, ("local_none", "无"))
    return {"engine": free[0], "mode": "free", "desc": free[1]}


def probe(it):
    if it.get("probe") == "none" or not it.get("base_url"):
        return {"ok": False, "msg": "该引擎不支持自动探测，保存后由调用方验证"}
    import requests
    url = it["base_url"].rstrip("/") + "/models"
    try:
        r = requests.get(url, headers={"Authorization": "Bearer " + it["api_key"]}, timeout=20)
        if r.status_code == 200:
            n = len((r.json() or {}).get("data", [])) if isinstance(r.json(), dict) else 0
            return {"ok": True, "msg": "连通 %s，可用模型 %d 个" % (url, n)}
        return {"ok": False, "msg": "HTTP %s: %s" % (r.status_code, r.text[:200])}
    except Exception as e:
        return {"ok": False, "msg": str(e)[:200]}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False, indent=1).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        p = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(p.query)
        if p.path == "/providers":
            return self._send({"items": public(load()),
                               "free": {k: {"engine": v[0], "desc": v[1]} for k, v in FREE.items()}})
        if p.path == "/route":
            return self._send(route(qs.get("cap", ["llm"])[0]))
        self._send({"err": "unknown"}, 404)

    def do_POST(self):
        p = urllib.parse.urlparse(self.path)
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        items = load()
        if p.path == "/set":
            found = False
            for it in items:
                if it["id"] == body["id"]:
                    for k in ("base_url", "api_key", "model", "cap", "label"):
                        if k in body and body[k] != "":
                            it[k] = body[k]
                    if "api_key" in body and body["api_key"] == "":
                        it["api_key"] = ""
                    it["enabled"] = bool(it.get("base_url") and it.get("api_key"))
                    found = True
                    break
            if not found:
                items.append(dict(id=body["id"], cap=body.get("cap", "llm"), label=body.get("label", body["id"]),
                                  base_url=body.get("base_url", ""), api_key=body.get("api_key", ""),
                                  model=body.get("model", ""), enabled=bool(body.get("base_url") and body.get("api_key")),
                                  probe=body.get("probe", "models")))
            save(items)
            return self._send({"ok": True, "items": public(load())})
        if p.path == "/test":
            for it in items:
                if it["id"] == body["id"]:
                    return self._send(probe(it))
            return self._send({"ok": False, "msg": "no such provider"}, 404)
        if p.path == "/off":
            for it in items:
                if it["id"] == body["id"]:
                    it["enabled"] = False
            save(items)
            return self._send({"ok": True})
        self._send({"err": "unknown"}, 404)


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 8092), H).serve_forever()
