"""项目结构由 LLM 从小说文本推出：画风、镜数、段位、道具词、禁字陈设词、场景前缀。
代码不留任何具体剧目的名词。"""
import json, os


def _studio():
    import studio
    return studio


def llm_profile(text):
    S = _studio()
    sysmsg = ("你是短剧改编总编。只输出 JSON。所有字段都要从下面这部小说的文本里推出来，"
              "不许套用任何既有剧目的设定；推不出来就留空。")
    usr = (
        "读这部小说，先判断体裁与画风，再定这套戏的生产参数。输出 JSON，字段：\n"
        "title（书名）、era（时代与画风一句话）、"
        "style_prompt（给文生图的统一风格串，30-80字，含镜头与光）、"
        "shot_sec（[单镜最短,最长] 秒，按对白密度定）、"
        "shots_per_ep（一集几镜，8-16 的整数）、"
        "stages（一集的情绪段位名数组，3-6 个，按文本节奏起名）、"
        "props（推动剧情的重复道具名词数组，只取文本真出现的）、"
        "roles（身份称谓词数组：管家/总裁/师父/班主任…）、"
        "set_dressing（出图要抹掉的带字陈设词数组：牌匾/横幅/海报/门牌/挂轴）、"
        "scene_prefix（场景名要去掉的家门或公司前缀数组）。\n"
        "硬规则：全部从文本推出；文本里没有的不要编；现代戏不要写古装词。\n\n小说（开头与代表段落）：\n"
        + text[:6000]
    )
    d = S.llm_json(sysmsg, usr)
    keep = {}
    for k in ("title", "era", "style_prompt", "shot_sec", "shots_per_ep", "stages",
              "props", "roles", "set_dressing", "scene_prefix"):
        if k in d and d[k]:
            keep[k] = d[k]
    return keep


def do_bootstrap(jid, nid):
    S = _studio()
    con = S.db()
    nv = con.execute("SELECT * FROM novels WHERE id=?", (nid,)).fetchone()
    con.close()
    prof = llm_profile((nv["text"] or ""))
    prof.setdefault("title", nv["name"] or "")
    fp = os.path.join(S.ROOT, "project_profile.json")
    cur = {}
    if os.path.exists(fp):
        try:
            cur = json.load(open(fp, encoding="utf-8"))
        except Exception:
            cur = {}
    cur.update(prof)
    open(fp, "w", encoding="utf-8").write(json.dumps(cur, ensure_ascii=False, indent=2))
    S.log("项目档案由 LLM 重写：%s｜%s 镜/集｜单镜 %s 秒｜道具 %d｜抹字 %d" % (
        cur.get("title"), cur.get("shots_per_ep"), cur.get("shot_sec"),
        len(cur.get("props") or []), len(cur.get("set_dressing") or [])))
    return {"profile": cur}
