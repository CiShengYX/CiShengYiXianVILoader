import importlib
import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock
from pathlib import Path

import numpy as np
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
PARENT = ROOT.parent


class FakeTensor:
    def __init__(self, data):
        self.data = np.asarray(data)

    @property
    def shape(self):
        return self.data.shape

    @property
    def ndim(self):
        return self.data.ndim

    def __getitem__(self, item):
        return FakeTensor(self.data[item])

    def copy_(self, other):
        source = other.data if isinstance(other, FakeTensor) else np.asarray(other)
        np.copyto(self.data, source)
        return self

    def float(self):
        return FakeTensor(self.data.astype(np.float32, copy=False))

    def div_(self, value):
        self.data /= value
        return self

    def permute(self, *axes):
        return FakeTensor(self.data.transpose(axes))

    def unsqueeze(self, axis):
        return FakeTensor(np.expand_dims(self.data, axis))

    def clone(self):
        return FakeTensor(self.data.copy())


class NodeContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        fake_torch = types.ModuleType("torch")
        fake_torch.Tensor = FakeTensor
        fake_torch.float32 = np.float32
        fake_torch.empty = lambda shape, dtype=None: FakeTensor(np.empty(shape, dtype=np.float32))
        fake_torch.zeros = lambda shape, dtype=None: FakeTensor(np.zeros(shape, dtype=np.float32))
        fake_torch.from_numpy = lambda value: FakeTensor(value)
        fake_folder_paths = types.ModuleType("folder_paths")
        fake_folder_paths.get_input_directory = lambda: cls.temp.name
        fake_folder_paths.get_temp_directory = lambda: cls.temp.name
        cls.routes = {}

        class FakeRoutes:
            def get(self, path):
                def register(handler):
                    cls.routes[path] = handler
                    return handler
                return register

        fake_web = types.SimpleNamespace(
            json_response=lambda payload, status=200: {"payload": payload, "status": status},
        )
        fake_aiohttp = types.ModuleType("aiohttp")
        fake_aiohttp.web = fake_web
        fake_server = types.ModuleType("server")
        fake_server.PromptServer = types.SimpleNamespace(
            instance=types.SimpleNamespace(routes=FakeRoutes(), send_sync=lambda *_args, **_kwargs: None),
        )
        cls.old_torch = sys.modules.get("torch")
        cls.old_folder_paths = sys.modules.get("folder_paths")
        cls.old_aiohttp = sys.modules.get("aiohttp")
        cls.old_server = sys.modules.get("server")
        sys.modules["torch"] = fake_torch
        sys.modules["folder_paths"] = fake_folder_paths
        sys.modules["aiohttp"] = fake_aiohttp
        sys.modules["server"] = fake_server
        sys.path.insert(0, str(PARENT))
        cls.package = importlib.import_module(ROOT.name)

    @classmethod
    def tearDownClass(cls):
        sys.path.remove(str(PARENT))
        if cls.old_torch is None:
            sys.modules.pop("torch", None)
        else:
            sys.modules["torch"] = cls.old_torch
        if cls.old_folder_paths is None:
            sys.modules.pop("folder_paths", None)
        else:
            sys.modules["folder_paths"] = cls.old_folder_paths
        if cls.old_aiohttp is None:
            sys.modules.pop("aiohttp", None)
        else:
            sys.modules["aiohttp"] = cls.old_aiohttp
        if cls.old_server is None:
            sys.modules.pop("server", None)
        else:
            sys.modules["server"] = cls.old_server
        cls.temp.cleanup()

    def test_registered_names_remain_stable(self):
        self.assertEqual(
            list(self.package.NODE_CLASS_MAPPINGS),
            [
                "B站-此生已陷-视频加载节点",
                "B站-此生已陷-图片加载节点",
                "B站-此生已陷-音频加载节点",
            ],
        )

    def test_preview_api_routes_are_registered(self):
        self.assertEqual(
            set(self.routes),
            {
                "/csyx/video_list",
                "/csyx/image_list",
                "/csyx/audio_list",
                "/csyx/video_preview",
                "/csyx/image_preview",
                "/csyx/audio_preview",
            },
        )
        response = asyncio.run(self.routes["/csyx/image_list"](None))
        self.assertEqual(response["status"], 200)
        Image.new("RGB", (13, 9), (4, 5, 6)).save(Path(self.temp.name, "路由 图片.png"))
        request = types.SimpleNamespace(
            rel_url=types.SimpleNamespace(query={"filename": "路由 图片.png"}),
        )
        preview_response = asyncio.run(self.routes["/csyx/image_preview"](request))
        self.assertEqual(preview_response["status"], 200)
        self.assertEqual(preview_response["payload"]["preview"]["width"], 13)
        rejected = asyncio.run(self.routes["/csyx/image_preview"](
            types.SimpleNamespace(rel_url=types.SimpleNamespace(query={"filename": "../private.png"}))
        ))
        self.assertEqual(rejected["status"], 400)
        self.assertEqual(rejected["payload"]["error"], "预览请求无效或生成失败")
        self.assertNotIn("private.png", rejected["payload"]["error"])

    def test_video_output_contract_remains_stable(self):
        node = self.package.VideoLoaderNode
        self.assertEqual(node.RETURN_TYPES, ("IMAGE", "AUDIO", "VHS_VIDEOINFO", "FLOAT", "INT"))
        self.assertEqual(node.RETURN_NAMES, ("图像", "音频", "视频信息", "输出帧率", "帧数"))

    def test_video_widget_order_remains_stable(self):
        required = list(self.package.VideoLoaderNode.INPUT_TYPES()["required"])
        self.assertEqual(
            required,
            ["批量模式", "视频", "文件夹路径", "视频编号", "索引模式", "帧数读取上限", "起始帧", "跳过前X帧", "间隔", "强制帧率", "自定义宽度", "自定义高度"],
        )

    def test_recursive_input_values_are_exposed(self):
        nested = Path(self.temp.name, "子目录")
        nested.mkdir(exist_ok=True)
        Path(nested, "2.mp4").write_bytes(b"x")
        values = self.package.VideoLoaderNode.INPUT_TYPES()["required"]["视频"][0]
        self.assertIn("子目录/2.mp4", values)

    def test_image_node_loads_original_pixels(self):
        source = Path(self.temp.name, "original.png")
        Image.new("RGB", (40, 24), (10, 20, 30)).save(source)
        loaded = self.package.ImageLoaderNode().load_image(**{
            "批量模式": False,
            "图片": source.name,
            "文件夹路径": "",
            "图片编号": 0,
            "索引模式": "固定",
            "unique_id": "test-image",
        })
        self.assertEqual(loaded["result"][0].shape, (1, 24, 40, 3))
        self.assertEqual(loaded["ui"]["batch_mode"], [False])
        self.assertEqual(loaded["ui"]["preview_image"][0]["preview_mode"], "original")

    def test_image_output_survives_preview_failure(self):
        batch = Path(self.temp.name, "preview-failure-images")
        batch.mkdir(exist_ok=True)
        Image.new("RGB", (16, 12), (1, 2, 3)).save(batch / "source.tiff")
        with mock.patch.object(
            self.package.PREVIEW_CACHE,
            "image_proxy",
            side_effect=self.package.MediaLoaderError("模拟代理失败"),
        ):
            loaded = self.package.ImageLoaderNode().load_image(**{
                "批量模式": True,
                "图片": "",
                "文件夹路径": str(batch),
                "图片编号": 0,
                "索引模式": "固定",
                "unique_id": "preview-failure-image",
            })
        self.assertEqual(loaded["result"][0].shape, (1, 12, 16, 3))
        self.assertIn("实际图片输出已完成", loaded["ui"]["preview_error"][0])

    def test_lightweight_image_preview_does_not_change_output_pixels(self):
        source = Path(self.temp.name, "代理与输出分离.tiff")
        Image.new("RGB", (10, 8), (17, 63, 129)).save(source)
        loaded = self.package.ImageLoaderNode().load_image(**{
            "批量模式": False,
            "图片": source.name,
            "文件夹路径": "",
            "图片编号": 0,
            "索引模式": "固定",
            "unique_id": "proxy-separation-image",
        })
        pixel = loaded["result"][0].data[0, 0, 0]
        np.testing.assert_allclose(pixel, np.array([17, 63, 129]) / 255.0, atol=1e-6)
        self.assertEqual(loaded["ui"]["preview_image"][0]["type"], "temp")
        self.assertEqual(loaded["ui"]["preview_image"][0]["preview_mode"], "lightweight")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is not installed")
    def test_streaming_extraction_interval_and_audio_duration(self):
        source = os.path.join(self.temp.name, "extract-test.mp4")
        subprocess.run(
            [
                shutil.which("ffmpeg"), "-y", "-v", "error",
                "-f", "lavfi", "-i", "testsrc2=size=64x48:rate=12:duration=1",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=8000:duration=1",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", source,
            ],
            check=True,
        )
        info = self.package.probe_media(source, self.package.FFPROBE)
        expected = self.package.estimate_output_frames(info, 0, 0, 2, 0)
        plan = self.package.ensure_memory_safe(64, 48, expected, 2, available=8 * 1024 ** 3)
        frames, width, height = self.package._extract_video_frames(
            source, info, 0, 0, 0, 0, 0, 2, expected, plan["budget_bytes"], None,
        )
        self.assertEqual((width, height), (64, 48))
        self.assertEqual(frames.shape[0], expected)
        output_fps = self.package.effective_fps(info["fps"], 0, 2)
        audio = self.package._extract_audio(source, 8000, 1, 0, frames.shape[0] / output_fps)
        self.assertAlmostEqual(audio["waveform"].shape[-1] / 8000, 1.0, delta=0.05)

        forced_expected = self.package.estimate_output_frames(info, 0, 6, 1, 3)
        forced_plan = self.package.ensure_memory_safe(32, 24, forced_expected, 1, available=8 * 1024 ** 3)
        forced_frames, forced_width, forced_height = self.package._extract_video_frames(
            source, info, 0, 3, 6, 32, 0, 1, forced_expected, forced_plan["budget_bytes"], None,
        )
        self.assertEqual(forced_frames.shape[0], 3)
        self.assertEqual((forced_width, forced_height), (32, 24))

        loaded = self.package.VideoLoaderNode().load_video(**{
            "批量模式": False,
            "视频": "extract-test.mp4",
            "文件夹路径": "",
            "视频编号": 0,
            "索引模式": "固定",
            "帧数读取上限": 0,
            "起始帧": 0,
            "跳过前X帧": 0,
            "间隔": 2,
            "强制帧率": 0,
            "自定义宽度": 0,
            "自定义高度": 0,
            "unique_id": "test-video",
        })
        self.assertEqual(loaded["result"][4], expected)
        self.assertAlmostEqual(loaded["result"][3], 6.0, places=2)
        self.assertEqual(loaded["result"][2]["loaded_width"], 64)
        loaded_audio = loaded["result"][1]
        expected_samples = round(loaded["result"][2]["loaded_duration"] * loaded_audio["sample_rate"])
        self.assertEqual(loaded_audio["waveform"].shape[-1], expected_samples)
        self.assertEqual(loaded["ui"]["video_preview"][0]["preview_mode"], "original")

        with mock.patch.object(
            self.package.PREVIEW_CACHE,
            "video_proxy",
            side_effect=self.package.MediaLoaderError("模拟代理失败"),
        ):
            batch_video = self.package.VideoLoaderNode().load_video(**{
                "批量模式": True,
                "视频": "",
                "文件夹路径": self.temp.name,
                "视频编号": 0,
                "索引模式": "固定",
                "帧数读取上限": 2,
                "起始帧": 0,
                "跳过前X帧": 0,
                "间隔": 1,
                "强制帧率": 0,
                "自定义宽度": 0,
                "自定义高度": 0,
                "unique_id": "preview-failure-video",
            })
        self.assertEqual(batch_video["result"][4], 2)
        self.assertEqual(batch_video["ui"]["batch_mode"], [True])
        self.assertIn("实际视频输出已完成", batch_video["ui"]["preview_error"][0])

        audio_source = os.path.join(self.temp.name, "standalone.mp3")
        subprocess.run(
            [
                shutil.which("ffmpeg"), "-y", "-v", "error",
                "-f", "lavfi", "-i", "sine=frequency=330:sample_rate=8000:duration=1",
                "-c:a", "libmp3lame", audio_source,
            ],
            check=True,
        )
        audio_loaded = self.package.AudioLoaderNode().load_audio(**{
            "批量模式": False,
            "音频": "standalone.mp3",
            "文件夹路径": "",
            "音频编号": 0,
            "索引模式": "固定",
            "起始位置(秒)": 0.2,
            "读取时长(秒)": 0.5,
            "unique_id": "test-audio",
        })
        self.assertAlmostEqual(audio_loaded["result"][0]["waveform"].shape[-1] / 8000, 0.5, delta=0.05)
        self.assertEqual(audio_loaded["ui"]["batch_mode"], [False])
        self.assertEqual(audio_loaded["ui"]["audio_preview"][0]["preview_mode"], "original")

        with mock.patch.object(
            self.package.PREVIEW_CACHE,
            "audio_proxy",
            side_effect=self.package.MediaLoaderError("模拟代理失败"),
        ):
            batch_audio = self.package.AudioLoaderNode().load_audio(**{
                "批量模式": True,
                "音频": "",
                "文件夹路径": self.temp.name,
                "音频编号": 0,
                "索引模式": "固定",
                "起始位置(秒)": 0,
                "读取时长(秒)": 0.1,
                "unique_id": "preview-failure-audio",
            })
        self.assertIn("实际音频输出已完成", batch_audio["ui"]["preview_error"][0])
        self.assertEqual(batch_audio["ui"]["batch_mode"], [True])


if __name__ == "__main__":
    unittest.main()
