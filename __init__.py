import os
import sys
import torch
import numpy as np
import subprocess
import json
import struct
import re
import random
import time
import shutil
import folder_paths
from PIL import Image, ImageOps

VIDEO_EXTENSIONS = {'.mp4', '.avi', '.mov', '.mkv', '.wmv', '.flv', '.webm', '.m4v', '.mpg', '.mpeg', '.3gp'}
IMAGE_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tiff', '.tif', '.gif', '.ico', '.jfif', '.ppm', '.pgm'}
AUDIO_EXTENSIONS = {'.mp3', '.wav', '.flac', '.ogg', '.aac', '.m4a', '.wma', '.opus', '.aiff', '.wv', '.ape', '.au', '.ra', '.mid', '.mp2', '.ac3', '.dts', '.amr'}


# ==================== ffmpeg 路径 ====================
def get_ffmpeg_path():
    try:
        cd = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        for p in [os.path.join(cd, "ffmpeg.exe"), os.path.join(cd, "bin", "ffmpeg.exe"),
                  os.path.join(cd, "ffmpeg", "ffmpeg.exe")]:
            if os.path.isfile(p): return p
        f = shutil.which("ffmpeg")
        if f: return f
    except: pass
    return "ffmpeg"


def get_ffprobe_path():
    try:
        cd = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        for p in [os.path.join(cd, "ffprobe.exe"), os.path.join(cd, "bin", "ffprobe.exe"),
                  os.path.join(cd, "ffmpeg", "ffprobe.exe")]:
            if os.path.isfile(p): return p
        f = shutil.which("ffprobe")
        if f: return f
    except: pass
    return "ffprobe"


FFMPEG = get_ffmpeg_path()
FFPROBE = get_ffprobe_path()
print(f"[B站-此生已陷] ffmpeg: {FFMPEG}")
print(f"[B站-此生已陷] ffprobe: {FFPROBE}")


# ==================== 进度条支持 ====================
_pbar_server = None
try:
    import server as _sv
    _pbar_server = _sv.PromptServer.instance
except:
    pass


def _send_progress(node_id, value, max_val):
    if _pbar_server and node_id:
        try:
            _pbar_server.send_sync("progress", {
                "node": str(node_id), "value": value, "max": max_val,
            })
        except: pass


# ==================== ffmpeg 工具 ====================
def _run_popen(cmd):
    kw = {"stdout": subprocess.PIPE, "stderr": subprocess.DEVNULL}  # stderr 必须 DEVNULL，否则管道满死锁
    if sys.platform == "win32":
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW
        si = subprocess.STARTUPINFO(); si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        kw["startupinfo"] = si
    return subprocess.Popen(cmd, **kw)


def run_cmd(cmd, timeout=60):
    try:
        kw = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "timeout": timeout}
        if sys.platform == "win32":
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW
            si = subprocess.STARTUPINFO(); si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            kw["startupinfo"] = si
        p = subprocess.run(cmd, **kw)
        return p.stdout, p.stderr, p.returncode
    except subprocess.TimeoutExpired: return b"", b"", -1
    except Exception as e:
        print(f"[B站-此生已陷] 命令失败: {e}"); return b"", b"", -1


# ==================== 视频信息 ====================
def get_video_info(vp):
    stdout, _, rc = run_cmd([FFPROBE, "-v", "quiet", "-print_format", "json",
                              "-show_format", "-show_streams", vp], 30)
    if rc != 0 or not stdout: return _fallback_info(vp)
    try: info = json.loads(stdout.decode("utf-8", errors="replace"))
    except: return _fallback_info(vp)
    vs = as_ = None
    for s in info.get("streams", []):
        ct = s.get("codec_type", "")
        if ct == "video" and not vs: vs = s
        elif ct == "audio" and not as_: as_ = s
    fps = 24.0
    if vs:
        for rs in [vs.get("r_frame_rate", ""), vs.get("avg_frame_rate", "")]:
            if rs and "/" in rs:
                try:
                    n, d = [float(x) for x in rs.split("/")]
                    if d > 0 and 1 < n/d < 120: fps = n/d; break
                except: continue
            elif rs:
                try:
                    v = float(rs)
                    if 1 < v < 120: fps = v; break
                except: continue
    w = int(vs.get("width", 0)) if vs else 0
    h = int(vs.get("height", 0)) if vs else 0
    total = 0
    if vs:
        try: total = int(vs.get("nb_frames", 0))
        except: pass
    dur = 0
    try: dur = float(info.get("format", {}).get("duration", 0))
    except: pass
    if dur <= 0 and vs:
        try: dur = float(vs.get("duration", 0))
        except: pass
    if total == 0 and dur > 0: total = int(dur * fps)
    ha = as_ is not None; asr, ach = 44100, 2
    if as_:
        try: asr = int(as_.get("sample_rate", 44100))
        except: pass
        try: ach = int(as_.get("channels", 2))
        except: pass
    vcodec = vs.get("codec_name", "").lower() if vs else ""
    fmt_name = info.get("format", {}).get("format_name", "").lower()
    return {"width": w, "height": h, "fps": fps, "total_frames": total,
            "has_audio": ha, "audio_sample_rate": asr, "audio_channels": ach,
            "duration": dur, "vcodec": vcodec, "format_name": fmt_name}


