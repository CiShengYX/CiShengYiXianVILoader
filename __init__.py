from __future__ import annotations

import asyncio
import math
import os
import queue
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import torch
from PIL import Image, ImageOps

import folder_paths

from .media_core import (
    AUDIO_EXTENSIONS,
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    MediaLoaderError,
    PreviewCache,
    browser_can_play_video,
    calculate_output_dimensions,
    counter_index,
    direct_media_files,
    effective_fps,
    ensure_audio_memory_safe,
    ensure_memory_safe,
    estimate_output_frames,
    find_binary,
    format_bytes,
    probe_media,
    recursive_media_files,
    resolve_direct_child,
    resolve_directory_under_root,
    resolve_under_root,
    run_command,
    subprocess_options,
)


FFMPEG = find_binary("ffmpeg", __file__)
FFPROBE = find_binary("ffprobe", __file__)
PREVIEW_SUBFOLDER = "csyx_media_preview"
PREVIEW_ROOT = os.path.join(folder_paths.get_temp_directory(), PREVIEW_SUBFOLDER)
PREVIEW_CACHE = PreviewCache(PREVIEW_ROOT, FFMPEG)
PIL_IMAGE_EXTENSIONS = IMAGE_EXTENSIONS.intersection({item.lower() for item in Image.registered_extensions()})

print(f"[B站-此生已陷] ffmpeg: {FFMPEG}")
print(f"[B站-此生已陷] ffprobe: {FFPROBE}")


def _send_progress(node_id, value, maximum):
    if node_id is None:
        return
    try:
        import server
        server.PromptServer.instance.send_sync(
            "progress",
            {"node": str(node_id), "value": int(value), "max": max(1, int(maximum))},
        )
    except Exception:
        pass


def _check_interrupted():
    try:
        import comfy.model_management as model_management
        model_management.throw_exception_if_processing_interrupted()
    except ImportError:
        return


def _input_descriptor(relative_name: str) -> dict:
    normalized = relative_name.replace("\\", "/")
    return {
        "filename": normalized.rsplit("/", 1)[-1],
        "subfolder": normalized.rsplit("/", 1)[0] if "/" in normalized else "",
        "type": "input",
    }


def _temp_descriptor(filename: str) -> dict:
    return {"filename": filename, "subfolder": PREVIEW_SUBFOLDER, "type": "temp"}


def _video_preview(path: str, relative_name: str | None, info: dict, force_proxy: bool = False) -> dict:
    direct_extension = Path(path).suffix.lower() in {".mp4", ".m4v", ".webm"}
    if relative_name is not None and not force_proxy and direct_extension and browser_can_play_video(info):
        descriptor = _input_descriptor(relative_name)
        descriptor["preview_mode"] = "original"
    else:
        descriptor = _temp_descriptor(PREVIEW_CACHE.video_proxy(path, info))
        descriptor["preview_mode"] = "lightweight"
    descriptor.update({
        "width": info.get("width", 0),
        "height": info.get("height", 0),
        "fps": info.get("fps", 0),
        "frames": info.get("total_frames", 0),
        "duration": info.get("duration", 0),
    })
    return descriptor


_BROWSER_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".ico", ".jfif"}
_BROWSER_AUDIO_EXTENSIONS = {".mp3", ".wav", ".ogg", ".m4a", ".aac", ".opus", ".flac"}


def _image_preview(path: str, relative_name: str | None, force_proxy: bool = False) -> dict:
    if relative_name is not None and not force_proxy and Path(path).suffix.lower() in _BROWSER_IMAGE_EXTENSIONS:
        descriptor = _input_descriptor(relative_name)
        descriptor["preview_mode"] = "original"
        return descriptor
    descriptor = _temp_descriptor(PREVIEW_CACHE.image_proxy(path))
    descriptor["preview_mode"] = "lightweight"
    return descriptor


def _image_preview_with_size(path: str, relative_name: str | None, force_proxy: bool = False) -> dict:
    descriptor = _image_preview(path, relative_name, force_proxy)
    with Image.open(path) as source:
        source.seek(0)
        ensure_memory_safe(int(source.width), int(source.height), 1, 1)
        oriented = ImageOps.exif_transpose(source)
        descriptor.update({"width": int(oriented.width), "height": int(oriented.height)})
    return descriptor


