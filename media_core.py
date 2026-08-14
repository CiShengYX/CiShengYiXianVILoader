from __future__ import annotations

import ctypes
import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Iterable


VIDEO_EXTENSIONS = {
    ".mp4", ".avi", ".mov", ".mkv", ".wmv", ".flv", ".webm", ".m4v", ".mpg", ".mpeg", ".3gp",
    ".ogv", ".ogx", ".ts", ".m2ts", ".m2t", ".vob", ".divx", ".xvid", ".rm", ".rmvb", ".asf",
    ".f4v", ".mts", ".mxf", ".mjpeg", ".mjpg", ".dat", ".vro", ".dav", ".mod", ".tod", ".m2p",
    ".m2v", ".mp2", ".mpv", ".mpe", ".m1v", ".264", ".265", ".h264", ".hevc", ".yuv", ".nut",
}
IMAGE_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".tif", ".gif", ".ico", ".jfif", ".ppm", ".pgm",
    ".avif", ".heic", ".heif",
}
AUDIO_EXTENSIONS = {
    ".mp3", ".wav", ".flac", ".ogg", ".aac", ".m4a", ".wma", ".opus", ".aiff", ".aif", ".wv",
    ".ape", ".au", ".ra", ".mp2", ".ac3", ".dts", ".amr",
}

GiB = 1024 ** 3
MiB = 1024 ** 2


class MediaLoaderError(RuntimeError):
    pass


class MemoryBudgetError(MediaLoaderError):
    pass


_PROBE_CACHE: OrderedDict[tuple, dict] = OrderedDict()
_PROBE_CACHE_LOCK = threading.Lock()
_PROBE_CACHE_LIMIT = 256
_COUNTER_LOCK = threading.RLock()
_COUNTER_LIMIT = 4096


def natural_key(value: str):
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", value)]


def natural_sorted(values: Iterable[str]) -> list[str]:
    return sorted(values, key=natural_key)


def recursive_media_files(root: str, extensions: set[str]) -> list[str]:
    root = os.path.realpath(root)
    if not os.path.isdir(root):
        return []
    result: list[str] = []
    for current, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [name for name in dirs if not os.path.islink(os.path.join(current, name))]
        for name in files:
            if Path(name).suffix.lower() not in extensions:
                continue
            candidate = os.path.realpath(os.path.join(current, name))
            try:
                if os.path.commonpath((root, candidate)) != root or not os.path.isfile(candidate):
                    continue
            except ValueError:
                continue
            rel = os.path.relpath(candidate, root)
            result.append(rel.replace(os.sep, "/"))
    return natural_sorted(result)


def direct_media_files(root: str, extensions: set[str]) -> list[str]:
    if not os.path.isdir(root):
        return []
    return natural_sorted(
        name for name in os.listdir(root)
        if os.path.isfile(os.path.join(root, name)) and Path(name).suffix.lower() in extensions
    )


def resolve_under_root(root: str, relative_name: str) -> str:
    if not isinstance(relative_name, str) or not relative_name.strip():
        raise MediaLoaderError("文件名为空")
    if os.path.isabs(relative_name):
        raise MediaLoaderError("不允许使用绝对文件名")
    root_real = os.path.realpath(root)
    candidate = os.path.realpath(os.path.join(root_real, relative_name.replace("/", os.sep)))
    try:
        inside = os.path.commonpath((root_real, candidate)) == root_real
    except ValueError:
        inside = False
    if not inside:
        raise MediaLoaderError("文件路径超出允许目录")
    if not os.path.isfile(candidate):
        raise MediaLoaderError(f"文件不存在: {relative_name}")
    return candidate