def _fallback_info(vp):
    _, stderr, _ = run_cmd([FFMPEG, "-i", vp, "-f", "null", "-"], 30)
    txt = ""
    try: txt = stderr.decode("utf-8", errors="replace")
    except:
        try: txt = stderr.decode("gbk", errors="replace")
        except: pass
    w, h, fps, ha, asr, ach, dur = 0, 0, 24.0, False, 44100, 2, 0
    m = re.search(r'Stream.*Video:.*?(\d{2,5})x(\d{2,5})', txt)
    if m: w, h = int(m.group(1)), int(m.group(2))
    m = re.search(r'(\d+(?:\.\d+)?)\s*fps', txt)
    if m: fps = float(m.group(1))
    if re.search(r'Stream.*Audio:', txt):
        ha = True
        m = re.search(r'Audio:.*?(\d{4,6})\s*Hz', txt)
        if m: asr = int(m.group(1))
    m = re.search(r'Duration:\s*(\d+):(\d+):(\d+)\.(\d+)', txt)
    if m:
        hh, mm, ss, ms = m.groups()
        dur = int(hh)*3600+int(mm)*60+int(ss)+int(ms)/100.0
    total = int(dur*fps) if dur > 0 else 0
    return {"width": w, "height": h, "fps": fps, "total_frames": total,
            "has_audio": ha, "audio_sample_rate": asr, "audio_channels": ach,
            "duration": dur, "vcodec": "", "format_name": ""}


