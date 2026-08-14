import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("csyx_media_core", ROOT / "media_core.py")
media = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = media
SPEC.loader.exec_module(media)


class SortingAndPathTests(unittest.TestCase):
    def test_natural_sort(self):
        self.assertEqual(media.natural_sorted(["10.mp4", "2.mp4", "1.mp4"]), ["1.mp4", "2.mp4", "10.mp4"])

    def test_recursive_files_use_relative_forward_slashes(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "中文 子目录"))
            Path(root, "10.mp4").write_bytes(b"x")
            Path(root, "2.mp4").write_bytes(b"x")
            Path(root, "中文 子目录", "1.mp4").write_bytes(b"x")
            self.assertEqual(
                media.recursive_media_files(root, {".mp4"}),
                ["2.mp4", "10.mp4", "中文 子目录/1.mp4"],
            )

    def test_resolve_under_root_blocks_escape(self):
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as outside:
            Path(root, "ok.mp4").write_bytes(b"x")
            Path(outside, "secret.mp4").write_bytes(b"x")
            self.assertEqual(media.resolve_under_root(root, "ok.mp4"), os.path.realpath(os.path.join(root, "ok.mp4")))
            with self.assertRaises(media.MediaLoaderError):
                media.resolve_under_root(root, os.path.join("..", Path(outside).name, "secret.mp4"))

    def test_batch_directory_is_restricted_to_input_root(self):
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as outside:
            os.makedirs(os.path.join(root, "batch"))
            self.assertEqual(
                media.resolve_directory_under_root(root, "batch"),
                os.path.realpath(os.path.join(root, "batch")),
            )
            with self.assertRaises(media.MediaLoaderError):
                media.resolve_directory_under_root(root, outside)
            with self.assertRaises(media.MediaLoaderError):
                media.resolve_directory_under_root(root, "../escape")

    def test_current_input_absolute_directory_is_accepted(self):
        with tempfile.TemporaryDirectory() as root:
            batch = os.path.join(root, "batch")
            os.makedirs(batch)
            self.assertEqual(
                media.resolve_directory_under_root(root, batch),
                os.path.realpath(batch),
            )

    def test_foreign_linux_input_path_is_remapped(self):
        with tempfile.TemporaryDirectory() as root:
            batch = os.path.join(root, "images", "batch")
            os.makedirs(batch)
            self.assertEqual(
                media.resolve_directory_under_root(root, "/root/ComfyUI/input/images/batch"),
                os.path.realpath(batch),
            )

    def test_foreign_windows_input_path_is_remapped(self):
        with tempfile.TemporaryDirectory() as root:
            batch = os.path.join(root, "images", "batch")
            os.makedirs(batch)
            self.assertEqual(
                media.resolve_directory_under_root(root, r"D:\\ComfyUI\\input\\images\\batch"),
                os.path.realpath(batch),
            )

    def test_absolute_directory_outside_input_is_rejected(self):
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as outside:
            with self.assertRaises(media.MediaLoaderError):
                media.resolve_directory_under_root(root, outside)


class TimelineAndMemoryTests(unittest.TestCase):
    INFO = {"width": 1920, "height": 1080, "fps": 30.0, "total_frames": 300, "duration": 10.0}

    def test_output_dimensions_preserve_aspect(self):
        self.assertEqual(media.calculate_output_dimensions(1920, 1080, 1280, 0), (1280, 720))
        self.assertEqual(media.calculate_output_dimensions(1920, 1080, 0, 540), (960, 540))
        self.assertEqual(media.calculate_output_dimensions(1920, 1080, 0, 0), (1920, 1080))

    def test_interval_reduces_count_and_fps(self):
        self.assertEqual(media.estimate_output_frames(self.INFO, 0, 0, 2, 0), 150)
        self.assertEqual(media.effective_fps(30, 0, 2), 15)

    def test_frame_cap_is_final_output_count(self):
        self.assertEqual(media.estimate_output_frames(self.INFO, 0, 0, 2, 100), 100)

    def test_start_and_force_rate(self):
        self.assertEqual(media.estimate_output_frames(self.INFO, 30, 15, 1, 0), 135)

    def test_memory_budget_reserves_system_memory(self):
        budget, detected, fallback = media.memory_budget(16 * media.GiB)
        self.assertEqual(detected, 16 * media.GiB)
        self.assertFalse(fallback)
        self.assertAlmostEqual(budget / media.GiB, 11.2, places=1)

    def test_small_cloud_instance_keeps_a_working_budget(self):
        budget, detected, fallback = media.memory_budget(1 * media.GiB)
        self.assertEqual(detected, 1 * media.GiB)
        self.assertFalse(fallback)
        self.assertEqual(budget, 512 * media.MiB)

    def test_cgroup_limit_wins_over_host_memory(self):
        values = {
            "/cgroup/memory.max": 2 * media.GiB,
            "/cgroup/memory.current": 768 * media.MiB,
        }
        with mock.patch.object(media, "_cgroup_memory_pairs", return_value=[("/cgroup/memory.max", "/cgroup/memory.current")]), mock.patch.object(
            media, "_read_memory_value", side_effect=lambda path: values.get(path),
        ):
            self.assertEqual(media.cgroup_available_memory_bytes(), 1280 * media.MiB)

    def test_exhausted_cgroup_is_not_mistaken_for_unlimited_memory(self):
        with mock.patch.object(media, "_cgroup_memory_pairs", return_value=[("limit", "usage")]), mock.patch.object(
            media, "_read_memory_value", side_effect=[media.GiB, media.GiB],
        ):
            self.assertEqual(media.cgroup_available_memory_bytes(), 0)

    def test_large_tensor_is_rejected_without_allocation(self):
        with self.assertRaises(media.MemoryBudgetError):
            media.ensure_memory_safe(1920, 1080, 1800, 1, available=8 * media.GiB)

    def test_large_audio_is_rejected_without_allocation(self):
        with self.assertRaises(media.MemoryBudgetError):
            media.ensure_audio_memory_safe(192000, 8, 36000, available=8 * media.GiB)
        plan = media.ensure_audio_memory_safe(48000, 2, 60, available=8 * media.GiB)
        self.assertGreater(plan["peak_bytes"], plan["pcm_bytes"])

    def test_adaptive_preview_rejects_high_load_source(self):
        playable = {
            "width": 1920, "height": 1080, "bit_rate": 8_000_000,
            "format_name": "mov,mp4,m4a,3gp,3g2,mj2", "vcodec": "h264",
            "pix_fmt": "yuv420p", "acodec": "aac",
        }
        self.assertTrue(media.browser_can_play_video(playable))
        self.assertFalse(media.browser_can_play_video({**playable, "width": 3840, "height": 2160}))
        self.assertFalse(media.browser_can_play_video({**playable, "bit_rate": 20_000_000}))
        self.assertFalse(media.browser_can_play_video({**playable, "pix_fmt": "yuv420p10le"}))


