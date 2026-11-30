# -*- coding: utf-8 -*-
"""运行参数（不写进代码）。

优先级：settings.json < 环境变量 NDS_* < 调用方显式传参。
换机器、换模型、换分辨率只改 settings.json，不动代码。
"""
import json
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_JSON = os.path.join(_HERE, "settings.json")

DEFAULTS = {
    "paths": {"root": "/root/nike", "comfy_input": "/root/ComfyUI/input/nike",
              "comfy_output": "output/video"},
    "services": {"comfy": "http://127.0.0.1:8188", "lib": "http://127.0.0.1:8091",
                 "agent": "http://127.0.0.1:8090", "port": 8095},
    "image": {"unet": "qwen_image_2.1_int8_convrot.safetensors",
              "text_encoder": "qwen3vl_8b_int8_convrot.safetensors",
              "vae": "qwen_image_2.1_vae_bf16.safetensors",
              "width": 864, "height": 1536, "steps": 25, "cfg": 1.0,
              "sampler": "euler", "scheduler": "simple", "resolution": 1024},
    "video": {"unet_i2v": "minimax_h3_fl2va_pruned_int8_convrot.safetensors",
              "unet_r2v": "minimax_h3_ref2va_pruned_int8_convrot.safetensors",
              "clip": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
              "vae_video": "minimax_h3_video_vae_fp16.safetensors",
              "vae_audio": "minimax_h3_audio_vae_fp32.safetensors",
              "width": 480, "height": 832, "fps": 24, "steps": 25, "cfg": 1.0,
              "shift_video": 12, "shift_audio": 3, "sampler": "res_multistep",
              "scheduler": "simple", "ref_max_size": 864, "segment_seconds": 5,
              "max_seconds": 15, "clear_vram_between_segments": True},
}

ENV = {"NDS_ROOT": ("paths", "root"),
       "NDS_COMFY_INPUT": ("paths", "comfy_input"),
       "NDS_COMFY_URL": ("services", "comfy"),
       "NDS_PORT": ("services", "port")}


def _merge(dst, src):
    for k, v in (src or {}).items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _merge(dst[k], v)
        else:
            dst[k] = v


def load(path=None):
    cfg = json.loads(json.dumps(DEFAULTS))
    try:
        with open(path or _JSON, encoding="utf-8") as f:
            _merge(cfg, json.load(f))
    except Exception:
        pass
    for env, (sec, key) in ENV.items():
        if os.environ.get(env):
            v = os.environ[env]
            cfg[sec][key] = int(v) if key == "port" and v.isdigit() else v
    return cfg


CFG = load()


def get(section, key=None, default=None):
    sec = CFG.get(section, {})
    if key is None:
        return sec
    return sec.get(key, default)