# ==================== 流式帧读取 (interval 推入 ffmpeg select 滤镜) ====================
def extract_frames_streaming(vp, sw, sh, start_frame=0, max_frames=0,
                              fps=24.0, target_fps=0, tw=0, th=0, interval=1,
                              expected_total=0, node_id=None):
    cmd = [FFMPEG]
    if start_frame > 0: cmd.extend(["-ss", f"{start_frame/fps:.4f}"])
    cmd.extend(["-i", vp, "-v", "quiet"])
    vf = []
    if target_fps > 0: vf.append(f"fps={target_fps}")
    if tw > 0 and th > 0: vf.append(f"scale={tw}:{th}")
    elif tw > 0: vf.append(f"scale={tw}:-2")
    elif th > 0: vf.append(f"scale=-2:{th}")
    if interval > 1:
        vf.append(f"select='not(mod(n\\,{interval}))'")
        vf.append("setpts=N/FRAME_RATE/TB")
    if vf: cmd.extend(["-vf", ",".join(vf)])
    if max_frames > 0: cmd.extend(["-frames:v", str(max_frames)])
    cmd.extend(["-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"])

    ow, oh = sw, sh
    if tw > 0 and th > 0: ow, oh = tw, th
    elif tw > 0:
        ow = tw; oh = int(round(sh * tw / sw))
        if oh % 2: oh += 1
    elif th > 0:
        oh = th; ow = int(round(sw * th / sh))
        if ow % 2: ow += 1

    frame_size = ow * oh * 3
    if frame_size == 0: return None, 0, 0

    est_total = expected_total
    if max_frames > 0:
        est_total = min(max_frames, est_total) if est_total > 0 else max_frames
    if interval > 1 and est_total > 0: est_total = max(1, est_total // interval)
    if est_total <= 0: est_total = 100

    # 直接预分配 float32，每帧 uint8→float32 即时转换，不堆积中间数据
    per_frame_mb = oh * ow * 3 * 4 / 1024 / 1024
    est_mem_mb = per_frame_mb * est_total
    print(f"[B站-此生已陷] 💾 {est_total}帧 {ow}x{oh} float32约{est_mem_mb:.0f}MB")

    alloc = min(est_total, 100000)
    result = torch.empty(alloc, oh, ow, 3, dtype=torch.float32)

    proc = _run_popen(cmd)
    count = 0
    buf = b""
    CHUNK = max(frame_size * 8, 1024 * 1024)
    read_start = time.time()
    READ_TIMEOUT = 300

    try:
        while True:
            if time.time() - read_start > READ_TIMEOUT:
                print(f"[B站-此生已陷] ⚠️ 读取超时 ({READ_TIMEOUT}s)，强制终止")
                try: proc.kill()
                except: pass
                proc.wait()
                break
            data = proc.stdout.read(CHUNK)
            if not data: break
            buf += data
            while len(buf) >= frame_size:
                raw = buf[:frame_size]
                buf = buf[frame_size:]
                if count >= result.shape[0]:
                    new_size = count + 200
                    new_t = torch.empty(new_size, oh, ow, 3, dtype=torch.float32)
                    new_t[:count] = result
                    result = new_t
                # uint8 → float32 即时转换，不存 uint8 副本
                frame_u8 = np.frombuffer(raw, dtype=np.uint8).reshape(oh, ow, 3)
                result[count] = torch.from_numpy(frame_u8).float().div_(255.0)
                count += 1
                if count % max(1, min(10, est_total // 20)) == 0 or count == 1:
                    _send_progress(node_id, min(count, est_total), est_total)
        proc.wait()
    except Exception as e:
        print(f"[B站-此生已陷] 流式读取异常: {e}")
        try: proc.kill()
        except: pass

    if count == 0: return None, 0, 0

    _send_progress(node_id, est_total, est_total)
    result = result[:count].contiguous()
    return result, ow, oh


# ==================== 音频提取 ====================
def extract_audio(vp, sr=44100, ch=2, start_frame=0, max_frames=0, fps=24.0, target_fps=0, dur=0):
    cmd = [FFMPEG]
    if start_frame > 0: cmd.extend(["-ss", f"{start_frame/fps:.4f}"])
    cmd.extend(["-i", vp, "-v", "quiet", "-vn"])
    if max_frames > 0:
        ofps = target_fps if target_fps > 0 else fps
        cmd.extend(["-t", f"{max_frames/ofps:.4f}"])
    cmd.extend(["-acodec", "pcm_f32le", "-ar", str(sr), "-ac", str(ch), "-f", "wav", "pipe:1"])
    stdout, _, _ = run_cmd(cmd, 300)
    if not stdout or len(stdout) < 100: return None
    try: return _parse_wav(stdout, sr, ch)
    except: return None


def extract_audio_file(ap, sr=44100, ch=2, start_time=0.0, max_duration=0.0):
    """提取纯音频文件为 AUDIO dict。"""
    cmd = [FFMPEG]
    if start_time > 0: cmd.extend(["-ss", f"{start_time:.4f}"])
    cmd.extend(["-i", ap, "-v", "quiet", "-vn"])
    if max_duration > 0: cmd.extend(["-t", f"{max_duration:.4f}"])
    cmd.extend(["-acodec", "pcm_f32le", "-ar", str(sr), "-ac", str(ch), "-f", "wav", "pipe:1"])
    stdout, _, _ = run_cmd(cmd, 300)
    if not stdout or len(stdout) < 100: return None
    try: return _parse_wav(stdout, sr, ch)
    except: return None


def _parse_wav(data, sr, ch):
    if len(data) < 44 or data[:4] != b'RIFF': return None
    pos = 12
    while pos < len(data) - 8:
        cid = data[pos:pos+4]; csz = struct.unpack('<I', data[pos+4:pos+8])[0]
        if cid == b'data':
            s = pos + 8; sz = min(csz, len(data) - s)
            pcm = data[s:s+sz]; pcm = pcm[:(len(pcm)//4)*4]
            a = np.frombuffer(pcm, dtype=np.float32); ns = len(a) // ch
            if ns == 0: return None
            a = a[:ns*ch].reshape(ns, ch)
            return {"waveform": torch.from_numpy(a.copy()).float().permute(1, 0).unsqueeze(0), "sample_rate": sr}
        pos += 8 + csz
        if csz % 2: pos += 1
    return None


def make_silent(dur, sr=44100, ch=2):
    return {"waveform": torch.zeros(1, ch, max(int(dur * sr), sr)), "sample_rate": sr}


# ==================== 视频预览优化 ====================
def _can_copy_stream(info, start_frame, max_frames, tfps, tw, th):
    fmt = info.get("format_name", "")
    if "mp4" not in fmt and "m4a" not in fmt and "mov" not in fmt: return False
    vcodec = info.get("vcodec", "")
    if vcodec not in ("h264", "avc", "avc1"): return False
    if tfps > 0 or tw > 0 or th > 0: return False
    return True


def create_preview(vp, info, sfps, start_frame, max_frames, tfps, tw, th, temp_dir):
    try:
        fn = f"csyx_{int(time.time()*1000)}.mp4"
        fp = os.path.join(temp_dir, fn)
        has_audio = info.get("has_audio", False)
        use_copy = _can_copy_stream(info, start_frame, max_frames, tfps, tw, th)

        if use_copy and start_frame == 0 and max_frames == 0:
            try: os.link(vp, fp)
            except (OSError, NotImplementedError): shutil.copy2(vp, fp)
            if os.path.isfile(fp) and os.path.getsize(fp) > 100:
                print(f"[B站-此生已陷] 🎬 预览(直接复制): {os.path.getsize(fp)/1024:.0f}KB")
                return fn

        cmd = [FFMPEG, "-y"]
        if start_frame > 0: cmd.extend(["-ss", f"{start_frame/sfps:.4f}"])
        cmd.extend(["-i", vp])
        ofps = tfps if tfps > 0 else sfps
        if max_frames > 0: cmd.extend(["-t", f"{max_frames/ofps:.4f}"])

        if use_copy:
            cmd.extend(["-c:v", "copy"])
            if has_audio: cmd.extend(["-c:a", "copy"])
            else: cmd.extend(["-an"])
            cmd.extend(["-movflags", "+faststart", "-v", "quiet", fp])
        else:
            vf = []
            if tfps > 0: vf.append(f"fps={tfps}")
            if tw > 0 and th > 0: vf.append(f"scale={tw}:{th}")
            elif tw > 0: vf.append(f"scale={tw}:-2")
            elif th > 0: vf.append(f"scale=-2:{th}")
            if vf: cmd.extend(["-vf", ",".join(vf)])
            cmd.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
                         "-crf", "28", "-movflags", "+faststart"])
            if has_audio: cmd.extend(["-c:a", "aac", "-b:a", "128k", "-ac", "2"])
            else: cmd.extend(["-an"])
            cmd.extend(["-v", "quiet", fp])

        kw = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "timeout": 600}
        if sys.platform == "win32":
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW
            si = subprocess.STARTUPINFO(); si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            kw["startupinfo"] = si
        proc = subprocess.run(cmd, **kw)
        if proc.returncode != 0 or not os.path.isfile(fp) or os.path.getsize(fp) < 100:
            if use_copy:
                print("[B站-此生已陷] ⚠️ copy流失败，回退到编码")
                return _create_preview_encode(vp, has_audio, sfps, start_frame, max_frames, tfps, tw, th, temp_dir)
            return None
        mode_str = "copy流" if use_copy else "编码"
        print(f"[B站-此生已陷] 🎬 预览({mode_str}): {os.path.getsize(fp)/1024:.0f}KB")
        return fn
    except: return None


def _create_preview_encode(vp, has_audio, sfps, start_frame, max_frames, tfps, tw, th, temp_dir):
    try:
        fn = f"csyx_{int(time.time()*1000)}_enc.mp4"
        fp = os.path.join(temp_dir, fn)
        cmd = [FFMPEG, "-y"]
        if start_frame > 0: cmd.extend(["-ss", f"{start_frame/sfps:.4f}"])
        cmd.extend(["-i", vp])
        ofps = tfps if tfps > 0 else sfps
        if max_frames > 0: cmd.extend(["-t", f"{max_frames/ofps:.4f}"])
        vf = []
        if tfps > 0: vf.append(f"fps={tfps}")
        if tw > 0 and th > 0: vf.append(f"scale={tw}:{th}")
        elif tw > 0: vf.append(f"scale={tw}:-2")
        elif th > 0: vf.append(f"scale=-2:{th}")
        if vf: cmd.extend(["-vf", ",".join(vf)])
        cmd.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
                     "-crf", "28", "-movflags", "+faststart"])
        if has_audio: cmd.extend(["-c:a", "aac", "-b:a", "128k", "-ac", "2"])
        else: cmd.extend(["-an"])
        cmd.extend(["-v", "quiet", fp])
        kw = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "timeout": 600}
        if sys.platform == "win32":
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW
            si = subprocess.STARTUPINFO(); si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            kw["startupinfo"] = si
        proc = subprocess.run(cmd, **kw)
        if proc.returncode != 0 or not os.path.isfile(fp) or os.path.getsize(fp) < 100: return None
        print(f"[B站-此生已陷] 🎬 预览(回退编码): {os.path.getsize(fp)/1024:.0f}KB")
        return fn
    except: return None


