# -*- coding: utf-8 -*-
"""本地填付费 API（转发到容器 8092）

用法：
  python provider_set.py list
  python provider_set.py set openai --base https://api.xxx.com/v1 --key sk-xxx --model gpt-4o-mini
  python provider_set.py test openai
  python provider_set.py off openai
"""
import base64, json, os, sys, paramiko

CFG = {}
_cfg_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
if os.path.exists(_cfg_path):
    CFG = json.load(open(_cfg_path, encoding="utf-8"))
HOST = CFG.get("host") or os.environ.get("NDS_HOST", "")
PORT = int(CFG.get("port") or os.environ.get("NDS_PORT", 22))
USER = CFG.get("user") or os.environ.get("NDS_USER", "root")
PASS = CFG.get("password") or os.environ.get("NDS_PASS", "")


def run(cmd):
    c = paramiko.SSHClient(); c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, port=PORT, username=USER, password=PASS, timeout=25,
              look_for_keys=False, allow_agent=False)
    _, out, err = c.exec_command(cmd, timeout=120)
    s = out.read().decode() + err.read().decode()
    c.close()
    return s


def call(path, payload=None):
    if payload is None:
        return run("curl -s 127.0.0.1:8092" + path)
    b = base64.b64encode(json.dumps(payload, ensure_ascii=False).encode()).decode()
    cmd = ("echo %s | base64 -d | curl -s -X POST 127.0.0.1:8092%s "
           "-H 'Content-Type: application/json' -d @-" % (b, path))
    return run(cmd)


def main():
    a = sys.argv[1:]
    if not a or a[0] == "list":
        print(call("/providers")); return
    cmd = a[0]
    if cmd in ("set", "test", "off"):
        pid = a[1]
        kv = {}
        it = iter(a[2:])
        for k in it:
            if k.startswith("--"):
                kv[k[2:]] = next(it)
        if cmd == "set":
            body = {"id": pid}
            for src, dst in (("base", "base_url"), ("key", "api_key"),
                             ("model", "model"), ("cap", "cap"), ("label", "label")):
                if src in kv:
                    body[dst] = kv[src]
            print(call("/set", body)); print(call("/test", {"id": pid}))
        elif cmd == "test":
            print(call("/test", {"id": pid}))
        else:
            print(call("/off", {"id": pid}))
    elif cmd == "route":
        print(call("/route?cap=" + a[1]))
    else:
        print("unknown", cmd)


if __name__ == "__main__":
    main()
