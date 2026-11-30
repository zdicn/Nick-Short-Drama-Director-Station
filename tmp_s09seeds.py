import json, os, shutil, sqlite3, time, urllib.request

def post(url, obj):
    r = urllib.request.Request(url, data=json.dumps(obj).encode(), headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=20).read().decode())

def job_done(jid):
    con = sqlite3.connect("/root/nike/studio.db")
    con.row_factory = sqlite3.Row
    st = con.execute("select status from jobs where id=?", (jid,)).fetchone()
    con.close()
    return st and (st["status"] or "") in ("done", "ok", "failed", "err")

for i, off in enumerate((7, 13, 21), 1):
    open("/root/nike/tmp/seedoff.txt", "w").write(str(off))
    j = post("http://127.0.0.1:8095/api/shot/img", {"ep_id": 9, "no": 9})["job"]
    t0 = time.time()
    while time.time() - t0 < 600:
        if job_done(j):
            break
        time.sleep(5)
    dst = "/root/nike/tmp/s09_v%d.png" % i
    shutil.copy("/root/nike/studio/img/ep01_s09.png", dst)
    print("off", off, "job", j, "->", dst, os.path.getsize(dst))
open("/root/nike/tmp/seedoff.txt", "w").write("0")