# ==================== 文件扫描 ====================
def _get_input_video_files():
    files = []
    input_dir = folder_paths.get_input_directory()
    if not os.path.isdir(input_dir): return files
    for f in sorted(os.listdir(input_dir)):
        if os.path.splitext(f)[1].lower() in VIDEO_EXTENSIONS: files.append(f)
    return files


def _get_input_image_files():
    files = []
    input_dir = folder_paths.get_input_directory()
    if not os.path.isdir(input_dir): return files
    for f in sorted(os.listdir(input_dir)):
        if os.path.splitext(f)[1].lower() in IMAGE_EXTENSIONS: files.append(f)
    return files


def _get_input_audio_files():
    files = []
    input_dir = folder_paths.get_input_directory()
    if not os.path.isdir(input_dir): return files
    for f in sorted(os.listdir(input_dir)):
        if os.path.splitext(f)[1].lower() in AUDIO_EXTENSIONS: files.append(f)
    return files


# ==================== 图片加载工具 ====================
def _load_image(path):
    img = Image.open(path)
    img = ImageOps.exif_transpose(img)
    if hasattr(img, "n_frames") and img.n_frames > 1:
        img.seek(0)
    img = img.convert("RGB")
    img_np = np.array(img).astype(np.float32) / 255.0
    img_tensor = torch.from_numpy(img_np).unsqueeze(0)
    return img_tensor


