# 尼可短剧导演台 · Nick Short Drama Director Station

一台单卡 4090D 上跑通的**竖屏短剧全自动产线**：拆书 → 12 镜分镜 → 定妆/场景资产 → 首帧 → MiniMax H3 出带音轨成片，全程有网页工作台可看、可改、可逐镜返修。

不是概念稿。仓库里的代码在 2026-11-30 实测出过整集：**12 镜 / 57.04s / 1369 帧 / h264+aac / 无烧字幕**，整集耗时约 24 分钟。

![工作台 · 章节管理](docs/screenshots/01-chapters.png)

## 它解决的是什么问题

AI 短剧最贵的不是出片，是**一致性**：同一集里女主换脸、换衣、环境漂移、人物站桩、中文提示词被烧成字幕。这个仓库把踩出来的规则直接写进了代码，不再是"提示词玄学"：

| 问题 | 处理方式（已实测） |
|---|---|
| 人物换脸/换衣 | 定妆图 = 唯一基准，身份段逐字复用；人物锁定后不再重出 |
| 环境漂移 | 主链路改成 **首帧 → i2v**，每镜首帧锁死环境/机位/构图/服装 |
| 人物站桩 | 首帧只画"动作起手那一瞬"，并把分镜【起始状态】当作姿态约束 |
| 中文被烧成字幕 | 提示词里的功能句全改英文，正文不许出现中文人名（换"她/他"） |
| 纸面大字变字幕 | 纸面规定为满篇竖排小楷、通篇同字号虚焦，禁止标题字/放大单字 |
| 空镜被补手补人 | 挂人只认分镜【入画】字段，写"空镜，无人"就一张人像都不挂 |
| 同一个人出现两次 | 单人镜头里把画面内容中其他角色名替换成"对方" |
| 场景全画进同一个院子 | 场景底图按本镜文字挑（廊 / 堂 / 院关键词 + 场景名匹配） |

完整的实验记录（哪些写法翻车、为什么翻车、对照表）在 [`skills/nike-short-drama/references/10-出视频规则.md`](skills/nike-short-drama/references/10-出视频规则.md) 与 [`11-官方工作流笔记.md`](skills/nike-short-drama/references/11-官方工作流笔记.md)。

## 产线四步

```
拆书（按章/集/剧情，不按字数）
   └─ 分镜：固定字段【镜号｜段位｜时长｜景别｜运镜｜角度｜起始状态｜画面内容｜入画｜动作节拍｜台词｜道具｜结束锁定｜转场】
        └─ 资产：人物定妆 + 四视图 + 表情表（4 槽：平静/微笑/担心/坚定）、场景单人图
             └─ 首帧：每镜一张，决定这一镜的上限
                  └─ i2v 逐镜 5s（124 帧）→ ffmpeg 拼集 → 母带
```

关键取舍：**r2v（参考图生视频）只做兜底**。它锁不住环境，单镜实测会自己把走廊换成厅内屏风；官方 `MiniMaxH3AddGuide` 多帧锚定也上不了产线（相邻镜会被插值成一镜，跨锚点烧重影）。首帧 i2v 是唯一环境、服装、构图全锁死的路线。

## 用到的模型与参数

| 用途 | 模型 |
|---|---|
| 出图（定妆/首帧/场景） | Qwen-Image 2.1 turbo int8（`UNETLoader` + `TextEncodeQwenImage21`） |
| 出片 i2v | `minimax_h3_fl2va_pruned_int8_convrot` |
| 出片 r2v（兜底） | `minimax_h3_ref2va_pruned_int8_convrot` |
| 文本编码 | `qwen3vl_32b_minimax_h3_nvfp4_awq`（`CLIPLoader type=minimax`） |
| VAE | `minimax_h3_video_vae_fp16` / `minimax_h3_audio_vae_fp32` |

固定规格：480×832 竖屏、124 帧 = 5s@24fps、res_multistep / simple / cfg 1.0、shift_video 12 / shift_audio 3、`clear_vram_between_segments=true`。

实测：单段 5s 约 1:45–2:10，整集 12 段约 24 分钟，显存峰值约 22 GB。时长上限 15s，帧数必须落 `17k+5` 网格。