def resolve_directory_under_root(root: str, relative_folder: str) -> str:
    if not isinstance(relative_folder, str) or not relative_folder.strip():
        raise MediaLoaderError("文件夹为空")
    value = relative_folder.strip().strip('"').strip("'").replace("\\", "/")
    root_real = os.path.realpath(root)

    # Workflows are frequently moved between Windows, Linux and cloud ComfyUI
    # instances. Accept an absolute path only when it refers to an input folder,
    # then remap the portion after `input` onto this instance's input root.
    # This keeps saved workflows portable without permitting arbitrary host reads.
    windows_absolute = bool(re.match(r"^[A-Za-z]:/", value)) or value.startswith("//")
    native_absolute = os.path.isabs(value)
    if native_absolute:
        absolute_candidate = os.path.realpath(value.replace("/", os.sep))
        try:
            already_inside = os.path.commonpath((root_real, absolute_candidate)) == root_real
        except ValueError:
            already_inside = False
        if already_inside:
            candidate = absolute_candidate
        else:
            parts = [part for part in value.split("/") if part]
            input_positions = [index for index, part in enumerate(parts) if part.casefold() == "input"]
            if not input_positions:
                raise MediaLoaderError("批量文件夹必须位于 ComfyUI input 目录内")
            portable_parts = parts[input_positions[-1] + 1:]
            candidate = os.path.realpath(os.path.join(root_real, *portable_parts))
    elif windows_absolute:
        parts = [part for part in value.split("/") if part]
        input_positions = [index for index, part in enumerate(parts) if part.casefold() == "input"]
        if not input_positions:
            raise MediaLoaderError("批量文件夹必须位于 ComfyUI input 目录内")
        portable_parts = parts[input_positions[-1] + 1:]
        candidate = os.path.realpath(os.path.join(root_real, *portable_parts))
    else:
        parts = [part for part in value.split("/") if part not in ("", ".")]
        input_positions = [index for index, part in enumerate(parts) if part.casefold() == "input"]
        if input_positions:
            parts = parts[input_positions[-1] + 1:]
        candidate = os.path.realpath(os.path.join(root_real, *parts))

    try:
        inside = os.path.commonpath((root_real, candidate)) == root_real
    except ValueError:
        inside = False
    if not inside or not os.path.isdir(candidate):
        raise MediaLoaderError("批量文件夹不存在或超出 ComfyUI input 目录")
    return candidate


def resolve_direct_child(folder: str, name: str) -> str:
    folder_real = os.path.realpath(folder)
    if not os.path.isdir(folder_real):
        raise MediaLoaderError(f"文件夹不存在: {folder}")
    if os.path.basename(name) != name:
        raise MediaLoaderError("批量文件名不是所选文件夹的直接子文件")
    candidate = os.path.realpath(os.path.join(folder_real, name))
    try:
        inside = os.path.commonpath((folder_real, candidate)) == folder_real
    except ValueError:
        inside = False
    if not inside or not os.path.isfile(candidate):
        raise MediaLoaderError(f"批量文件不存在或路径越界: {name}")
    return candidate


def _runtime_root(module_file: str) -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(module_file))))


def find_binary(name: str, module_file: str) -> str:
    root = _runtime_root(module_file)
    executable = name + ".exe" if sys.platform == "win32" else name
    candidates = (
        os.path.join(root, executable),
        os.path.join(root, "bin", executable),
        os.path.join(root, "ffmpeg", executable),
    )
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return shutil.which(name) or name


def subprocess_options() -> dict:
    options: dict = {}
    if sys.platform == "win32":
        options["creationflags"] = subprocess.CREATE_NO_WINDOW
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        options["startupinfo"] = startup
    return options


def run_command(command: list[str], timeout: float = 60.0) -> tuple[bytes, bytes, int]:
    try:
        completed = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            **subprocess_options(),
        )
        return completed.stdout, completed.stderr, completed.returncode
    except subprocess.TimeoutExpired as exc:
        return exc.stdout or b"", exc.stderr or b"", -2
    except Exception as exc:
        return b"", str(exc).encode("utf-8", errors="replace"), -1


def _ratio(value, default=0.0) -> float:
    if value is None:
        return default
    text = str(value)
    try:
        if "/" in text:
            numerator, denominator = text.split("/", 1)
            denominator_f = float(denominator)
            return float(numerator) / denominator_f if denominator_f else default
        return float(text)
    except (TypeError, ValueError, ZeroDivisionError):
        return default