# ==================== API 路由 ====================
try:
    from aiohttp import web
    import server

    @server.PromptServer.instance.routes.get("/csyx/video_list")
    async def get_video_list(request):
        return web.json_response({"files": _get_input_video_files()})

    @server.PromptServer.instance.routes.get("/csyx/image_list")
    async def get_image_list(request):
        return web.json_response({"files": _get_input_image_files()})

    @server.PromptServer.instance.routes.get("/csyx/audio_list")
    async def get_audio_list(request):
        return web.json_response({"files": _get_input_audio_files()})
except Exception as e:
    print(f"[B站-此生已陷] [WARN] API路由注册失败: {e}")


# ==================== 索引计算（共用） ====================
def _calc_index(counters, uid, suffix, vidx, mode, total):
    key = str(uid) + suffix
    if mode == "固定":
        counters.pop(key, None)
        return min(vidx, total - 1)
    if mode == "递增":
        if key not in counters: counters[key] = vidx
        else: counters[key] += 1
        return counters[key] % total
    if mode == "递减":
        if key not in counters: counters[key] = vidx
        else: counters[key] -= 1
        return counters[key] % total
    if mode == "随机":
        r = random.randint(0, total - 1)
        counters[key] = r
        return r
    return vidx % total


# ==================== 视频加载节点 ====================
class VideoLoaderNode:
    _counters = {}

    @classmethod
    def INPUT_TYPES(cls):
        vf = _get_input_video_files()
        if not vf: vf = ["无视频文件"]
        return {
            "required": {
                "批量模式": ("BOOLEAN", {"default": False}),
                "视频": (vf, {"default": vf[0]}),
                "文件夹路径": ("STRING", {"default": "", "multiline": False, "placeholder": "视频文件夹路径，如 D:/videos"}),
                "视频编号": ("INT", {"default": 0, "min": 0, "max": 99999, "step": 1, "display": "number"}),
                "索引模式": (["固定", "递增", "递减", "随机"], {"default": "递增"}),
                "帧数读取上限": ("INT", {"default": 0, "min": 0, "max": 9999999, "step": 1, "display": "number",
                    "tooltip": "0=读取全部帧，设置数值可限制最大读取帧数，减少显存占用"}),
                "起始帧": ("INT", {"default": 0, "min": 0, "max": 9999999, "step": 1, "display": "number"}),
                "跳过前X帧": ("INT", {"default": 0, "min": 0, "max": 9999999, "step": 1, "display": "number"}),
                "间隔": ("INT", {"default": 1, "min": 1, "max": 100, "step": 1, "display": "number",
                    "tooltip": "每隔N帧取1帧，可大幅减少帧数和显存占用"}),
                "强制帧率": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 120.0, "step": 0.01, "display": "number"}),
                "自定义宽度": ("INT", {"default": 0, "min": 0, "max": 8192, "step": 2, "display": "number"}),
                "自定义高度": ("INT", {"default": 0, "min": 0, "max": 8192, "step": 2, "display": "number"}),
            },
            "hidden": {"unique_id": "UNIQUE_ID"},
        }

    RETURN_TYPES = ("IMAGE", "AUDIO", "VHS_VIDEOINFO", "FLOAT", "INT")
    RETURN_NAMES = ("图像", "音频", "视频信息", "输出帧率", "帧数")
    FUNCTION = "load_video"
    CATEGORY = "B站-此生已陷"
    OUTPUT_NODE = True

    @classmethod
    def IS_CHANGED(cls, **kwargs): return float("NaN")

    def load_video(self, **kwargs):
        batch_mode = kwargs.get("批量模式", False)
        video_file = kwargs.get("视频", "")
        folder = kwargs.get("文件夹路径", "").strip().strip('"').strip("'")
        vidx = kwargs.get("视频编号", 0)
        mode = kwargs.get("索引模式", "递增")
        mf = kwargs.get("帧数读取上限", 0)
        sf = kwargs.get("起始帧", 0)
        skip = kwargs.get("跳过前X帧", 0)
        interval = kwargs.get("间隔", 1)
        tfps = kwargs.get("强制帧率", 0.0)
        tw = kwargs.get("自定义宽度", 0)
        th = kwargs.get("自定义高度", 0)
        uid = kwargs.get("unique_id", None)

        actual_start = sf + skip
        idx = 0

        if batch_mode:
            if not folder: raise ValueError("[B站-此生已陷] ❌ 批量模式下请输入视频文件夹路径！")
            if not os.path.isdir(folder): raise ValueError(f"[B站-此生已陷] ❌ 文件夹不存在: {folder}")
            vlist = sorted([f for f in os.listdir(folder) if os.path.splitext(f)[1].lower() in VIDEO_EXTENSIONS])
            if not vlist: raise ValueError(f"[B站-此生已陷] ❌ 未找到视频: {folder}")
            total = len(vlist)
            idx = _calc_index(self.__class__._counters, uid, "_v", vidx, mode, total)
            name = vlist[idx]; path = os.path.join(folder, name)
            print(f"\n[B站-此生已陷] 📹 批量模式 [{idx}/{total-1}] {name} (模式:{mode})")
        else:
            if not video_file or video_file == "无视频文件": raise ValueError("[B站-此生已陷] ❌ 请选择或上传一个视频文件！")
            path = os.path.join(folder_paths.get_input_directory(), video_file); name = video_file
            if not os.path.isfile(path): raise ValueError(f"[B站-此生已陷] ❌ 视频文件不存在: {path}")
            print(f"\n[B站-此生已陷] 📹 单文件模式: {name}")

        _send_progress(uid, 0, 100)
        info = get_video_info(path)
        sw, sh, sfps = info["width"], info["height"], info["fps"]
        if sw == 0 or sh == 0: raise ValueError(f"[B站-此生已陷] ❌ 无法读取: {name}")
        print(f"[B站-此生已陷] 📐 {sw}x{sh} {sfps:.1f}fps {info['duration']:.1f}s {info['total_frames']}帧")

        # 短边超过 1080 的视频自动缩放至 1K（可用自定义宽高覆盖）
        if tw == 0 and th == 0:
            short = min(sw, sh)
            if short > 1080:
                scale = 1080.0 / short
                tw = int(sw * scale); th = int(sh * scale)
                tw -= tw % 2; th -= th % 2
                print(f"[B站-此生已陷] 🔧 自动缩放至1K: {tw}x{th}")

        utfps = tfps if tfps > 0 else 0
        ofps = tfps if tfps > 0 else sfps
        read_max = mf if mf > 0 else 0
        est_total = info["total_frames"]
        if actual_start > 0 and est_total > 0: est_total = max(0, est_total - actual_start)
        if read_max > 0: est_total = min(read_max, est_total) if est_total > 0 else read_max

        _send_progress(uid, 1, 100)
        frames, ow, oh = extract_frames_streaming(path, sw, sh, start_frame=actual_start, max_frames=read_max,
                                                    fps=sfps, target_fps=utfps, tw=tw, th=th, interval=interval,
                                                    expected_total=est_total, node_id=uid)
        if frames is None or frames.shape[0] == 0: raise ValueError(f"[B站-此生已陷] ❌ 提取帧失败: {name}")

        fc = frames.shape[0]
        _send_progress(uid, 90, 100)

        audio = None
        if info["has_audio"]:
            audio = extract_audio(path, sr=info["audio_sample_rate"], ch=info["audio_channels"],
                                  start_frame=actual_start, max_frames=read_max, fps=sfps, target_fps=utfps, dur=info["duration"])
        if audio is None: audio = make_silent(fc / ofps if ofps > 0 else 1.0)

        vinfo = {"source_fps": sfps, "source_frame_count": info["total_frames"], "source_duration": info["duration"],
                 "source_width": sw, "source_height": sh, "loaded_fps": ofps, "loaded_frame_count": fc,
                 "loaded_duration": fc/ofps if ofps > 0 else 0.0, "loaded_width": ow, "loaded_height": oh}
        print(f"[B站-此生已陷] ✅ {fc}帧 {ow}x{oh} {ofps:.2f}fps")

        ui = {"actual_index": [idx]}
        _send_progress(uid, 95, 100)

        if not batch_mode:
            ui["direct_preview"] = [{"filename": name, "subfolder": "", "type": "input", "format": "video/mp4",
                                     "width": ow, "height": oh, "fps": ofps, "frames": fc}]
        else:
            td = folder_paths.get_temp_directory(); os.makedirs(td, exist_ok=True)
            mp4 = create_preview(path, info, sfps, actual_start, read_max, tfps, tw, th, td)
            if mp4: ui["video"] = [{"filename": mp4, "subfolder": "", "type": "temp", "format": "video/mp4",
                                     "width": ow, "height": oh, "fps": ofps, "frames": fc}]

        _send_progress(uid, 100, 100)
        return {"ui": ui, "result": (frames, audio, vinfo, ofps, fc)}