def _audio_preview(path: str, relative_name: str | None, force_proxy: bool = False) -> dict:
    if relative_name is not None and not force_proxy and Path(path).suffix.lower() in _BROWSER_AUDIO_EXTENSIONS:
        descriptor = _input_descriptor(relative_name)
        descriptor["preview_mode"] = "original"
        return descriptor
    descriptor = _temp_descriptor(PREVIEW_CACHE.audio_proxy(path))
    descriptor["preview_mode"] = "lightweight"
    return descriptor


def _input_files(extensions: set[str]) -> list[str]:
    return recursive_media_files(folder_paths.get_input_directory(), extensions)


def _select_media(
    batch_mode: bool,
    selected_file: str,
    folder: str,
    requested_index: int,
    index_mode: str,
    extensions: set[str],
    counters: dict,
    unique_id,
    suffix: str,
    empty_label: str,
) -> tuple[str, str, int, str | None]:
    if batch_mode:
        cleaned_folder = folder.strip().strip('"').strip("'")
        if not cleaned_folder:
            raise MediaLoaderError("批量模式下请输入 input 目录内的相对文件夹")
        input_root = folder_paths.get_input_directory()
        safe_folder = resolve_directory_under_root(input_root, cleaned_folder)
        files = direct_media_files(safe_folder, extensions)
        if not files:
            raise MediaLoaderError("所选 input 子文件夹中没有支持的媒体文件")
        index = counter_index(counters, unique_id, suffix, requested_index, index_mode, files, safe_folder)
        name = files[index]
        path = resolve_direct_child(safe_folder, name)
        relative = os.path.relpath(path, os.path.realpath(input_root)).replace(os.sep, "/")
        return path, name, index, relative
    if not selected_file or selected_file == empty_label:
        raise MediaLoaderError("请选择或上传媒体文件")
    path = resolve_under_root(folder_paths.get_input_directory(), selected_file)
    if Path(path).suffix.lower() not in extensions:
        raise MediaLoaderError(f"文件扩展名不受支持: {selected_file}")
    return path, selected_file, 0, selected_file.replace("\\", "/")


def _read_stderr(handle) -> str:
    try:
        handle.flush()
        handle.seek(0, os.SEEK_END)
        length = handle.tell()
        handle.seek(max(0, length - 8192))
        return handle.read().decode("utf-8", errors="replace")
    except Exception:
        return ""


