# -*- coding: utf-8 -*-
"""尼可短剧一条线 · ComfyUI 图构建器（API 格式）
把「资产线」与「成片线」用代码生成，避免手改 JSON。

三镜像取舍后的定版配方：
  底模  MiniMax H3 Ref2VA pruned int8（多参考图 + 音色参考，原生出声）
  加速  ref2v turbo 4step LoRA + Star7 激活分块 + comfy_kitchen int8 注意力
  稀疏  Star7 UnifiedAcceleration(spark+vpack) → 产出 h3_context
  二采  Star7 OneClickHD（3D 潜空间放大 + 低强度二采）
  修脸  Star7 FaceRefineLatent（小脸重绘贴回）
  解码  Star7 ChunkedDecode（分块解 AV latent 出 frames+audio）
  资产  Qwen-Image-2.1 turbo int8 + qwen3vl_8b int8（带参考图编辑）
"""

H3 = dict(
    unet="minimax_h3_ref2va_pruned_int8_convrot.safetensors",
    lora="minimax_h3_ref2v_turbo_4step_v0.1_comfyui_bf16.safetensors",
    clip="qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
    vae="minimax_h3_video_vae_fp16.safetensors",
    avae="minimax_h3_audio_vae_fp32.safetensors",
    upscaler="minimax_h3_latent_upscaler_3d_fp16.safetensors",
)
QW = dict(
    unet="qwen_image_2.1_turbo_int8_convrot.safetensors",
    lora="p_q_image_2.1_6_steps_v0.2_comfyui_bf16.safetensors",
    clip="qwen3vl_8b_int8_convrot.safetensors",
    vae="qwen_image_2.1_vae_bf16.safetensors",
)


def frames_for(seconds, fps=24):
    """H3 帧网格：5 + 17k，取离目标时长最近的合法帧数。"""
    target = max(1, round(seconds * fps))
    k = max(0, round((target - 5) / 17))
    return 5 + 17 * k


class G:
    """极简图构造器：add(cls, **inputs) -> node_id"""

    def __init__(self):
        self.nodes = {}

    def add(self, cls, **inputs):
        nid = str(len(self.nodes) + 1)
        self.nodes[nid] = {"class_type": cls, "inputs": inputs}
        return nid

    def img(self, filename):
        # 必须用 Star7 的 V3 加载节点：核心 H3 节点吃的是 V3 张量，legacy LoadImage 给的是 list
        return self.add("MiniMaxH3LoadImageScaleStar7", image=filename,
                        **{"最长边": 1280, "允许小图放大": False,
                           "调整比例": False, "目标比例": "16:9"})

    def aud(self, filename):
        return self.add("LoadAudio", audio=filename)