## 工作台

`agent/studio.py`（单文件后端，标准库 + paramiko，无框架）+ `agent/studio.html`（单文件前端）。SQLite 存 `novels / eps / assets / shots / jobs / logs`，HTML 每次请求现读，改样式不用重启。

![分镜审查](docs/screenshots/02-board.png)

- 章节卡网格：缩略图取该集首个已出片镜首帧，状态徽章、区间勾选、批量出片/批量首帧/批量生成分镜
- 分镜审查：每镜一卡，可改提示词、单镜出首帧 / 出视频 / 看片
- 设定圣经：人物卡（定妆 / 四视图 / 4 张表情）、锁定、重名提示
- 侧栏算力：`/api/sys` 实时读 `nvidia-smi` 显存与磁盘
- 四步 stepper：剧本与分镜 → 定妆 → 首帧 → 出片，带完成度计数

![设定圣经](docs/screenshots/03-cast.png)

主要接口：

```
POST /api/ep/video   {ep_id, nos?, mode:"i2v|r2v", fmt:"h3", expr:0|1}
POST /api/ep/inframe 补【入画】   POST /api/shot/img {ep_id,no}
POST /api/shot/save  改单镜提示词  POST /api/gen {asset_id,mode:portrait|card|single|expr}
GET  /api/state /api/sys /api/shots?ep_id= /api/check?ep_id=
```

## 快速开始

1. 准备一台能跑 ComfyUI 的 4090D 机器（24G 起步，48G 更稳），装好 MiniMax H3 官方节点与上表四个模型。
2. 仓库侧装依赖：`pip install paramiko requests`。
3. 复制 `config.example.json` 为 `config.json`，填容器 SSH 与 8188/8095 地址（**这个文件不会进仓库**）。
4. 把 `agent/studio.py`、`agent/studio.html` 放到容器 `/root/nike/`，然后：

```bash
cd /root/nike
screen -S studio -d -m bash -lc "conda activate comfyui && python studio.py > studio.log 2>&1"
```

5. 打开 `https://<容器ID>-8095.container.x-gpu.com`：先建书 → 拆集 → 出分镜 → 资产定妆并锁定 → 逐镜出首帧 → 批量出片。

> 重启工作台会杀掉正在跑的出片作业（作业跑在进程内线程池里）。出片中途别重启。

## 目录

```
短剧一条线/
├─ agent/
│  ├─ studio.py        工作台后端：拆书/分镜/资产/首帧/出片/队列/日志（单文件）
│  ├─ studio.html      工作台前端（单文件，深色玻璃 UI）
│  ├─ providers.py     付费能力路由（LLM/画图/配音，未配 key 自动回落本地）
│  ├─ pipeline.py      早期流水线入口
│  └─ agent.py         分镜/资产 agent
├─ skills/nike-short-drama/   产线口径手册（SKILL.md + references/01–11）
├─ graphs.py           早期图构建器（Star7 版，已被 studio 内的 H3 导演台取代）
├─ nikepipe.py         驱动 CLI：info / asset / shot / ep（断点续跑、单镜返修）
├─ shorts/             每集分镜数据
└─ out/                产物（已 gitignore）
```

## 已知边界

- 一集成片目前只有画面 + H3 原生音轨，**没有字幕、BGM、片头片尾**；母带包装未做。
- 分镜文本仍会混入上一镜的动作残句，属于分镜生成质量问题，需要在 S1 侧继续收。
- 表情表偶尔会跑成全身，需要在出图提示词里继续压"禁止全身、脚不入镜"。
- 工作台没有真正的后台队列和"本章完暂停"，批量出片是前端循环 POST。
- 付费能力（更强 LLM / 配音 / 对口型）默认关闭，配了 key 才启用。

## Roadmap

1. 包装层：字幕（按台词打轴）+ BGM + 片头片尾 + 母带规格，落 `pack_ep`。
2. 分镜质量：字段清洗、动作单拍化、开场钩子与弹幕槽点。
3. 队列化：真任务队列 + 暂停/续跑 + 失败单镜重试。
4. 多场景与多机位资产：一集多场景底图自动分配（当前已按关键词挑图，仍需扩场景库）。

## License

MIT
