import sqlite3, json
con = sqlite3.connect("/root/nike/studio.db")
con.row_factory = sqlite3.Row
for r in con.execute("select id,kind,name,look,single,locked from assets where kind='scene'"):
    print(r["id"], r["name"], "|", (r["look"] or "")[:120], "|", r["single"], "| locked", r["locked"])