def build_shot(prompt, image_files, audio_file=None, width=480, height=864,
               seconds=5, seed=0, steps=6, hd=True, face=True, face_count=1,
               hd_megapixels=1.0, hd_preset="平衡高清", face_preset="自动平衡",
               windows=None, prefix="nike/shot", accel_mode="vpack-only"):
    """单镜成片图。image_files/audio_file 为容器 input 目录内的相对文件名。"""
    g = G()
    length = frames_for(seconds)

    unet = g.add("UNETLoader", unet_name=H3["unet"], weight_dtype="default")
    lora = g.add("LoraLoaderModelOnly", model=[unet, 0], lora_name=H3["lora"],
                 strength_model=1.0)
    chunk = g.add("MiniMaxH3ActivationChunkStar7", model=[lora, 0],
                  chunk_tokens=8192, auto_halve_on_oom=True, verbose=False,
                  mlp_chunk_tokens=8192, disable_dynamic_prefetch="off",
                  qkv_chunk_tokens=8192, out_proj_chunk_tokens=4096,
                  reuse_mlp_weights=True, attention_backend="comfy_kitchen_int8")
    clip = g.add("CLIPLoader", clip_name=H3["clip"], type="minimax", device="default")
    vvae = g.add("VAELoader", vae_name=H3["vae"])
    avae = g.add("VAELoader", vae_name=H3["avae"])

    # 动态输入用「点号扁平键」，才能走 io.Image 的类型转换（嵌套 dict 会把 list 原样塞进去）
    refs = {"ref_images.ref_image_%d" % i: [g.img(f), 0]
            for i, f in enumerate(image_files)}
    ref_audios = ({"ref_audios.ref_audio_0": [g.aud(audio_file), 0]}
                  if audio_file else {})
    audio_mode = ("仅作音频参考 / Reference Only" if audio_file
                  else "模型原生生成 / Native")
    mp = g.add("MiniMaxH3MaterialPromptStar7", model=[chunk, 0],
               clip=[clip, 0], video_vae=[vvae, 0], audio_vae=[avae, 0],
               prompt=prompt, width=width, height=height, length=length,
               task_type="自动判断 / Auto", audio_mode=audio_mode,
               audio_denoise_strength=0.35,
               reference_quality="匹配生成画布 / Match",
               **refs, **ref_audios)
    # outputs: 0 model, 1 positive, 2 av_latent, 3 mux_audio, 4 refine_context, 5 report

    shift = g.add("MiniMaxH3SigmaShift", model=[mp, 0], shift_video=6.0,
                  shift_audio=3.0)
    model_out = shift
    use_win = (length > 124) if windows is None else windows
    if use_win:
        model_out = g.add("MiniMaxH3ContextWindows", model=[shift, 0],
                          context_length=124, context_overlap=39,
                          fuse_method="pyramid", freenoise=True,
                          split_conds_to_windows=False)

    sampler = g.add("KSamplerSelect", sampler_name="res_multistep")
    sched = g.add("BasicScheduler", model=[model_out, 0], scheduler="simple",
                  steps=steps, denoise=1.0)
    noise = g.add("RandomNoise", noise_seed=int(seed))
    guider = g.add("BasicGuider", model=[model_out, 0], conditioning=[mp, 1])
    sample = g.add("SamplerCustomAdvanced", noise=[noise, 0], guider=[guider, 0],
                   sampler=[sampler, 0], sigmas=[sched, 0], latent_image=[mp, 2])

    latent = [sample, 0]
    if hd:
        latent = [g.add("MiniMaxH3OneClickHDStar7", enable_hd=True,
                        sampled_av_latent=latent, h3_context=[mp, 4],
                        upscale_model=H3["upscaler"],
                        second_pass_lora="继承一采",
                        second_pass_lora_strength=1.0,
                        second_pass_attention="继承一采", preset=hd_preset,
                        target_megapixels=float(hd_megapixels), refine_steps=2,
                        refine_strength=0.25, seed=int(seed), enable_tiling=False,
                        tile_count=2, tile_overlap=128), 0]
    if face:
        latent = [g.add("MiniMaxH3FaceRefineLatentStar7",
                        sampled_av_latent=latent, refine_context=[mp, 4],
                        enable_refine=True, face_detector="face_yolov8m.pt",
                        face_lora="继承一采", face_lora_strength=1.0,
                        face_attention="继承一采", face_count=int(face_count),
                        preset=face_preset, target_face="主人物", refine_steps=4,
                        custom_strength=0.3, custom_canvas="自动",
                        custom_crop_context=2.6, custom_blend=0.9,
                        custom_feather=20, seed=int(seed),
                        preserve_repair_detail=True), 0]

    dec = g.add("MiniMaxH3ChunkedDecodeStar7", av_latent=latent,
                video_vae=[vvae, 0], audio_vae=[avae, 0])
    video = g.add("CreateVideo", images=[dec, 0], fps=24.0, audio=[dec, 1],
                  codec="auto")
    g.add("SaveVideo", video=[video, 0], filename_prefix=prefix,
          format="auto", codec="auto")
    return g.nodes, length


