import json, urllib.request, time
def post(url, obj):
    r = urllib.request.Request(url, data=json.dumps(obj).encode(), headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=20).read().decode())
for no in (5, 9):
    print(no, post("http://127.0.0.1:8095/api/shot/img", {"ep_id": 9, "no": no}))