def _extract_video_frames(
    path: str,
    info: dict,
    start_frame: int,
    frame_cap: int,
    forced_fps: float,
    target_width: int,
    target_height: int,
    interval: int,
    expected_frames: int,
    budget_bytes: int,
    node_id,
) -> tuple[torch.Tensor, int, int]:
    source_width = int(info["width"])
    source_height = int(info["height"])
    source_fps = float(info["fps"])
    output_width, output_height = calculate_output_dimensions(
        source_width, source_height, target_width, target_height
    )
    output_rate = effective_fps(source_fps, forced_fps, interval)
    command = [FFMPEG, "-hide_banner", "-loglevel", "error"]
    if start_frame > 0:
        command += ["-ss", f"{start_frame / source_fps:.9f}"]
    command += ["-i", path, "-an"]
    filters = []
    if forced_fps > 0:
        filters.append(f"fps={forced_fps:.9f}")
    if interval > 1:
        filters.append(f"select=not(mod(n\\,{interval}))")
        filters.append(f"setpts=N/({output_rate:.9f}*TB)")
    if output_width != source_width or output_height != source_height:
        filters.append(f"scale={output_width}:{output_height}")
    if filters:
        command += ["-vf", ",".join(filters)]
    if frame_cap > 0:
        command += ["-frames:v", str(frame_cap)]
    command += ["-vsync", "0", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]

    frame_size = output_width * output_height * 3
    if frame_size <= 0:
        raise MediaLoaderError("计算出的输出尺寸无效")
    float_frame_bytes = output_height * output_width * 3 * 4
    safe_allocation_limit = max(1, budget_bytes // max(1, float_frame_bytes))
    allocation = min(
        safe_allocation_limit,
        max(1, expected_frames + max(2, int(math.ceil(expected_frames * 0.01)))),
    )
    if frame_cap > 0:
        allocation = min(allocation, frame_cap)
    allocation = max(1, allocation)
    result = torch.empty((allocation, output_height, output_width, 3), dtype=torch.float32)
    count = 0
    buffer = bytearray()
    data_queue: queue.Queue = queue.Queue(maxsize=4)
    stopped = threading.Event()

    with tempfile.TemporaryFile() as stderr_file:
        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=stderr_file,
                **subprocess_options(),
            )
        except OSError as exc:
            raise MediaLoaderError(f"无法启动 FFmpeg 视频解码器: {exc}") from exc

        def reader():
            def emit(value):
                while not stopped.is_set():
                    try:
                        data_queue.put(value, timeout=0.2)
                        return
                    except queue.Full:
                        continue
            try:
                while not stopped.is_set():
                    chunk = process.stdout.read(max(frame_size, min(frame_size * 4, 16 * 1024 * 1024)))
                    emit(chunk)
                    if not chunk:
                        break
            except Exception as exc:
                emit(exc)

        thread = threading.Thread(target=reader, name="csyx-video-reader", daemon=True)
        thread.start()
        last_data = time.monotonic()
        try:
            while True:
                _check_interrupted()
                try:
                    item = data_queue.get(timeout=1.0)
                except queue.Empty:
                    if time.monotonic() - last_data > 300:
                        raise MediaLoaderError("FFmpeg 连续 300 秒没有输出，已终止读取")
                    if process.poll() is not None and data_queue.empty():
                        break
                    continue
                if isinstance(item, Exception):
                    raise MediaLoaderError(f"视频管道读取失败: {item}")
                if not item:
                    break
                last_data = time.monotonic()
                buffer.extend(item)
                while len(buffer) >= frame_size:
                    remaining_cap = frame_cap - count if frame_cap > 0 else len(buffer) // frame_size
                    batch_count = min(len(buffer) // frame_size, remaining_cap)
                    if batch_count <= 0:
                        stopped.set()
                        break
                    required = count + batch_count
                    if required > result.shape[0]:
                        new_size = max(required, int(math.ceil(result.shape[0] * 1.5)))
                        if frame_cap > 0:
                            new_size = min(new_size, frame_cap)
                        transient = (result.shape[0] + new_size) * output_height * output_width * 3 * 4
                        if new_size <= result.shape[0] or transient > budget_bytes:
                            raise MediaLoaderError(
                                "视频实际帧数超过元数据估计，安全预算不允许继续扩容；请设置帧数读取上限"
                            )
                        grown = torch.empty((new_size, output_height, output_width, 3), dtype=torch.float32)
                        grown[:count].copy_(result[:count])
                        result = grown
                    raw_size = batch_count * frame_size
                    batch = np.frombuffer(buffer, dtype=np.uint8, count=raw_size).reshape(
                        batch_count, output_height, output_width, 3
                    )
                    source_tensor = torch.from_numpy(batch)
                    target = result[count:required]
                    target.copy_(source_tensor)
                    target.div_(255.0)
                    del source_tensor, target, batch
                    del buffer[:raw_size]
                    count = required
                    if count == 1 or count % max(1, expected_frames // 100) == 0:
                        _send_progress(node_id, min(count, expected_frames), expected_frames)
                if stopped.is_set():
                    break
        except Exception:
            stopped.set()
            try:
                process.kill()
            except Exception:
                pass
            raise
        finally:
            stopped.set()
            if frame_cap > 0 and count >= frame_cap and process.poll() is None:
                try:
                    process.terminate()
                except Exception:
                    pass
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            try:
                process.stdout.close()
            except Exception:
                pass
            thread.join(timeout=2)
        error_text = _read_stderr(stderr_file)
        cap_satisfied = frame_cap > 0 and count >= frame_cap
        if process.returncode not in (0, 255) and not cap_satisfied:
            raise MediaLoaderError(f"视频帧解码失败: {error_text or 'FFmpeg 返回错误'}")
    if count == 0:
        raise MediaLoaderError("视频没有产生任何可用画面")
    frames = result[:count]
    clone_peak = (result.shape[0] + count) * output_height * output_width * 3 * 4
    if result.shape[0] > count * 1.25 and clone_peak <= budget_bytes:
        exact = frames.clone()
        del result
        frames = exact
    return frames, output_width, output_height


def _parse_wav(data: bytes, sample_rate: int, channels: int):
    if len(data) < 44 or data[:4] not in (b"RIFF", b"RF64"):
        raise MediaLoaderError("FFmpeg 返回的 WAV 数据无效")
    position = 12
    while position <= len(data) - 8:
        chunk_id = data[position:position + 4]
        chunk_size = struct.unpack("<I", data[position + 4:position + 8])[0]
        if chunk_id == b"data":
            start = position + 8
            size = min(chunk_size, len(data) - start)
            pcm = data[start:start + size]
            pcm = pcm[: len(pcm) // 4 * 4]
            samples = np.frombuffer(pcm, dtype=np.float32)
            sample_count = len(samples) // channels
            if sample_count <= 0:
                break
            samples = samples[: sample_count * channels].reshape(sample_count, channels)
            return {
                "waveform": torch.from_numpy(samples.copy()).float().permute(1, 0).unsqueeze(0),
                "sample_rate": sample_rate,
            }
        position += 8 + chunk_size + (chunk_size % 2)
    raise MediaLoaderError("WAV 数据中没有找到有效音频采样")


def _extract_audio(
    path: str,
    sample_rate: int,
    channels: int,
    start_seconds: float,
    duration: float,
    memory_duration: float | None = None,
):
    ensure_audio_memory_safe(sample_rate, channels, duration if memory_duration is None else memory_duration)
    command = [FFMPEG, "-hide_banner", "-loglevel", "error"]
    if start_seconds > 0:
        command += ["-ss", f"{start_seconds:.9f}"]
    command += ["-i", path, "-vn"]
    if duration > 0:
        command += ["-t", f"{duration:.9f}"]
    command += [
        "-acodec", "pcm_f32le", "-ar", str(sample_rate), "-ac", str(channels), "-f", "wav", "pipe:1",
    ]
    stdout, stderr, code = run_command(command, timeout=300)
    if code != 0 or len(stdout) < 44:
        detail = stderr.decode("utf-8", errors="replace")[-2000:]
        raise MediaLoaderError(f"音频解码失败: {detail or 'FFmpeg 没有返回音频'}")
    return _parse_wav(stdout, sample_rate, channels)


def _silent_audio(duration: float, sample_rate: int = 44100, channels: int = 2):
    samples = max(1, int(round(max(0.0, duration) * sample_rate)))
    return {"waveform": torch.zeros((1, channels, samples), dtype=torch.float32), "sample_rate": sample_rate}


def _fit_audio_duration(audio: dict, duration: float) -> dict:
    waveform = audio["waveform"]
    sample_rate = int(audio["sample_rate"])
    target_samples = max(1, int(round(max(0.0, duration) * sample_rate)))
    current_samples = int(waveform.shape[-1])
    if current_samples == target_samples:
        return audio
    if current_samples > target_samples:
        return {"waveform": waveform[..., :target_samples], "sample_rate": sample_rate}
    padded = torch.zeros(
        (int(waveform.shape[0]), int(waveform.shape[1]), target_samples),
        dtype=torch.float32,
    )
    if current_samples > 0:
        padded[..., :current_samples].copy_(waveform)
    return {"waveform": padded, "sample_rate": sample_rate}


def _load_image(path: str) -> torch.Tensor:
    try:
        with Image.open(path) as source:
            source.seek(0)
            ensure_memory_safe(int(source.width), int(source.height), 1, 1)
            image = ImageOps.exif_transpose(source).convert("RGB")
            array = np.asarray(image, dtype=np.float32) / 255.0
    except Exception as exc:
        raise MediaLoaderError(f"图片解码失败: {exc}") from exc
    return torch.from_numpy(np.ascontiguousarray(array)).unsqueeze(0)


# API routes are registered only when ComfyUI's server is available.
try:
    from aiohttp import web
    import server

    def _preview_error(kind: str, exc: Exception):
        print(f"[B站-此生已陷] [WARN] {kind} preview failed: {type(exc).__name__}: {exc}")
        return web.json_response({"error": "预览请求无效或生成失败"}, status=400)

    @server.PromptServer.instance.routes.get("/csyx/video_list")
    async def csyx_video_list(request):
        return web.json_response({"files": _input_files(VIDEO_EXTENSIONS)})

    @server.PromptServer.instance.routes.get("/csyx/image_list")
    async def csyx_image_list(request):
        return web.json_response({"files": _input_files(PIL_IMAGE_EXTENSIONS)})

    @server.PromptServer.instance.routes.get("/csyx/audio_list")
    async def csyx_audio_list(request):
        return web.json_response({"files": _input_files(AUDIO_EXTENSIONS)})

    @server.PromptServer.instance.routes.get("/csyx/video_preview")
    async def csyx_video_preview(request):
        try:
            relative = request.rel_url.query.get("filename", "")
            path = resolve_under_root(folder_paths.get_input_directory(), relative)
            info = await asyncio.to_thread(probe_media, path, FFPROBE)
            if not info.get("width") or not info.get("height"):
                raise MediaLoaderError("所选文件没有可用视频流")
            preview = await asyncio.to_thread(_video_preview, path, relative, info, False)
            return web.json_response({"preview": preview, "info": info})
        except Exception as exc:
            return _preview_error("video", exc)

    @server.PromptServer.instance.routes.get("/csyx/image_preview")
    async def csyx_image_preview(request):
        try:
            relative = request.rel_url.query.get("filename", "")
            path = resolve_under_root(folder_paths.get_input_directory(), relative)
            preview = await asyncio.to_thread(_image_preview_with_size, path, relative, False)
            return web.json_response({"preview": preview})
        except Exception as exc:
            return _preview_error("image", exc)

    @server.PromptServer.instance.routes.get("/csyx/audio_preview")
    async def csyx_audio_preview(request):
        try:
            relative = request.rel_url.query.get("filename", "")
            path = resolve_under_root(folder_paths.get_input_directory(), relative)
            info = await asyncio.to_thread(probe_media, path, FFPROBE)
            if not info.get("has_audio"):
                raise MediaLoaderError("所选文件没有可用音频流")
            preview = await asyncio.to_thread(_audio_preview, path, relative, False)
            return web.json_response({"preview": preview, "info": info})
        except Exception as exc:
            return _preview_error("audio", exc)
except Exception as exc:
    print(f"[B站-此生已陷] [WARN] API 路由注册失败: {exc}")


class VideoLoaderNode:
    _counters = {}

    @classmethod
    def INPUT_TYPES(cls):
        files = _input_files(VIDEO_EXTENSIONS) or ["无视频文件"]
        return {
            "required": {
                "批量模式": ("BOOLEAN", {"default": False}),
                "视频": (files, {"default": files[0]}),
                "文件夹路径": ("STRING", {"default": "", "multiline": False, "placeholder": "input 内文件夹；支持相对路径或 input 绝对路径"}),
                "视频编号": ("INT", {"default": 0, "min": 0, "max": 99999, "step": 1, "display": "number"}),
                "索引模式": (["固定", "递增", "递减", "随机"], {"default": "递增"}),
                "帧数读取上限": ("INT", {"default": 0, "min": 0, "max": 9999999, "step": 1, "display": "number", "tooltip": "0=读取全部；表示最终输出给后续节点的最大 IMAGE 帧数"}),
                "起始帧": ("INT", {"default": 0, "min": 0, "max": 9999999, "step": 1, "display": "number"}),
                "跳过前X帧": ("INT", {"default": 0, "min": 0, "max": 9999999, "step": 1, "display": "number"}),
                "间隔": ("INT", {"default": 1, "min": 1, "max": 100, "step": 1, "display": "number", "tooltip": "每 N 帧取一帧；有效输出帧率同步除以 N，以保持音频时长"}),
                "强制帧率": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 120.0, "step": 0.01, "display": "number"}),
                "自定义宽度": ("INT", {"default": 0, "min": 0, "max": 8192, "step": 2, "display": "number", "tooltip": "0=保持原始尺寸；只设置一边时保持宽高比"}),
                "自定义高度": ("INT", {"default": 0, "min": 0, "max": 8192, "step": 2, "display": "number", "tooltip": "0=保持原始尺寸；只设置一边时保持宽高比"}),
            },
            "hidden": {"unique_id": "UNIQUE_ID"},
        }

    RETURN_TYPES = ("IMAGE", "AUDIO", "VHS_VIDEOINFO", "FLOAT", "INT")
    RETURN_NAMES = ("图像", "音频", "视频信息", "输出帧率", "帧数")
    FUNCTION = "load_video"
    CATEGORY = "B站-此生已陷"
    OUTPUT_NODE = True

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        return float("NaN")

    @classmethod
    def VALIDATE_INPUTS(cls, **kwargs):
        return True

    def load_video(self, **kwargs):
        batch_mode = bool(kwargs.get("批量模式", False))
        path, name, index, relative = _select_media(
            batch_mode,
            kwargs.get("视频", ""),
            kwargs.get("文件夹路径", ""),
            kwargs.get("视频编号", 0),
            kwargs.get("索引模式", "递增"),
            VIDEO_EXTENSIONS,
            self.__class__._counters,
            kwargs.get("unique_id"),
            "video",
            "无视频文件",
        )
        node_id = kwargs.get("unique_id")
        frame_cap = max(0, int(kwargs.get("帧数读取上限", 0)))
        start_frame = max(0, int(kwargs.get("起始帧", 0))) + max(0, int(kwargs.get("跳过前X帧", 0)))
        interval = max(1, int(kwargs.get("间隔", 1)))
        forced_fps = max(0.0, float(kwargs.get("强制帧率", 0.0)))
        target_width = max(0, int(kwargs.get("自定义宽度", 0)))
        target_height = max(0, int(kwargs.get("自定义高度", 0)))

        _send_progress(node_id, 0, 100)
        info = probe_media(path, FFPROBE)
        if not info.get("width") or not info.get("height"):
            raise MediaLoaderError(f"视频没有可解码画面: {name}")
        output_width, output_height = calculate_output_dimensions(
            info["width"], info["height"], target_width, target_height
        )
        expected = estimate_output_frames(info, start_frame, forced_fps, interval, frame_cap)
        if expected <= 0:
            if frame_cap <= 0:
                raise MediaLoaderError("无法确定视频输出帧数，请设置帧数读取上限")
            expected = frame_cap
        plan = ensure_memory_safe(output_width, output_height, expected, interval)
        print(
            f"[B站-此生已陷] 视频 {name}: 预计 {expected} 帧 {output_width}x{output_height}，"
            f"峰值约 {format_bytes(plan['peak_bytes'])}"
        )
        frames, output_width, output_height = _extract_video_frames(
            path, info, start_frame, frame_cap, forced_fps, target_width, target_height,
            interval, expected, plan["budget_bytes"], node_id,
        )
        frame_count = int(frames.shape[0])
        output_rate = effective_fps(info["fps"], forced_fps, interval)
        loaded_duration = frame_count / output_rate

        if info.get("has_audio"):
            audio = _fit_audio_duration(
                _extract_audio(
                    path,
                    int(info.get("audio_sample_rate") or 44100),
                    int(info.get("audio_channels") or 2),
                    start_frame / max(float(info["fps"]), 0.001),
                    loaded_duration,
                ),
                loaded_duration,
            )
        else:
            audio = _silent_audio(loaded_duration)

        video_info = {
            "source_fps": float(info["fps"]),
            "source_frame_count": int(info.get("total_frames") or 0),
            "source_duration": float(info.get("duration") or 0.0),
            "source_width": int(info["width"]),
            "source_height": int(info["height"]),
            "loaded_fps": float(output_rate),
            "loaded_frame_count": frame_count,
            "loaded_duration": loaded_duration,
            "loaded_width": output_width,
            "loaded_height": output_height,
        }
        ui = {"actual_index": [index], "video_info": [video_info], "batch_mode": [batch_mode]}
        try:
            preview = _video_preview(path, relative, info, force_proxy=batch_mode)
            preview.update({
                "output_width": output_width,
                "output_height": output_height,
                "output_fps": output_rate,
                "output_frames": frame_count,
            })
            ui["video_preview"] = [preview]
            if preview["type"] == "input":
                ui["direct_preview"] = [preview]
            else:
                ui["video"] = [preview]
        except Exception as exc:
            preview_error = f"预览生成失败，但实际视频输出已完成: {exc}"
            print(f"[B站-此生已陷] [WARN] {name}: {preview_error}")
            ui["preview_error"] = [preview_error]
        _send_progress(node_id, 100, 100)
        return {"ui": ui, "result": (frames, audio, video_info, float(output_rate), frame_count)}


class ImageLoaderNode:
    _counters = {}

    @classmethod
    def INPUT_TYPES(cls):
        files = _input_files(PIL_IMAGE_EXTENSIONS) or ["无图片文件"]
        return {
            "required": {
                "批量模式": ("BOOLEAN", {"default": False}),
                "图片": (files, {"default": files[0]}),
                "文件夹路径": ("STRING", {"default": "", "multiline": False, "placeholder": "input 内文件夹；支持相对路径或 input 绝对路径"}),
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
    def IS_CHANGED(cls, **kwargs):
        return float("NaN")

    @classmethod
    def VALIDATE_INPUTS(cls, **kwargs):
        return True

    def load_image(self, **kwargs):
        batch_mode = bool(kwargs.get("批量模式", False))
        path, name, index, relative = _select_media(
            batch_mode,
            kwargs.get("图片", ""),
            kwargs.get("文件夹路径", ""),
            kwargs.get("图片编号", 0),
            kwargs.get("索引模式", "递增"),
            PIL_IMAGE_EXTENSIONS,
            self.__class__._counters,
            kwargs.get("unique_id"),
            "image",
            "无图片文件",
        )
        image = _load_image(path)
        height, width = int(image.shape[1]), int(image.shape[2])
        ui = {"actual_index": [index], "batch_mode": [batch_mode]}
        try:
            preview = _image_preview(path, relative, force_proxy=batch_mode)
            preview.update({"width": width, "height": height})
            ui["preview_image"] = [preview]
        except Exception as exc:
            preview_error = f"预览生成失败，但实际图片输出已完成: {exc}"
            print(f"[B站-此生已陷] [WARN] {name}: {preview_error}")
            ui["preview_error"] = [preview_error]
        return {"ui": ui, "result": (image,)}


class AudioLoaderNode:
    _counters = {}

    @classmethod
    def INPUT_TYPES(cls):
        files = _input_files(AUDIO_EXTENSIONS) or ["无音频文件"]
        return {
            "required": {
                "批量模式": ("BOOLEAN", {"default": False}),
                "音频": (files, {"default": files[0]}),
                "文件夹路径": ("STRING", {"default": "", "multiline": False, "placeholder": "input 内文件夹；支持相对路径或 input 绝对路径"}),
                "音频编号": ("INT", {"default": 0, "min": 0, "max": 99999, "step": 1, "display": "number"}),
                "索引模式": (["固定", "递增", "递减", "随机"], {"default": "递增"}),
                "起始位置(秒)": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 36000.0, "step": 0.1, "display": "number"}),
                "读取时长(秒)": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 36000.0, "step": 0.1, "display": "number"}),
            },
            "hidden": {"unique_id": "UNIQUE_ID"},
        }

    RETURN_TYPES = ("AUDIO", "FLOAT", "INT")
    RETURN_NAMES = ("音频", "采样率", "通道数")
    FUNCTION = "load_audio"
    CATEGORY = "B站-此生已陷"
    OUTPUT_NODE = True

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        return float("NaN")

    @classmethod
    def VALIDATE_INPUTS(cls, **kwargs):
        return True

    def load_audio(self, **kwargs):
        batch_mode = bool(kwargs.get("批量模式", False))
        path, name, index, relative = _select_media(
            batch_mode,
            kwargs.get("音频", ""),
            kwargs.get("文件夹路径", ""),
            kwargs.get("音频编号", 0),
            kwargs.get("索引模式", "递增"),
            AUDIO_EXTENSIONS,
            self.__class__._counters,
            kwargs.get("unique_id"),
            "audio",
            "无音频文件",
        )
        info = probe_media(path, FFPROBE)
        if not info.get("has_audio"):
            raise MediaLoaderError(f"文件没有可解码音频流: {name}")
        start = max(0.0, float(kwargs.get("起始位置(秒)", 0.0)))
        duration = max(0.0, float(kwargs.get("读取时长(秒)", 0.0)))
        decode_duration = duration if duration > 0 else max(0.0, float(info.get("duration") or 0.0) - start)
        audio = _extract_audio(
            path,
            int(info.get("audio_sample_rate") or 44100),
            int(info.get("audio_channels") or 2),
            start,
            duration,
            decode_duration,
        )
        waveform = audio["waveform"]
        channels = int(waveform.shape[1]) if waveform.ndim == 3 else 1
        sample_rate = int(audio["sample_rate"])
        ui = {"actual_index": [index], "batch_mode": [batch_mode]}
        try:
            preview = _audio_preview(path, relative, force_proxy=batch_mode)
            ui["audio_preview"] = [preview]
        except Exception as exc:
            preview_error = f"预览生成失败，但实际音频输出已完成: {exc}"
            print(f"[B站-此生已陷] [WARN] {name}: {preview_error}")
            ui["preview_error"] = [preview_error]
        return {"ui": ui, "result": (audio, float(sample_rate), channels)}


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
