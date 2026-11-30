import json, time, urllib.request, urllib.parse
API="http://127.0.0.1:8188"; OUT="/root/nike/sheet/q21/edit_red2.png"
LOCK=("苏清鸢，二十岁上下的古典东方女子，鹅蛋脸，杏眼，细眉，唇色淡红，乌黑长发在头顶挽成高髻、"
      "两侧垂两缕长发过肩，发间一支细银簪；米白底淡竹叶暗纹宽袖立领长衫，外罩同色薄纱比甲，"
      "下着素白长裙到脚踝，素色布鞋；全身高清写实摄影，浅暖灰无缝棚背景，均匀平光。")
PROMPT=("保持 <image1> 中人物的五官、发型、姿态、服装款式与材质完全不变，只把腰前的青绿色布腰带替换成同款式的深红色缎面腰带，其余保持不变，" + LOCK)
g={
 "1":{"class_type":"UNETLoader","inputs":{"unet_name":"qwen_image_2.1_int8_convrot.safetensors","weight_dtype":"default"}},
 "2":{"class_type":"CLIPLoader","inputs":{"clip_name":"qwen3vl_8b_int8_convrot.safetensors","type":"qwen_image","device":"default"}},
 "3":{"class_type":"VAELoader","inputs":{"vae_name":"qwen_image_2.1_vae_bf16.safetensors"}},
 "4":{"class_type":"LoadImage","inputs":{"image":"nike/src_portrait.png"}},
 "5":{"class_type":"TextEncodeQwenImage21","inputs":{"clip":["2",0],"prompt":PROMPT,"negative_prompt":"脸部变化，服装款式变化，画质下降","resolution":0,"vae":["3",0],"images.image_1":["4",0]}},
 "6":{"class_type":"EmptyLatentImage","inputs":{"width":1064,"height":1892,"batch_size":1}},
 "7":{"class_type":"KSampler","inputs":{"model":["1",0],"positive":["5",0],"negative":["5",1],"latent_image":["6",0],
        "seed":31,"steps":25,"cfg":1.0,"sampler_name":"euler","scheduler":"simple","denoise":1.0}},
 "8":{"class_type":"VAEDecode","inputs":{"samples":["7",0],"vae":["3",0]}},
 "9":{"class_type":"SaveImage","inputs":{"images":["8",0],"filename_prefix":"nike/q21edit2"}}
}
data=json.dumps({"prompt":g,"client_id":"nikeedit2"}).encode()
r=urllib.request.urlopen(urllib.request.Request(API+"/prompt",data=data,headers={"Content-Type":"application/json"}),timeout=30)
pid=json.loads(r.read())
if pid.get("error"): raise SystemExit(json.dumps(pid,ensure_ascii=False)[:900])
pid=pid["prompt_id"]
t0=time.time()
while time.time()-t0<900:
    h=json.loads(urllib.request.urlopen(f"{API}/history/{pid}",timeout=20).read())
    if pid in h:
        st=h[pid].get("status",{})
        if st.get("status_str")=="error": raise SystemExit(json.dumps(st,ensure_ascii=False)[:900])
        if st.get("completed") or st.get("status_str")=="success":
            for o in h[pid]["outputs"].values():
                for im in o.get("images",[]):
                    q=urllib.parse.urlencode({"filename":im["filename"],"subfolder":im.get("subfolder",""),"type":im.get("type","output")})
                    with urllib.request.urlopen(f"{API}/view?{q}",timeout=120) as rr, open(OUT,"wb") as f: f.write(rr.read())
            print("OK",OUT,flush=True); break
    time.sleep(5)
else: print("TIMEOUT")
