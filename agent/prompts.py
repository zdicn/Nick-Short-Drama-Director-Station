# -*- coding: utf-8 -*-
"""提示词文案层：所有中文/英文的长句都在这里，逻辑在 studio.py。

改一句话只动这个文件，不用翻 90KB 的主程序。每段都是实测过的口径，改动前先看
skills/nike-short-drama/references/10-出视频规则.md 里的翻车表。
"""

# 出图统一风格尾巴（不含任何"纸张卷轴有字"的全局句——那句会在墙上凭空挂一张带字画）
STYLE = ("写实电影摄影风格，35mm 镜头，浅景深，暖调实景光，胶片颗粒，"
         "人物面部清晰不变形，画面干净，无字幕，画面内不出现任何题字、匾额文字、墙面书法挂轴；"
         "单幅完整画面，不要分屏、不要双联画、不要并排多格、不要画中画")

# 首帧：动作起手、不站桩、画面边缘不留旁人肢体
GUARD_POSE = ("；这一帧是动作刚要起来的瞬间，不是动作做完之后的摆拍"
              "；人物不要立正站桩，肩线与身体有朝向，重心偏向动作方向，手上有事可做（握、按、推、扶）"
              "；画面边缘不出现剧本之外的第三个人，不出现旁人的腿、衣袖或影子")

GUARD_POSE_START = "；这一帧停在动作刚开始、尚未完成的一瞬，人物此刻：%s"
GUARD_POSE_PLAIN = "；这一帧是动作刚要起来的瞬间，不是动作做完之后的摆拍"
GUARD_STANCE = ("；人物不要立正站桩，肩线与身体有朝向，重心偏向动作方向，手上有事可做（握、按、推、扶）"
                "；画面边缘不出现剧本之外的第三个人，不出现旁人的腿、衣袖或影子")

# 首帧外壳：结构化字段拼成一句剧照描述（"分镜"二字会诱导多格漫画，统一用"剧照"）
FRAME_EMPTY = ("电影剧照，单幅完整画面，一张照片；空镜，画面里没有任何人物、没有人脸、没有手、没有身体；"
               "场景：%s；%s，%s，%s镜头；%s")
FRAME_SHOT = "电影剧照，单幅完整画面，一张照片；场景：%s；%s，%s，%s镜头；%s"

# 纸面：满篇同字号小楷、虚焦；禁止标题字/放大单字（否则会被 i2v 当字幕烧上去）
GUARD_PAPER_SMALL = ("；纸面为满篇竖排小楷、通篇字号一致且虚焦不可辨，"
                     "纸面不得出现任何居中标题、竖排大字、落款大字或单独放大的一个字")

# 纸品只有一张，不是书册/折页/卷轴（否则出"双手各持一页"）
GUARD_PAPER_SINGLE = ("；这件纸品只有单独一张摊开的旧纸，不是书册、不是折页、不是卷轴、"
                      "不是立在架上的纸卷，画面里只有这一张纸，不得出现第二张纸或第二页")

GUARD_LANTERN = "；灯笼纸壁素净，无字迹、无题字、无纹样文字"

GUARD_NO_EXTRA_PAPER = "；除上述道具外，桌面与背景不摆放任何额外的纸卷、书册、立轴、海报式纸页"

GUARD_BG_PLAIN = "；背景是素净的木构、窗棂与灰墙，墙面上不挂书法字画、不出现带字挂轴或匾额"

GUARD_DOOR_BG = ("；人物身后只有门板、门框与廊柱，背景为纵深虚化，不出现字画、条案、书架、屏风"
                 "；背景里没有任何成篇的文字，书法挂轴、对联、匾额一律不出现在画面中")

# 近景：只到腰以上，画面里只有一张脸；背景完全失焦（字迹不可辨 → i2v 无从放大）
GUARD_CLOSEUP = ("；这是人物近景：机位贴近，画面只到头顶至腰部，不出现脚、鞋与地面，不画全身站姿"
                 "；画面上只有这一张脸，门框、窗棂与柱后不得再出现第二张脸或另一个人"
                 "；浅景深：人物面部最清晰，背景完全失焦只剩光斑与结构轮廓，背景里任何笔画都不可辨认")

# 空镜：只画现象，不写人、不写因果
GUARD_EMPTY = "；画面里绝不出现人物、人脸、手、衣袖，只有场景与陈设"

GUARD_TAKE = "；本镜按上述景别与机位重新取景，人体比例正常，手脚完整不外翻，不要复刻参考图的全身正面构图，不要拼贴、不要多格"

# ---------- 出片（H3 六段式） ----------

VIDEO_HEADER = ("Photorealistic live-action Chinese period drama, shot on a cinema camera; real actors, "
                "natural skin texture with pores, real fabric weave, soft directional daylight, shallow depth of field, "
                "subtle film grain. Not CG, not 3D render, not illustration, not anime. No subtitles, no on-screen text.")

# 功能句一律英文：中文里的"不切镜""不加字"会被模型当字幕画上去
VIDEO_RULES = ("One continuous take, no cuts, no on-screen text, no subtitles. "
               "Text on paper, scrolls and plaques stays fine small script, never enlarged into title lettering. "
               "Background hanging scrolls, plaques and lanterns stay plain and unreadable; "
               "no calligraphy grows into readable lettering. "
               "Only the person or persons already in the first frame appear; "
               "no extra character enters, no foreground shoulder, arm or sleeve of a third person.")

VIDEO_NEG = ("Negative: no on-screen text, no subtitles, no watermark, no large lettering, no title text, "
             "no readable calligraphy, no dissolve transitions, no camera shake, no cuts")

SOUNDSCAPE = "overall_soundscape: 室内环境音，衣料摩擦与轻呼吸，无旁人说话。"
MUSIC = "non_diegetic_music: 无"   # BGM 后期配，生成阶段一律不要音乐

# 过肩 → 侧后方：模型会在前景凭空补一个人的肩背，且衣色随机
ANGLE_REWRITE = {"过肩": "侧后方视角，越过主体肩线"}

# 出图底模的固定棚拍背景（定妆/四视图用）
BG_SHEET = "浅暖灰无缝棚背景，均匀平光，无投影，无文字无标签，全身高清写实摄影，"


# 构图段一律英文：中文景别/角度在这条路径上压不住模型，实测特写会被拉成全景
SHOT_EN = {"大特写": "extreme close-up", "特写": "close-up", "近景": "medium close-up",
           "中近景": "medium close-up", "中景": "medium shot", "全景": "wide shot",
           "远景": "long shot", "空镜": "empty establishing shot"}
ANGLE_EN = {"平视": "eye-level", "略仰": "slightly low angle", "略俯": "slightly high angle",
            "正打": "frontal angle", "反打": "reverse angle", "侧后方": "from behind, past the shoulder"}
MOVE_EN = {"固定": "static camera", "推": "slow push-in", "拉": "slow pull-out",
           "摇": "slow pan following the action", "跟": "camera follows the subject"}
FRAME_LOCK = ("Keep this framing for the entire take: never widen to a full-body shot, "
              "never reframe, one continuous take.")