# ==================== 图片加载节点 ====================
class ImageLoaderNode:
    _counters = {}

    @classmethod
    def INPUT_TYPES(cls):
        imf = _get_input_image_files()
        if not imf: imf = ["无图片文件"]
        return {
            "required": {
                "批量模式": ("BOOLEAN", {"default": False}),
                "图片": (imf, {"default": imf[0]}),
                "文件夹路径": ("STRING", {"default": "", "multiline": False, "placeholder": "图片文件夹路径，如 D:/images"}),
                "图片编号": ("INT", {"default": 0, "min": 0, "max": 99999, "step": 1, "display": "number"}),
                "索引模式": (["固定", "递增", "递减", "随机"], {"default": "递增"}),
            },
            "hidden": {"unique_id": "UNIQUE_ID"},
        }

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("图像",)
    FUNCTION = "load_image"
    CATEGORY = "B站-此生已陷"
    OUTPUT_NODE = True

    @classmethod
    def IS_CHANGED(cls, **kwargs): return float("NaN")

    def load_image(self, **kwargs):
        batch_mode = kwargs.get("批量模式", False)
        image_file = kwargs.get("图片", "")
        folder = kwargs.get("文件夹路径", "").strip().strip('"').strip("'")
        vidx = kwargs.get("图片编号", 0)
        mode = kwargs.get("索引模式", "递增")
        uid = kwargs.get("unique_id", None)
        idx = 0

        if batch_mode:
            if not folder: raise ValueError("[B站-此生已陷] ❌ 批量模式下请输入图片文件夹路径！")
            if not os.path.isdir(folder): raise ValueError(f"[B站-此生已陷] ❌ 文件夹不存在: {folder}")
            ilist = sorted([f for f in os.listdir(folder) if os.path.splitext(f)[1].lower() in IMAGE_EXTENSIONS])
            if not ilist: raise ValueError(f"[B站-此生已陷] ❌ 未找到图片: {folder}")
            total = len(ilist)
            idx = _calc_index(self.__class__._counters, uid, "_i", vidx, mode, total)
            name = ilist[idx]; path = os.path.join(folder, name)
            print(f"\n[B站-此生已陷] 🖼️ 批量模式 [{idx}/{total-1}] {name} (模式:{mode})")
        else:
            if not image_file or image_file == "无图片文件": raise ValueError("[B站-此生已陷] ❌ 请选择或上传一个图片文件！")
            path = os.path.join(folder_paths.get_input_directory(), image_file); name = image_file
            if not os.path.isfile(path): raise ValueError(f"[B站-此生已陷] ❌ 图片文件不存在: {path}")
            print(f"\n[B站-此生已陷] 🖼️ 单文件模式: {name}")

        img_tensor = _load_image(path)
        h, w = img_tensor.shape[1], img_tensor.shape[2]
        print(f"[B站-此生已陷] ✅ {w}x{h}")

        ui = {"actual_index": [idx]}
        if not batch_mode:
            ui["preview_image"] = [{"filename": name, "subfolder": "", "type": "input", "width": w, "height": h}]
        else:
            td = folder_paths.get_temp_directory(); os.makedirs(td, exist_ok=True)
            ext = os.path.splitext(name)[1].lower()
            temp_name = f"csyx_img_{int(time.time()*1000)}{ext}"
            try: shutil.copy2(path, os.path.join(td, temp_name))
            except Exception as e: print(f"[B站-此生已陷] ⚠️ 预览复制失败: {e}")
            if os.path.isfile(os.path.join(td, temp_name)):
                ui["preview_image"] = [{"filename": temp_name, "subfolder": "", "type": "temp", "width": w, "height": h}]

        return {"ui": ui, "result": (img_tensor,)}