def probe_media(path: str, ffprobe: str) -> dict:
    try:
        stat = os.stat(path)
        cache_key = (os.path.realpath(path), stat.st_size, stat.st_mtime_ns, ffprobe)
    except OSError:
        cache_key = None
    if cache_key is not None:
        with _PROBE_CACHE_LOCK:
            cached = _PROBE_CACHE.get(cache_key)
            if cached is not None:
                _PROBE_CACHE.move_to_end(cache_key)
                return dict(cached)
    stdout, stderr, return_code = run_command(
        [
            ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path,
        ],
        timeout=45,
    )
    if return_code != 0 or not stdout:
        detail = stderr.decode("utf-8", errors="replace")[-2000:]
        raise MediaLoaderError(f"媒体探测失败: {detail or 'ffprobe 没有返回信息'}")
    try:
        payload = json.loads(stdout.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        raise MediaLoaderError(f"媒体探测结果无效: {exc}") from exc

    streams = payload.get("streams") or []
    fmt = payload.get("format") or {}
    video = next((item for item in streams if item.get("codec_type") == "video"), None)
    audio = next((item for item in streams if item.get("codec_type") == "audio"), None)
    duration = _ratio(fmt.get("duration"), 0.0)
    if duration <= 0 and video:
        duration = _ratio(video.get("duration"), 0.0)
    fps = 0.0
    if video:
        fps = _ratio(video.get("avg_frame_rate"), 0.0) or _ratio(video.get("r_frame_rate"), 0.0)
    if fps <= 0:
        fps = 24.0
    total_frames = 0
    if video:
        try:
            total_frames = int(video.get("nb_frames") or 0)
        except (TypeError, ValueError):
            total_frames = 0
    if total_frames <= 0 and duration > 0:
        total_frames = max(1, int(round(duration * fps)))
    bit_rate = int(_ratio(fmt.get("bit_rate"), 0.0))
    if bit_rate <= 0 and duration > 0:
        try:
            bit_rate = int(os.path.getsize(path) * 8 / duration)
        except OSError:
            bit_rate = 0
    result = {
        "width": int(video.get("width") or 0) if video else 0,
        "height": int(video.get("height") or 0) if video else 0,
        "fps": float(fps),
        "total_frames": int(total_frames),
        "duration": float(duration),
        "vcodec": str(video.get("codec_name") or "").lower() if video else "",
        "pix_fmt": str(video.get("pix_fmt") or "").lower() if video else "",
        "format_name": str(fmt.get("format_name") or "").lower(),
        "bit_rate": bit_rate,
        "has_audio": audio is not None,
        "acodec": str(audio.get("codec_name") or "").lower() if audio else "",
        "audio_sample_rate": int(audio.get("sample_rate") or 44100) if audio else 44100,
        "audio_channels": int(audio.get("channels") or 2) if audio else 2,
    }
    if cache_key is not None:
        with _PROBE_CACHE_LOCK:
            _PROBE_CACHE[cache_key] = dict(result)
            _PROBE_CACHE.move_to_end(cache_key)
            while len(_PROBE_CACHE) > _PROBE_CACHE_LIMIT:
                _PROBE_CACHE.popitem(last=False)
    return result


def calculate_output_dimensions(source_width: int, source_height: int, target_width: int, target_height: int) -> tuple[int, int]:
    if source_width <= 0 or source_height <= 0:
        raise MediaLoaderError("源媒体分辨率无效")
    target_width = max(0, int(target_width))
    target_height = max(0, int(target_height))
    if target_width and target_height:
        return target_width, target_height
    if target_width:
        return target_width, max(1, int(round(source_height * target_width / source_width)))
    if target_height:
        return max(1, int(round(source_width * target_height / source_height))), target_height
    return source_width, source_height


def effective_fps(source_fps: float, forced_fps: float, interval: int) -> float:
    base = forced_fps if forced_fps > 0 else source_fps
    return max(base, 0.001) / max(1, int(interval))


def estimate_output_frames(
    info: dict,
    start_frame: int,
    forced_fps: float,
    interval: int,
    frame_cap: int,
) -> int:
    source_fps = max(float(info.get("fps") or 0.0), 0.001)
    total = int(info.get("total_frames") or 0)
    duration = float(info.get("duration") or 0.0)
    if total > 0:
        remaining_seconds = max(0.0, (total - max(0, start_frame)) / source_fps)
    elif duration > 0:
        remaining_seconds = max(0.0, duration - max(0, start_frame) / source_fps)
    elif frame_cap > 0:
        return frame_cap
    else:
        return 0
    base_fps = forced_fps if forced_fps > 0 else source_fps
    count = max(0, int(math.ceil(remaining_seconds * base_fps / max(1, interval))))
    if frame_cap > 0:
        count = min(count, frame_cap)
    return count


def available_memory_bytes() -> int | None:
    candidates: list[int] = []
    try:
        import psutil  # type: ignore
        candidates.append(int(psutil.virtual_memory().available))
    except Exception:
        pass
    if sys.platform == "win32":
        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        status = MemoryStatus()
        status.dwLength = ctypes.sizeof(status)
        try:
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                candidates.append(int(status.ullAvailPhys))
        except Exception:
            pass
    if os.path.isfile("/proc/meminfo"):
        try:
            with open("/proc/meminfo", "r", encoding="ascii") as handle:
                for line in handle:
                    if line.startswith("MemAvailable:"):
                        candidates.append(int(line.split()[1]) * 1024)
                        break
        except (OSError, ValueError, IndexError):
            pass
    container_available = cgroup_available_memory_bytes()
    if container_available is not None:
        candidates.append(container_available)
    valid = [value for value in candidates if value >= 0]
    return min(valid) if valid else None


def _read_memory_value(path: str) -> int | None:
    try:
        value = Path(path).read_text(encoding="ascii").strip()
        if not value or value == "max":
            return None
        numeric = int(value)
        # cgroup v1 uses very large sentinels to mean "unlimited".
        return numeric if 0 <= numeric < (1 << 60) else None
    except (OSError, ValueError):
        return None


def _cgroup_memory_pairs() -> list[tuple[str, str]]:
    pairs = [
        ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory.current"),
        ("/sys/fs/cgroup/memory/memory.limit_in_bytes", "/sys/fs/cgroup/memory/memory.usage_in_bytes"),
    ]
    try:
        for line in Path("/proc/self/cgroup").read_text(encoding="ascii").splitlines():
            hierarchy, controllers, relative = line.split(":", 2)
            relative = relative.lstrip("/")
            if hierarchy == "0" and not controllers:
                base = os.path.join("/sys/fs/cgroup", relative)
                pairs.append((os.path.join(base, "memory.max"), os.path.join(base, "memory.current")))
            elif "memory" in controllers.split(","):
                base = os.path.join("/sys/fs/cgroup/memory", relative)
                pairs.append((os.path.join(base, "memory.limit_in_bytes"), os.path.join(base, "memory.usage_in_bytes")))
    except (OSError, ValueError):
        pass
    return list(dict.fromkeys(pairs))


def cgroup_available_memory_bytes() -> int | None:
    available = []
    for limit_path, usage_path in _cgroup_memory_pairs():
        limit = _read_memory_value(limit_path)
        usage = _read_memory_value(usage_path)
        if limit is None or usage is None:
            continue
        available.append(max(0, limit - usage))
    return min(available) if available else None


def memory_budget(available: int | None = None) -> tuple[int, int | None, bool]:
    detected = available if available is not None else available_memory_bytes()
    if detected is None:
        return 2 * GiB, None, True
    minimum_working_budget = min(256 * MiB, detected)
    desired_reserve = max(512 * MiB, int(detected * 0.30))
    reserve = min(desired_reserve, max(0, detected - minimum_working_budget))
    return max(0, detected - reserve), detected, False


def format_bytes(value: int | float) -> str:
    value = float(max(0, value))
    if value >= GiB:
        return f"{value / GiB:.2f} GiB"
    return f"{value / MiB:.0f} MiB"


def memory_plan(width: int, height: int, frames: int, available: int | None = None) -> dict:
    frame_bytes = max(1, width * height * 3 * 4)
    tensor_bytes = frame_bytes * max(0, frames)
    peak_bytes = int(math.ceil(tensor_bytes * 1.25))
    budget, detected, fallback = memory_budget(available)
    max_frames = max(0, int(budget / (frame_bytes * 1.25))) if budget else 0
    return {
        "frame_bytes": frame_bytes,
        "tensor_bytes": tensor_bytes,
        "peak_bytes": peak_bytes,
        "budget_bytes": budget,
        "available_bytes": detected,
        "fallback": fallback,
        "max_frames": max_frames,
        "allowed": budget >= 256 * MiB and frames > 0 and peak_bytes <= budget,
    }


def ensure_memory_safe(width: int, height: int, frames: int, interval: int, available: int | None = None) -> dict:
    plan = memory_plan(width, height, frames, available)
    if plan["allowed"]:
        return plan
    max_frames = plan["max_frames"]
    ratio = math.sqrt(max(plan["budget_bytes"], 1) / max(plan["peak_bytes"], 1))
    suggested_width = max(64, int(width * min(1.0, ratio)) // 2 * 2)
    suggested_height = max(64, int(height * min(1.0, ratio)) // 2 * 2)
    suggested_interval = max(interval + 1, int(math.ceil(frames / max(1, max_frames))) * max(1, interval))
    available_text = format_bytes(plan["available_bytes"]) if plan["available_bytes"] is not None else "检测失败"
    fallback_note = "（内存检测失败，使用 2 GiB 保守预算）" if plan["fallback"] else ""
    raise MemoryBudgetError(
        "预计媒体加载峰值为 " + format_bytes(plan["peak_bytes"]) +
        f"，当前可用内存 {available_text}，媒体安全预算 {format_bytes(plan['budget_bytes'])}{fallback_note}。"
        f"建议将帧数读取上限设为不超过 {max_frames}，或把间隔提高到约 {suggested_interval}，"
        f"或把尺寸降至约 {suggested_width}x{suggested_height}。节点没有自动改变实际输出。"
    )


def ensure_audio_memory_safe(
    sample_rate: int,
    channels: int,
    duration: float,
    available: int | None = None,
) -> dict:
    sample_rate = max(1, int(sample_rate))
    channels = max(1, int(channels))
    duration = max(0.0, float(duration))
    pcm_bytes = int(math.ceil(sample_rate * channels * duration * 4))
    # FFmpeg stdout, NumPy copy and Torch tensor may coexist briefly.
    peak_bytes = int(math.ceil(pcm_bytes * 3.25 + 1024 * 1024))
    budget, detected, fallback = memory_budget(available)
    if duration > 0 and peak_bytes <= budget:
        return {
            "pcm_bytes": pcm_bytes,
            "peak_bytes": peak_bytes,
            "budget_bytes": budget,
            "available_bytes": detected,
            "fallback": fallback,
        }
    max_seconds = max(0.0, (budget - 1024 * 1024) / (sample_rate * channels * 4 * 3.25))
    raise MemoryBudgetError(
        f"预计音频解码峰值为 {format_bytes(peak_bytes)}，超过安全预算 {format_bytes(budget)}。"
        f"请把读取时长限制在约 {max_seconds:.1f} 秒以内。"
    )


def browser_can_play_video(info: dict) -> bool:
    width = int(info.get("width") or 0)
    height = int(info.get("height") or 0)
    bit_rate = int(info.get("bit_rate") or 0)
    if width > 1920 or height > 1080 or bit_rate > 12_000_000:
        return False
    fmt = str(info.get("format_name") or "")
    video = str(info.get("vcodec") or "")
    audio = str(info.get("acodec") or "")
    pixel_format = str(info.get("pix_fmt") or "")
    mp4_ok = "mp4" in fmt and video == "h264" and pixel_format in ("", "yuv420p", "yuvj420p", "nv12") and audio in ("", "aac", "mp3")
    webm_ok = "webm" in fmt and video in ("vp8", "vp9") and audio in ("", "opus", "vorbis")
    return mp4_ok or webm_ok


def fit_preview_dimensions(width: int, height: int, max_width: int = 1280, max_height: int = 720) -> tuple[int, int]:
    if width <= 0 or height <= 0:
        return 640, 360
    scale = min(1.0, max_width / width, max_height / height)
    out_width = max(2, int(round(width * scale)))
    out_height = max(2, int(round(height * scale)))
    out_width -= out_width % 2
    out_height -= out_height % 2
    return max(2, out_width), max(2, out_height)


class PreviewCache:
    def __init__(self, root: str, ffmpeg: str, max_bytes: int = 256 * MiB):
        self.root = root
        self.ffmpeg = ffmpeg
        self.max_bytes = max_bytes
        self._guard = threading.Lock()
        self._locks: OrderedDict[str, threading.Lock] = OrderedDict()
        self._encode_slots = threading.Semaphore(2)
        self._last_cleanup = 0.0
        os.makedirs(self.root, exist_ok=True)
        self.cleanup(force=True)

    def _run_encode(self, command: list[str], timeout: float):
        with self._encode_slots:
            return run_command(command, timeout=timeout)

    def _key(self, path: str, profile: str) -> str:
        stat = os.stat(path)
        value = f"{os.path.realpath(path)}\0{stat.st_size}\0{stat.st_mtime_ns}\0{profile}"
        return hashlib.sha256(value.encode("utf-8", errors="surrogatepass")).hexdigest()

    def _lock_for(self, key: str) -> threading.Lock:
        with self._guard:
            lock = self._locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._locks[key] = lock
            else:
                self._locks.move_to_end(key)
            if len(self._locks) > 4096:
                for old_key, old_lock in list(self._locks.items()):
                    if len(self._locks) <= 3072:
                        break
                    if old_key != key and not old_lock.locked():
                        self._locks.pop(old_key, None)
            return lock

    def cleanup(self, force: bool = False):
        now = time.time()
        with self._guard:
            if not force and now - self._last_cleanup < 300:
                return
            self._last_cleanup = now
        entries = []
        try:
            for item in os.scandir(self.root):
                if not item.is_file():
                    continue
                stat = item.stat()
                if ".part." in item.name:
                    if now - stat.st_mtime > 3600:
                        try:
                            os.remove(item.path)
                        except OSError:
                            pass
                    continue
                entries.append((stat.st_mtime, stat.st_size, item.path))
        except OSError:
            return
        total = sum(item[1] for item in entries)
        for modified, size, path in sorted(entries):
            if total <= self.max_bytes and now - modified <= 7 * 24 * 3600:
                continue
            try:
                os.remove(path)
                total -= size
            except OSError:
                pass

    def video_proxy(self, path: str, info: dict) -> str:
        width, height = fit_preview_dimensions(int(info.get("width") or 0), int(info.get("height") or 0))
        fps = min(30.0, max(1.0, float(info.get("fps") or 24.0)))
        profile = f"video-{width}x{height}-{fps:.3f}-h264-aac-v1"
        key = self._key(path, profile)
        name = f"video_{key}.mp4"
        output = os.path.join(self.root, name)
        lock = self._lock_for(key)
        with lock:
            if os.path.isfile(output) and os.path.getsize(output) > 1024:
                os.utime(output, None)
                return name
            temp_name = output + f".part.{uuid.uuid4().hex}.mp4"
            command = [
                self.ffmpeg, "-y", "-v", "error", "-i", path,
                "-vf", f"scale={width}:{height},fps={fps:.6f}",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "29",
                "-movflags", "+faststart",
            ]
            if info.get("has_audio"):
                command += ["-c:a", "aac", "-b:a", "96k", "-ac", "2"]
            else:
                command += ["-an"]
            command.append(temp_name)
            _, stderr, code = self._run_encode(command, timeout=600)
            if code != 0 or not os.path.isfile(temp_name) or os.path.getsize(temp_name) <= 1024:
                try:
                    os.remove(temp_name)
                except OSError:
                    pass
                detail = stderr.decode("utf-8", errors="replace")[-2000:]
                raise MediaLoaderError(f"轻量视频预览生成失败: {detail or 'FFmpeg 未生成有效文件'}")
            os.replace(temp_name, output)
        self.cleanup()
        return name

    def audio_proxy(self, path: str) -> str:
        key = self._key(path, "audio-mp3-128k-v1")
        name = f"audio_{key}.mp3"
        output = os.path.join(self.root, name)
        lock = self._lock_for(key)
        with lock:
            if os.path.isfile(output) and os.path.getsize(output) > 256:
                os.utime(output, None)
                return name
            temp_name = output + f".part.{uuid.uuid4().hex}.mp3"
            command = [self.ffmpeg, "-y", "-v", "error", "-i", path, "-vn", "-c:a", "libmp3lame", "-b:a", "128k", temp_name]
            _, stderr, code = self._run_encode(command, timeout=300)
            if code != 0 or not os.path.isfile(temp_name) or os.path.getsize(temp_name) <= 256:
                try:
                    os.remove(temp_name)
                except OSError:
                    pass
                detail = stderr.decode("utf-8", errors="replace")[-2000:]
                raise MediaLoaderError(f"轻量音频预览生成失败: {detail or 'FFmpeg 未生成有效文件'}")
            os.replace(temp_name, output)
        self.cleanup()
        return name

    def image_proxy(self, path: str) -> str:
        try:
            from PIL import features
            use_webp = bool(features.check("webp"))
        except Exception:
            use_webp = False
        extension = "webp" if use_webp else "jpg"
        key = self._key(path, f"image-{extension}-1600-v1")
        name = f"image_{key}.{extension}"
        output = os.path.join(self.root, name)
        lock = self._lock_for(key)
        with lock:
            if os.path.isfile(output) and os.path.getsize(output) > 0:
                try:
                    from PIL import Image
                    with Image.open(output) as cached:
                        cached.verify()
                    os.utime(output, None)
                    return name
                except Exception:
                    try:
                        os.remove(output)
                    except OSError:
                        pass
            temp_name = output + f".part.{uuid.uuid4().hex}.{extension}"
            try:
                from PIL import Image, ImageOps
                with Image.open(path) as source:
                    source.seek(0)
                    ensure_memory_safe(int(source.width), int(source.height), 1, 1)
                    image = ImageOps.exif_transpose(source).convert("RGB")
                    resampling = getattr(Image, "Resampling", Image)
                    image.thumbnail((1600, 1600), resampling.LANCZOS)
                    if use_webp:
                        image.save(temp_name, format="WEBP", quality=82, method=4)
                    else:
                        image.save(temp_name, format="JPEG", quality=85, optimize=True)
                if not os.path.isfile(temp_name) or os.path.getsize(temp_name) <= 0:
                    raise MediaLoaderError("图片预览编码没有生成有效文件")
                with Image.open(temp_name) as encoded:
                    encoded.verify()
                os.replace(temp_name, output)
            except Exception as exc:
                try:
                    os.remove(temp_name)
                except OSError:
                    pass
                if isinstance(exc, MediaLoaderError):
                    raise
                raise MediaLoaderError(f"轻量图片预览生成失败: {exc}") from exc
        self.cleanup()
        return name


def counter_index(
    counters: dict,
    unique_id,
    suffix: str,
    requested_index: int,
    mode: str,
    files: list[str],
    folder: str,
) -> int:
    if not files:
        raise MediaLoaderError("批量文件列表为空")
    fingerprint = hashlib.sha1("\0".join(files).encode("utf-8", errors="surrogatepass")).hexdigest()[:12]
    key = (str(unique_id), suffix, os.path.normcase(os.path.realpath(folder)), mode, fingerprint)
    with _COUNTER_LOCK:
        for old_key in [item for item in counters if item[:2] == (str(unique_id), suffix) and item != key]:
            counters.pop(old_key, None)
        if len(counters) > _COUNTER_LIMIT:
            for old_key in list(counters)[:len(counters) - _COUNTER_LIMIT]:
                counters.pop(old_key, None)
        total = len(files)
        requested_index = max(0, int(requested_index))
        if mode == "固定":
            for old_key in [item for item in counters if item[:2] == (str(unique_id), suffix)]:
                counters.pop(old_key, None)
            return min(requested_index, total - 1)
        if mode == "随机":
            value = random.randint(0, total - 1)
            counters[key] = value
            return value
        if key not in counters:
            counters[key] = min(requested_index, total - 1)
        elif mode == "递减":
            counters[key] -= 1
        else:
            counters[key] += 1
        return counters[key] % total
