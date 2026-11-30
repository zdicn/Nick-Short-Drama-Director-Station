import json, sys, time, os, urllib.request, urllib.parse

API="http://127.0.0.1:8188"
UNET="qwen_image_2.1_int8_convrot.safetensors"
TE="qwen3vl_8b_int8_convrot.safetensors"
VAE="qwen_image_2.1_vae_bf16.safetensors"

BASE = ("全身高清写实摄影，浅暖灰无缝棚背景，均匀平光，无投影，无文字无标签，")
CH = ("苏清鸢，二十岁上下的古典东方女子，鹅蛋脸，杏眼，细眉，唇色淡红，"
      "乌黑长发在头顶挽成高髻、两侧垂两缕长发过肩，发间一支细银簪，未施浓妆；"
      "身穿米白底淡竹叶暗纹的宽袖立领长衫，外罩同色薄纱比甲，青绿色布腰带在腰前打结，"
      "下着素白长裙到脚踝，脚穿素色布鞋。")
LOCK = "中性 A-pose，双臂离身体约 30 度，双脚与肩同宽平行，头顶与脚底留白充足，" + BASE + CH

CARD = ("专业角色四视图设定图，画面横向排版四列，从左到右依次为："
        "第一列人物头部高清特写（头顶到胸口，头部占满该列，发型发饰完整不裁切）；"
        "第二列全身正面站立；第三列全身背面站立（背对镜头，看不到脸，后发收拢）；"
        "第四列全身标准 90 度侧面站立（只露一只眼）。"
        "四列人物为同一人，五官、脸型、发型、发饰、服装、材质、配色完全一致；"
        "四列人物等高，脚底在同一条基线上，每列居中，列间留白均匀；"
        "不添加分割线、边框、标注文字或装饰元素；" + LOCK)

PORTRAIT = ("单人定妆照，竖幅全身，人物居中，头顶与脚底留白充足，"
            "正面微侧 15 度站立，视线看向镜头，神情平静，" + LOCK)

def graph(prompt, w_h, seed):
    w, h = w_h
    return {
      "1": {"class_type":"UNETLoader","inputs":{"unet_name":UNET,"weight_dtype":"default"}},
      "2": {"class_type":"CLIPLoader","inputs":{"clip_name":TE,"type":"qwen_image","device":"default"}},
      "3": {"class_type":"VAELoader","inputs":{"vae_name":VAE}},
      "4": {"class_type":"EmptyLatentImage","inputs":{"width":w,"height":h,"batch_size":1}},
      "5": {"class_type":"TextEncodeQwenImage21","inputs":{
             "clip":["2",0],"prompt":prompt,"negative_prompt":"低分辨率，低画质，肢体畸形，手指畸形，画面过饱和，蜡像感，人脸无细节，过度光滑，画面具有AI感。构图混乱。文字模糊，扭曲","resolution":1024}},
      "6": {"class_type":"KSampler","inputs":{"model":["1",0],"positive":["5",0],"negative":["5",1],
             "latent_image":["4",0],"seed":seed,"steps":25,"cfg":1.0,
             "sampler_name":"euler","scheduler":"simple","denoise":1.0}},
      "7": {"class_type":"VAEDecode","inputs":{"samples":["6",0],"vae":["3",0]}},
      "8": {"class_type":"SaveImage","inputs":{"images":["7",0],"filename_prefix":"nike/q21"}},
      "9": {"class_type":"ResolutionSelector","inputs":{"aspect_ratio":"3:2 (Photo)","megapixels":2.5,"multiple":32}},
    }

def submit(g):
    data=json.dumps({"prompt":g,"client_id":"nikeq21"}).encode()
    req=urllib.request.Request(API+"/prompt", data=data, headers={"Content-Type":"application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=30).read())["prompt_id"]

def wait(pid, timeout=1800):
    t0=time.time()
    while time.time()-t0<timeout:
        h=json.loads(urllib.request.urlopen(f"{API}/history/{pid}", timeout=20).read())
        if pid in h:
            st=h[pid].get("status",{})
            if st.get("completed") or st.get("status_str")=="success":
                return h[pid]
            if st.get("status_str")=="error":
                raise RuntimeError(json.dumps(st, ensure_ascii=False)[:800])
        time.sleep(5)
    raise TimeoutError(pid)

def fetch(h, out):
    for nid, o in h["outputs"].items():
        for im in o.get("images", []):
            q=urllib.parse.urlencode({"filename":im["filename"],"subfolder":im.get("subfolder",""),"type":im.get("type","output")})
            with urllib.request.urlopen(f"{API}/view?{q}", timeout=120) as r, open(out,"wb") as f:
                f.write(r.read())
            return out
    raise RuntimeError("no image")

def run(prompt, w, h, seed, out):
    g=graph(prompt,(w,h),seed); g.pop("9")
    pid=submit(g); hh=wait(pid); print("OK", fetch(hh,out), flush=True)

if __name__=="__main__":
    mode=sys.argv[1]; os.makedirs("/root/nike/sheet/q21", exist_ok=True)
    if mode=="card":
        run(CARD, 1936, 1290, 11, "/root/nike/sheet/q21/card_1936.png")
    elif mode=="portrait":
        run(PORTRAIT, 1064, 1892, 11, "/root/nike/sheet/q21/portrait_1064.png")
    else:
        run(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5]), sys.argv[6])