def build_asset(prompt, image_files=(), negative="", width=832, height=1216,
                seed=0, steps=6, prefix="nike/asset"):
    """千问 2.1 turbo 生图 / 参考图改图（最多 2 张参考）。"""
    g = G()
    unet = g.add("UNETLoader", unet_name=QW["unet"], weight_dtype="default")
    lora = g.add("LoraLoaderModelOnly", model=[unet, 0], lora_name=QW["lora"],
                 strength_model=1.0)
    clip = g.add("CLIPLoader", clip_name=QW["clip"], type="qwen_image", device="default")
    vae = g.add("VAELoader", vae_name=QW["vae"])
    extra = {}
    for i, f in enumerate(list(image_files)[:2]):
        # 动态参考图必须用「点号扁平键」放在节点顶层，且千问用的是 1 起编号 image_1/image_2
        extra["images.image_%d" % (i + 1)] = [g.img(f), 0]
    enc = g.add("TextEncodeQwenImage21", clip=[clip, 0], prompt=prompt,
                negative_prompt=negative, resolution=int(max(width, height)),
                **extra, vae=[vae, 0])
    latent = g.add("EmptyLatentImage", width=width, height=height, batch_size=1)
    sampler = g.add("KSamplerSelect", sampler_name="res_multistep")
    sched = g.add("BasicScheduler", model=[lora, 0], scheduler="simple",
                  steps=steps, denoise=1.0)
    noise = g.add("RandomNoise", noise_seed=int(seed))
    guider = g.add("BasicGuider", model=[lora, 0], conditioning=[enc, 0])
    sample = g.add("SamplerCustomAdvanced", noise=[noise, 0], guider=[guider, 0],
                   sampler=[sampler, 0], sigmas=[sched, 0], latent_image=[latent, 0])
    dec = g.add("VAEDecode", samples=[sample, 0], vae=[vae, 0])
    g.add("SaveImage", images=[dec, 0], filename_prefix=prefix)
    return g.nodes

Z = {"unet": "z_image_turbo_bf16.safetensors",
     "clip": "qwen_3_4b.safetensors",
     "vae": "ae.safetensors"}


def build_zimage(prompt, width=1248, height=832, seed=7, steps=8, shift=3.0,
                 prefix="nike/zimg"):
    """Z-Image Turbo 满精度 bf16 文生图（8 步，cfg 1.0，res_multistep/simple）"""
    g = G()
    unet = g.add("UNETLoader", unet_name=Z["unet"], weight_dtype="default")
    clip = g.add("CLIPLoader", clip_name=Z["clip"], type="lumina2", device="default")
    vae = g.add("VAELoader", vae_name=Z["vae"])
    pos = g.add("CLIPTextEncode", clip=[clip, 0], text=prompt)
    neg = g.add("ConditioningZeroOut", conditioning=[pos, 0])
    ms = g.add("ModelSamplingAuraFlow", model=[unet, 0], shift=shift)
    lat = g.add("EmptySD3LatentImage", width=width, height=height, batch_size=1)
    ks = g.add("KSampler", model=[ms, 0], positive=[pos, 0], negative=[neg, 0],
               latent_image=[lat, 0], seed=seed, steps=steps, cfg=1.0,
               sampler_name="res_multistep", scheduler="simple", denoise=1.0)
    dec = g.add("VAEDecode", samples=[ks, 0], vae=[vae, 0])
    g.add("SaveImage", images=[dec, 0], filename_prefix=prefix)
    return g.nodes

