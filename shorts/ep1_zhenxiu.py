# -*- coding: utf-8 -*-
"""第 1 集《退婚？先结一下祖宗欠的债！》—— 一条线版（本机素材 + 音色参考）
提示词与 fxai 版逐字一致，只把素材换成 E:/ddju/修真界团宠 下的本机文件。
"""

ASSETS = r"E:/ddju/修真界团宠/assets"
VOICE = r"E:/ddju/修真界团宠/音色校验"

CH = {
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

STYLE = ("Realistic live-action cinematography, warm gold ballroom light, cool rim light, "
         "shallow depth of field, fine film grain, not animation, not 3D.")
KEEP_P = "fully_preserved - 保留人物身份、发型发色、服装样式与颜色、裤装、鞋履。"
KEEP_S = "fully_preserved - 保留场景的建筑、陈设与物品。"


def mk(dur, chars, ids, scene, scene_cn, summary_en, detail_en, line="", speaker=None, fight=False):
    """chars/ids: 人物 key 与身份词；speaker: 说话人 key（提供音色参考）。"""
    n = len(chars)
    subj = "\n".join("<Subject %d> 是 <Picture %d> 中的%s。" % (i + 1, i + 1, d)
                     for i, d in enumerate(ids))
    subj += "\n<Subject %d> 是 <Picture %d> 中的%s。" % (n + 1, n + 1, scene_cn)
    if speaker:
        idx = chars.index(speaker) + 1
        subj += "\n<Audio 1> 是该人物在 <Picture %d> 中对应的参考音色。" % idx
    keep = "\n".join("<Subject %d> (appears in [Shot 1]): %s" % (i + 1, KEEP_P) for i in range(n))
    keep += "\n<Subject %d> (appears in [Shot 1]): %s" % (n + 1, KEEP_S)
    trig = "camera motion" + (", prfight1" if fight else "")
    sound = ("Ballroom murmur, glassware clinking, dialogue in sync."
             if line else "Ballroom murmur, glassware clinking, footsteps.")
    prompt = ("主体定义\n%s\n\n"
              "摘要\n[reference generation] %s\n\n"
              "延续分析\n%s\n\n"
              "详细描述\n%s\n%s %s\n\n"
              "整体音效\n%s\n\n"
              "非叙事音乐\nNone." % (subj, summary_en, keep, trig, STYLE, detail_en, sound))
    imgs = [CH[c] for c in chars] + [SC[scene]]
    return {"duration": dur, "prompt": prompt, "images": imgs, "line": line,
            "speaker": speaker}


S1 = "<Subject 1> (S1)"
S2 = "<Subject 2> (S2)"

shots = [
    # 2 周子轩林婉儿亲密 5s
    mk(5, ["zz", "lw"], ["男子", "女子"], "halls", "宴会大厅",
       "<Subject 1> stands at frame left facing <Subject 2> at frame right, half a step apart.",
       "[Shot 1] Medium close two-shot, camera at chest height, very slow push-in. "
       "<Subject 1> (S1) tucks a loose strand of hair behind <Subject 2>'s ear, eyes on her face. "
       "<Subject 2> (S2) tilts her head up, smiles at <Subject 1>'s face, then lowers her head and "
       "takes a small sip from the glass in her right hand."),
    # 4 这哪位 5s
    mk(5, ["zz", "lw", "su"], ["男子", "女子", "女子"], "halls", "宴会大厅",
       "<Subject 1> and <Subject 2> stand one step apart at frame left facing <Subject 3> at frame "
       "right, one arm length away.",
       "[Shot 1] Medium shot, camera low looking up, slow lateral move to the right. "
       + S1 + " turns his head toward " + S2 + " and asks " + S2 + ": "
       "<d>[Chinese]这哪位？</d>",
       "这哪位？", speaker="zz"),
    # 5 本家叔叔耳语 8s
    mk(8, ["zz", "lw", "su"], ["男子", "女子", "女子"], "halls", "宴会大厅",
       "<Subject 1> stands at frame left; <Subject 3> stands at frame right, three steps away.",
       "[Shot 1] Close-up on <Subject 1>, camera slightly low, static. "
       + S1 + " leans toward a man just off the frame edge, lowers his voice and says into that "
       "man's ear: <d>[Chinese]老太爷昏迷前念叨过的那门亲，好像就是青云观。</d>",
       "老太爷昏迷前念叨过的那门亲，好像就是青云观。", speaker="zz"),
    # 8 支票拍胸 7s
    mk(7, ["zz", "su"], ["男子", "女子"], "halls", "宴会大厅",
       "<Subject 1> stands at frame left; <Subject 2> stands at frame right, one step apart.",
       "[Shot 1] Medium shot, camera at chest height, static. "
       + S1 + " pulls a cheque from his inner pocket, slaps it against " + S2 + "'s chest, head "
       "turned a little to frame left, and says to " + S2 + ": "
       "<d>[Chinese]五百万，拿了走人。别让镜头拍着，晦气。</d>",
       "五百万，拿了走人。别让镜头拍着，晦气。", speaker="zz"),
    # 10 夹住支票 3s
    mk(3, ["su"], ["女子"], "halls", "宴会大厅",
       "<Subject 1> stands at frame center of <Subject 2>, chest height in frame.",
       "[Shot 1] Close-up on the cheque sliding down her jacket, camera at chest height, static. "
       + S1 + " catches the cheque between two fingers, lifts her eyes."),
    # 12 一、二、三…六个零 7s
    mk(7, ["su", "zz"], ["女子", "男子"], "halls", "宴会大厅",
       "<Subject 1> stands at frame left; <Subject 2> stands at frame right, one arm length apart.",
       "[Shot 1] Medium shot, camera at eye level, static. "
       + S1 + " claps her palms twice, straightens her back, lifts the cheque above her head toward "
       + S2 + ", and says to " + S2 + ": <d>[Chinese]一、二、三……六个零。</d>",
       "一、二、三……六个零。", speaker="su"),
    # 13 五百万买断赊账 7s
    mk(7, ["su", "zz"], ["女子", "男子"], "halls", "宴会大厅",
       "<Subject 1> stands at frame left facing <Subject 2> at frame right, one arm length apart.",
       "[Shot 1] Medium close shot, camera at eye level, slow push-in. "
       + S1 + " looks straight at " + S2 + "'s face, tilts her head a little, and says to " + S2 + ": "
       "<d>[Chinese]五百万，买断三十年前那笔赊账？</d>",
       "五百万，买断三十年前那笔赊账？", speaker="su"),
    # 14 周子轩愣住 5s
    mk(5, ["zz", "su"], ["男子", "女子"], "halls", "宴会大厅",
       "<Subject 1> stands at frame right; <Subject 2> stands at frame left, one arm length apart.",
       "[Shot 1] Close-up on <Subject 1>, camera at eye level, static. "
       + S1 + " stares at " + S2 + "'s face, his smile freezing, and says to " + S2 + ": "
       "<d>[Chinese]什么赊账？</d>",
       "什么赊账？", speaker="zz"),
    # 15 回去问你爷爷 9s
    mk(9, ["su", "zz"], ["女子", "男子"], "halls", "宴会大厅",
       "<Subject 1> stands at frame left; <Subject 2> stands at frame right, one step apart.",
       "[Shot 1] Close-up, camera slightly low, static. "
       + S1 + " lowers her eyes toward the cheque in her hand, her voice quiet, then lifts her eyes "
       "to " + S2 + "'s face and says to " + S2 + ": "
       "<d>[Chinese]回去问你爷爷。他多活的这三十年，是跟谁借的。</d>",
       "回去问你爷爷。他多活的这三十年，是跟谁借的。", speaker="su"),
    # 16 老管家手抖 7s
    mk(7, ["lg"], ["老人"], "side", "宴会厅侧廊",
       "<Subject 1> stands at frame center of <Subject 2>, holding a tray at waist height.",
       "[Shot 1] Medium close shot, camera at chest height, static. "
       + S1 + " holds the tray with both hands, the tray tips, a porcelain spoon clinks against the "
       "rim of a cup, his face goes pale, and he says toward the off-screen hall: "
       "<d>[Chinese]老太爷交代过，这门亲事不能退啊。</d>",
       "老太爷交代过，这门亲事不能退啊。", speaker="lg"),
    # 11 一手交钱一手断因果 12s
    mk(12, ["su", "zz"], ["女子", "男子"], "halls", "宴会大厅",
       "<Subject 1> stands at frame left; <Subject 2> stands at frame right, two steps apart.",
       "[Shot 1] Medium shot, camera at eye level, very slow push-in. "
       + S1 + " hitches the burlap sack higher on her shoulder, lifts her eyes to " + S2 + "'s face "
       "and says to " + S2 + ": "
       "<d>[Chinese]急什么。一手交钱，一手断因果。从此你周家富贵生死，与我青云观再无干系——"
       "天地为证，因果两清。</d>",
       "急什么。一手交钱，一手断因果。从此你周家富贵生死，与我青云观再无干系——天地为证，因果两清。",
       speaker="su"),
    # 19 金色气劲 5s 打斗
    mk(5, ["su", "zz"], ["女子", "男子"], "halls", "宴会大厅",
       "<Subject 1> stands at frame left; <Subject 2> stands at frame right, two steps apart.",
       "[Shot 1] Medium shot, camera at chest height, fast handheld shake. "
       + S1 + " flicks her fingers toward " + S2 + "; a burst of golden force crosses the frame and "
       "hits " + S2 + "'s chest; he spins twice and flies backward into the champagne tower, glass "
       "collapsing around him.", fight=True),
    # 21 股价跌停 6s
    mk(6, ["zz", "lw"], ["男子", "女子"], "halls", "宴会大厅",
       "<Subject 1> lies at frame center bottom; <Subject 2> stands at frame right, two steps away.",
       "[Shot 1] Medium shot, camera at chest height, quick handheld pan. Phone screens light up all "
       "around the hall; " + S1 + " shoves his phone toward the others and shouts at " + S2 + ": "
       "<d>[Chinese]卧槽！周氏股价直线跳水，封死跌停板了！</d>",
       "卧槽！周氏股价直线跳水，封死跌停板了！", speaker="zz"),
    # 22 耳边低语 9s
    mk(9, ["su", "zz"], ["女子", "男子"], "halls", "宴会大厅",
       "<Subject 1> bends down at frame left over <Subject 2>, who lies at frame center bottom, "
       "half a head apart.",
       "[Shot 1] Close-up, camera low, static. "
       + S1 + " bows over " + S2 + "'s face, her lips near his ear, and says to " + S2 + ": "
       "<d>[Chinese]你周家这三十年，是借的。今日我还肯收五百万，是看在你爷爷面上。</d>",
       "你周家这三十年，是借的。今日我还肯收五百万，是看在你爷爷面上。", speaker="su"),
    # 25 拐进侧廊 6s
    mk(6, ["su"], ["女子"], "side", "宴会厅侧廊",
       "<Subject 1> walks away from camera at frame center of <Subject 2>, twenty steps ahead.",
       "[Shot 1] Handheld follow shot from behind, camera at shoulder height, steady forward "
       "tracking. " + S1 + " presses one hand against the cheque inside her jacket, turns the corner "
       "into the side corridor, the corner of her mouth lifting."),
]

SHOTS = []
for _s in shots:
    _d = dict(_s)
    _d["images"] = list(_s["images"])
    SHOTS.append(_d)
EPISODE = 1
