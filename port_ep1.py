# -*- coding: utf-8 -*-
"""把 fxai 版 run_zhenxiu_ep1.py 的分镜数据原样搬到本机素材，生成一条线可跑的 shots 模块。
只替换素材路径，不改任何提示词文本。
"""
import io, os, re

SRC = r"E:\ddju\修真界团宠\1、退婚先结祖宗欠的债\run_zhenxiu_ep1.py"
DST = r"E:\ddju\短剧一条线\shorts\ep1_zhenxiu.py"
os.makedirs(os.path.dirname(DST), exist_ok=True)

src = io.open(SRC, encoding="utf-8").read()

head_old = src[:src.index("CH = {")]
head_new = '''# -*- coding: utf-8 -*-
"""第 1 集《退婚？先结一下祖宗欠的债！》—— 一条线版（本机素材 + 音色参考）
提示词与 fxai 版逐字一致，只把素材换成 E:/ddju/修真界团宠 下的本机文件。
"""

ASSETS = r"E:/ddju/修真界团宠/assets"
VOICE = r"E:/ddju/修真界团宠/音色校验"

'''
src = head_new + src[src.index("CH = {"):]

# 角色图 / 场景图 / 音色参考
new_maps = '''CH = {
    "su": ASSETS + "/参考图_净/suqingyuan.png",
    "gu": ASSETS + "/参考图_净/guhuaian.png",
    "zz": ASSETS + "/参考图_净/zhouzixuan.png",
    "lw": ASSETS + "/参考图_净/linwaner.png",
    "lg": ASSETS + "/角色四视图/laoguanjia.png",
}
AU = {
    "su": VOICE + "/zx_suqingyuan.wav",
    "gu": VOICE + "/zx_guhuaian.wav",
    "zz": VOICE + "/zx_zhouzixuan.wav",
    "lw": VOICE + "/zx_linwaner.wav",
    "lg": VOICE + "/zx_laoguanjia.wav",
}
SC = {"halls": ASSETS + "/场景图/halls.png",
      "side": ASSETS + "/场景图/sidelang.png",
      "kitchen": ASSETS + "/场景图/kitchen.png"}
'''
src = re.sub(r"CH = \{.*?SC = \{.*?\}\n", new_maps, src, count=1, flags=re.S)

# 去掉 mk() 里对 speaker 的音色注释依赖（保留原逻辑），末尾导出 SHOTS
src = src.replace(
    'return {"duration": dur, "prompt": prompt, "images": imgs, "line": line}',
    'return {"duration": dur, "prompt": prompt, "images": imgs, "line": line,\n'
    '            "speaker": speaker}')
src = src[:src.index("if __name__")] + '''SHOTS = []
for _s in shots:
    _d = dict(_s)
    _d["images"] = list(_s["images"])
    SHOTS.append(_d)
EPISODE = 1
'''

io.open(DST, "w", encoding="utf-8").write(src)
print("WROTE", DST, len(src), "chars")