# ==================== 音频加载节点 ====================
class AudioLoaderNode:
    _counters = {}

    @classmethod
    def INPUT_TYPES(cls):
        af = _get_input_audio_files()
        if not af: af = ["无音频文件"]
        return {
            "required": {
                "批量模式": ("BOOLEAN", {"default": False}),
                "音频": (af, {"default": af[0]}),
                "文件夹路径": ("STRING", {"default": "", "multiline": False, "placeholder": "音频文件夹路径，如 D:/audio"}),
                "音频编号": ("INT", {"default": 0, "min": 0, "max": 99999, "step": 1, "display": "number"}),
                "索引模式": (["固定", "递增", "递减", "随机"], {"default": "递增"}),
                "起始位置(秒)": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 36000.0, "step": 0.1, "display": "number",
                    "tooltip": "从第N秒开始读取音频"}),
                "读取时长(秒)": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 36000.0, "step": 0.1, "display": "number",
                    "tooltip": "0=读取全部，设置数值可限制最大读取时长"}),
            },
            "hidden": {"unique_id": "UNIQUE_ID"},
        }

    RETURN_TYPES = ("AUDIO", "FLOAT", "INT")
    RETURN_NAMES = ("音频", "采样率", "通道数")
    FUNCTION = "load_audio"
    CATEGORY = "B站-此生已陷"
    OUTPUT_NODE = True

    @classmethod
    def IS_CHANGED(cls, **kwargs): return float("NaN")

    def load_audio(self, **kwargs):
        batch_mode = kwargs.get("批量模式", False)
        audio_file = kwargs.get("音频", "")
        folder = kwargs.get("文件夹路径", "").strip().strip('"').strip("'")
        aidx = kwargs.get("音频编号", 0)
        mode = kwargs.get("索引模式", "递增")
        start_time = kwargs.get("起始位置(秒)", 0.0)
        max_dur = kwargs.get("读取时长(秒)", 0.0)
        uid = kwargs.get("unique_id", None)
        idx = 0

        if batch_mode:
            if not folder: raise ValueError("[B站-此生已陷] ❌ 批量模式下请输入音频文件夹路径！")
            if not os.path.isdir(folder): raise ValueError(f"[B站-此生已陷] ❌ 文件夹不存在: {folder}")
            alist = sorted([f for f in os.listdir(folder) if os.path.splitext(f)[1].lower() in AUDIO_EXTENSIONS])
            if not alist: raise ValueError(f"[B站-此生已陷] ❌ 未找到音频: {folder}")
            total = len(alist)
            idx = _calc_index(self.__class__._counters, uid, "_a", aidx, mode, total)
            name = alist[idx]; path = os.path.join(folder, name)
            print(f"\n[B站-此生已陷] 🔊 批量模式 [{idx}/{total-1}] {name} (模式:{mode})")
        else:
            if not audio_file or audio_file == "无音频文件": raise ValueError("[B站-此生已陷] ❌ 请选择或上传一个音频文件！")
            path = os.path.join(folder_paths.get_input_directory(), audio_file); name = audio_file
            if not os.path.isfile(path): raise ValueError(f"[B站-此生已陷] ❌ 音频文件不存在: {path}")
            print(f"\n[B站-此生已陷] 🔊 单文件模式: {name}")

        _send_progress(uid, 0, 100)
        audio = extract_audio_file(path, start_time=start_time, max_duration=max_dur)
        if audio is None:
            dur = max_dur if max_dur > 0 else 1.0
            audio = make_silent(dur)
            print("[B站-此生已陷] ⚠️ 音频提取失败，使用静默音频")

        sample_rate = audio["sample_rate"]
        waveform = audio["waveform"]
        if waveform.dim() == 3: channels = waveform.shape[1]
        elif waveform.dim() == 2: channels = waveform.shape[0]
        else: channels = 1
        duration_sec = waveform.shape[-1] / sample_rate if sample_rate > 0 else 0.0
        print(f"[B站-此生已陷] ✅ {duration_sec:.1f}s {sample_rate}Hz {channels}ch")

        ui = {"actual_index": [idx]}
        _send_progress(uid, 100, 100)
        return {"ui": ui, "result": (audio, float(sample_rate), channels)}


# ==================== 注册 ====================
NODE_CLASS_MAPPINGS = {
    "B站-此生已陷-视频加载节点": VideoLoaderNode,
    "B站-此生已陷-图片加载节点": ImageLoaderNode,
    "B站-此生已陷-音频加载节点": AudioLoaderNode,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "B站-此生已陷-视频加载节点": "B站-此生已陷-视频加载节点 🎬",
    "B站-此生已陷-图片加载节点": "B站-此生已陷-图片加载节点 🖼️",
    "B站-此生已陷-音频加载节点": "B站-此生已陷-音频加载节点 🔊",
}
WEB_DIRECTORY = "./js"
