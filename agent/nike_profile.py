"""项目档案层：换剧只改 project_profile.json，通用代码一律不碰。
文件缺省时用这里的通用兜底（不含任何具体剧的名词）。"""
import json, os

ROOT = os.path.dirname(os.path.abspath(__file__))

DEF = {
    "title": "",
    "style_prompt": "",                 # 空 = 用 prompts.STYLE 通用风格
    "cast_max": 3,                      # 单镜最多入画人数
    "ep_sec": [60, 90],                 # 每集时长预算，镜数由分镜按内容密度自己定
    "stages": ["钩子", "建立", "激化", "反转", "卡点"],
    "shot_sec": [3.0, 5.0],             # 单镜时长区间（秒）
    "props": ["信", "剑", "茶盏", "药", "伞", "钥匙", "铜镜", "令牌", "银两", "印", "灯"],
    "roles": [],                        # 角色称谓词（管家/账房/师父…），用于性别与外形推断
    "set_dressing": ["匾额", "立轴", "字画", "对联", "题字", "书法", "挂轴"],   # 出图要抹掉的陈设字
    "scene_prefix": [],                 # 场景名要去掉的家门前缀（周家/苏家…）
    "scene_rules": [["廊|门|檐|门外|廊下", "廊|檐"], ["堂|桌|椅|案|厅", "堂|厅"], ["院|箱|墙", "院"]],
}


def load():
    cfg = dict(DEF)
    p = os.environ.get("NDS_PROFILE") or os.path.join(ROOT, "project_profile.json")
    if os.path.exists(p):
        try:
            cfg.update(json.load(open(p, encoding="utf-8")))
        except Exception as ex:
            print("project_profile 读失败：%s" % ex)
    return cfg


P = load()