def build_asset_raw(prompt, width=1248, height=832, seed=7, steps=8, negative="",
                    prefix="nike/asset_raw"):
    """不挂 6 步蒸馏 LoRA，直接用 turbo 主干（验证官方 8 步是否更干净）"""
    g = G()
    unet = g.add("UNETLoader", unet_name=QW["unet"], weight_dtype="default")
    clip = g.add("CLIPLoader", clip_name=QW["clip"], type="qwen_image", device="default")
    vae = g.add("VAELoader", vae_name=QW["vae"])
    enc = g.add("TextEncodeQwenImage21", clip=[clip, 0], prompt=prompt,
                negative_prompt=negative, resolution=int(max(width, height)), vae=[vae, 0])
    lat = g.add("EmptyLatentImage", width=width, height=height, batch_size=1)
    sampler = g.add("KSamplerSelect", sampler_name="res_multistep")
    sched = g.add("BasicScheduler", model=[unet, 0], scheduler="simple",
                  steps=steps, denoise=1.0)
    noise = g.add("RandomNoise", noise_seed=int(seed))
    guider = g.add("BasicGuider", model=[unet, 0], conditioning=[enc, 0])
    sample = g.add("SamplerCustomAdvanced", noise=[noise, 0], guider=[guider, 0],
                   sampler=[sampler, 0], sigmas=[sched, 0], latent_image=[lat, 0])
    dec = g.add("VAEDecode", samples=[sample, 0], vae=[vae, 0])
    g.add("SaveImage", images=[dec, 0], filename_prefix=prefix)
    return g.nodes

def build_hires(prompt, image_file, width=2496, height=1664, seed=7, steps=8,
                denoise=0.35, prefix="nike/hires"):
    """高清重建：1MP 出图后按目标尺寸重采样，再用 qwen2.1 turbo 低噪重绘补细节（非插值）"""
    g = G()
    unet = g.add("UNETLoader", unet_name=QW["unet"], weight_dtype="default")
    clip = g.add("CLIPLoader", clip_name=QW["clip"], type="qwen_image", device="default")
    vae = g.add("VAELoader", vae_name=QW["vae"])
    src = g.add("LoadImage", image=image_file)
    scaled = g.add("ImageScale", image=[src, 0], upscale_method="lanczos",
                   width=width, height=height, crop="disabled")
    lat = g.add("VAEEncode", pixels=[scaled, 0], vae=[vae, 0])
    enc = g.add("TextEncodeQwenImage21", clip=[clip, 0], prompt=prompt,
                negative_prompt="", resolution=int(max(width, height)), vae=[vae, 0])
    sampler = g.add("KSamplerSelect", sampler_name="res_multistep")
    sched = g.add("BasicScheduler", model=[unet, 0], scheduler="simple",
                  steps=steps, denoise=denoise)
    noise = g.add("RandomNoise", noise_seed=int(seed))
    guider = g.add("BasicGuider", model=[unet, 0], conditioning=[enc, 0])
    sample = g.add("SamplerCustomAdvanced", noise=[noise, 0], guider=[guider, 0],
                   sampler=[sampler, 0], sigmas=[sched, 0], latent_image=[lat, 0])
    dec = g.add("VAEDecode", samples=[sample, 0], vae=[vae, 0])
    g.add("SaveImage", images=[dec, 0], filename_prefix=prefix)
    return g.nodes

def build_zimage_base(prompt, negative="low quality, blurry, deformed", width=1248, height=832,
                      seed=7, steps=30, cfg=3.5, shift=3.0, prefix="nike/zbase"):
    """Z-Image Base（非 turbo 主干，真实 CFG，多步采样，细节完整）"""
    g = G()
    unet = g.add("UNETLoader", unet_name="z_image_bf16.safetensors", weight_dtype="default")
    clip = g.add("CLIPLoader", clip_name=Z["clip"], type="lumina2", device="default")
    vae = g.add("VAELoader", vae_name=Z["vae"])
    pos = g.add("CLIPTextEncode", clip=[clip, 0], text=prompt)
    neg = g.add("CLIPTextEncode", clip=[clip, 0], text=negative)
    ms = g.add("ModelSamplingAuraFlow", model=[unet, 0], shift=shift)
    lat = g.add("EmptySD3LatentImage", width=width, height=height, batch_size=1)
    ks = g.add("KSampler", model=[ms, 0], positive=[pos, 0], negative=[neg, 0],
               latent_image=[lat, 0], seed=seed, steps=steps, cfg=cfg,
               sampler_name="dpmpp_2m", scheduler="simple", denoise=1.0)
    dec = g.add("VAEDecode", samples=[ks, 0], vae=[vae, 0])
    g.add("SaveImage", images=[dec, 0], filename_prefix=prefix)
    return g.nodes