class IndexTests(unittest.TestCase):
    def test_counter_resets_when_folder_or_file_list_changes(self):
        counters = {}
        files = ["1.mp4", "2.mp4"]
        self.assertEqual(media.counter_index(counters, 7, "video", 0, "递增", files, "C:/a"), 0)
        self.assertEqual(media.counter_index(counters, 7, "video", 0, "递增", files, "C:/a"), 1)
        self.assertEqual(media.counter_index(counters, 7, "video", 0, "递增", files, "C:/b"), 0)
        self.assertEqual(media.counter_index(counters, 7, "video", 0, "递增", files, "C:/a"), 0)
        self.assertEqual(media.counter_index(counters, 7, "video", 0, "递增", files + ["3.mp4"], "C:/a"), 0)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is not installed")
class FFmpegIntegrationTests(unittest.TestCase):
    def test_probe_and_video_proxy(self):
        with tempfile.TemporaryDirectory() as root:
            source = os.path.join(root, "测试 video.mp4")
            subprocess.run(
                [
                    shutil.which("ffmpeg"), "-y", "-v", "error",
                    "-f", "lavfi", "-i", "testsrc2=size=96x64:rate=12:duration=1",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", source,
                ],
                check=True,
            )
            info = media.probe_media(source, shutil.which("ffprobe"))
            self.assertEqual((info["width"], info["height"]), (96, 64))
            self.assertTrue(info["has_audio"])
            cache = media.PreviewCache(os.path.join(root, "cache"), shutil.which("ffmpeg"), max_bytes=16 * media.MiB)
            proxy_name = cache.video_proxy(source, info)
            proxy = os.path.join(root, "cache", proxy_name)
            self.assertTrue(os.path.isfile(proxy))
            proxy_info = media.probe_media(proxy, shutil.which("ffprobe"))
            self.assertEqual(proxy_info["vcodec"], "h264")

    def test_image_proxy_for_non_browser_format(self):
        with tempfile.TemporaryDirectory() as root:
            source = os.path.join(root, "测试.tiff")
            Image.new("RGB", (80, 40), (20, 40, 60)).save(source)
            cache = media.PreviewCache(os.path.join(root, "cache"), shutil.which("ffmpeg"), max_bytes=16 * media.MiB)
            proxy_name = cache.image_proxy(source)
            proxy = os.path.join(root, "cache", proxy_name)
            self.assertTrue(os.path.isfile(proxy))
            with Image.open(proxy) as preview:
                self.assertEqual(preview.size, (80, 40))

    def test_audio_proxy_for_non_browser_format(self):
        with tempfile.TemporaryDirectory() as root:
            source = os.path.join(root, "tone.ac3")
            subprocess.run(
                [
                    shutil.which("ffmpeg"), "-y", "-v", "error",
                    "-f", "lavfi", "-i", "sine=frequency=220:duration=0.4",
                    "-c:a", "ac3", source,
                ],
                check=True,
            )
            cache = media.PreviewCache(os.path.join(root, "cache"), shutil.which("ffmpeg"), max_bytes=16 * media.MiB)
            proxy_name = cache.audio_proxy(source)
            proxy = os.path.join(root, "cache", proxy_name)
            self.assertTrue(os.path.isfile(proxy))
            info = media.probe_media(proxy, shutil.which("ffprobe"))
            self.assertTrue(info["has_audio"])


if __name__ == "__main__":
    unittest.main()
