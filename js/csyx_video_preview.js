import { app } from "../../scripts/app.js";
import {
    chooseFile,
    dataTransferFiles,
    dataTransferMayContainFiles,
    descriptorUrl,
    ensureNodeHeight,
    fetchJSON,
    installModeVisibility,
    mediaErrorText,
    matchesNodeClass,
    messageMatchesMode,
    numberValue,
    refreshCombo,
    scheduleLayout,
    setDOMWidgetHeight,
    setWidgetValue,
    stopPointerPropagation,
    uploadMedia,
    widget,
    wrapWidgetCallback,
} from "./csyx_media_common.js";

const NODE_NAME = "B站-此生已陷-视频加载节点";
const VIDEO_RE = /\.(mp4|avi|mov|mkv|wmv|flv|webm|m4v|mpg|mpeg|3gp|ogv|ogx|ts|m2ts|m2t|vob|divx|xvid|rm|rmvb|asf|f4v|mts|mxf|mjpeg|mjpg|dat|vro|dav|mod|tod|m2p|m2v|mp2|mpv|mpe|m1v|264|265|h264|hevc|yuv|nut)$/i;
const VIDEO_ACCEPT = "video/*,.mp4,.avi,.mov,.mkv,.wmv,.flv,.webm,.m4v,.mpg,.mpeg,.3gp,.ogv,.ogx,.ts,.m2ts,.m2t,.vob,.divx,.xvid,.rm,.rmvb,.asf,.f4v,.mts,.mxf,.mjpeg,.mjpg,.dat,.vro,.dav,.mod,.tod,.m2p,.m2v,.mp2,.mpv,.mpe,.m1v,.264,.265,.h264,.hevc,.yuv,.nut";

function isVideoFile(file) {
    return Boolean(file && (VIDEO_RE.test(file.name || "") || file.type?.startsWith("video/")));
}

function droppedVideo(event) {
    return dataTransferFiles(event?.dataTransfer).find(isVideoFile) || null;
}

function acceptsVideoDrag(event) {
    const files = dataTransferFiles(event?.dataTransfer);
    if (files.length) return files.some(isVideoFile);
    const items = Array.from(event?.dataTransfer?.items || []);
    if (items.some((item) => item?.type?.startsWith("video/"))) return true;
    // 有些浏览器在 dragover 阶段只公开 Files 类型，扩展名要到 drop 时才能取得。
    return dataTransferMayContainFiles(event?.dataTransfer);
}

function previewDuration(node) {
    const mediaDuration = Number(node._csyxVideo?.duration);
    if (!node._csyxIgnoreVideoDuration && Number.isFinite(mediaDuration) && mediaDuration > 0) return mediaDuration;
    return Math.max(0, Number(timeline(node).duration || 0));
}

function clampPreviewTime(node, value) {
    const duration = previewDuration(node);
    const numeric = Number.isFinite(Number(value)) ? Number(value) : 0;
    if (!(duration > 0)) return Math.max(0, numeric);
    return Math.max(0, Math.min(duration, numeric));
}

function cancelScheduledSeek(node) {
    if (node._csyxSeekAnimation != null) cancelAnimationFrame(node._csyxSeekAnimation);
    node._csyxSeekAnimation = null;
}

function applyPendingSeek(node) {
    const video = node._csyxVideo;
    const target = node._csyxPendingSeekTime;
    if (!video || !Number.isFinite(target) || video.readyState < 1) return false;
    const clamped = clampPreviewTime(node, target);
    if (Math.abs(Number(video.currentTime || 0) - clamped) <= 0.0005 && video.readyState >= 2) {
        node._csyxPendingSeekTime = null;
        updateControls(node);
        return true;
    }
    try {
        node._csyxSeekInFlight = clamped;
        video.currentTime = clamped;
        return true;
    } catch (error) {
        // metadata/duration 尚未稳定时保留 pending，后续事件会再次应用。
        console.debug?.("[CSYX] seek deferred:", error);
        return false;
    }
}

function requestSeek(node, value, immediate = false) {
    node._csyxPendingSeekTime = clampPreviewTime(node, value);
    updateControls(node);
    if (immediate) {
        cancelScheduledSeek(node);
        applyPendingSeek(node);
        return;
    }
    if (node._csyxSeekAnimation != null) return;
    node._csyxSeekAnimation = requestAnimationFrame(() => {
        node._csyxSeekAnimation = null;
        applyPendingSeek(node);
    });
}

function settleSeek(node) {
    const video = node._csyxVideo;
    if (!video) return;
    const pending = node._csyxPendingSeekTime;
    if (Number.isFinite(pending)) {
        const tolerance = Math.max(0.04, 0.5 / Math.max(1, timeline(node).sourceFps));
        if (Math.abs(Number(video.currentTime || 0) - pending) > tolerance) {
            applyPendingSeek(node);
            return;
        }
    }
    node._csyxPendingSeekTime = null;
    node._csyxSeekInFlight = null;
    updateControls(node);
}

function initialPreviewTime(node) {
    const start = Math.max(0, timeline(node).startTime || 0);
    if (start > 0) return start;
    const duration = previewDuration(node);
    return duration > 0 ? Math.min(0.001, duration) : 0.001;
}

function displayedTime(node) {
    return Number.isFinite(node._csyxPendingSeekTime)
        ? node._csyxPendingSeekTime
        : (Number.isFinite(node._csyxVideo?.currentTime) ? node._csyxVideo.currentTime : 0);
}

function setReadyStatus(node) {
    if (!node._csyxStatus) return;
    node._csyxStatus.textContent = node._csyxPreviewMode === "lightweight"
        ? "轻量预览，不影响实际输出"
        : "原始预览";
    node._csyxStatus.dataset.kind = "ok";
}

function outputDimensions(node) {
    const sourceWidth = Number(node._csyxVideoInfo?.width || 0);
    const sourceHeight = Number(node._csyxVideoInfo?.height || 0);
    const width = Math.max(0, numberValue(node, "自定义宽度", 0));
    const height = Math.max(0, numberValue(node, "自定义高度", 0));
    if (width && height) return [width, height];
    if (width && sourceWidth && sourceHeight) return [width, Math.max(1, Math.round(sourceHeight * width / sourceWidth))];
    if (height && sourceWidth && sourceHeight) return [Math.max(1, Math.round(sourceWidth * height / sourceHeight)), height];
    return [sourceWidth, sourceHeight];
}

function timeline(node) {
    const info = node._csyxVideoInfo || {};
    const sourceFps = Math.max(0.001, Number(info.fps || 24));
    const mediaDuration = node._csyxIgnoreVideoDuration ? 0 : node._csyxVideo?.duration;
    const duration = Math.max(0, Number(info.duration || mediaDuration || 0));
    const totalFrames = Math.max(1, Number(info.total_frames || Math.round(duration * sourceFps) || 1));
    const skip = Math.max(0, numberValue(node, "跳过前X帧", 0));
    const startWidget = Math.max(0, numberValue(node, "起始帧", 0));
    const startFrame = startWidget + skip;
    const startTime = Math.min(duration || Infinity, startFrame / sourceFps);
    const forced = Math.max(0, numberValue(node, "强制帧率", 0));
    const interval = Math.max(1, numberValue(node, "间隔", 1));
    const outputFps = (forced > 0 ? forced : sourceFps) / interval;
    const cap = Math.max(0, numberValue(node, "帧数读取上限", 0));
    const endTime = cap > 0 ? Math.min(duration, startTime + cap / outputFps) : duration;
    const expectedFrames = cap > 0
        ? cap
        : Math.max(0, Math.ceil(Math.max(0, duration - startTime) * outputFps));
    return { sourceFps, duration, totalFrames, startFrame, startTime, endTime, outputFps, cap, expectedFrames, skip };
}

function startWidgetFrameAtTime(range, value) {
    const minimumGap = 1 / Math.max(0.001, range.outputFps);
    const maximumTime = Math.max(0, range.endTime - minimumGap);
    const targetTime = Math.max(0, Math.min(maximumTime, Number(value) || 0));
    const absoluteFrame = Math.round(targetTime * range.sourceFps);
    const maximumFrame = Math.max(range.skip, Math.floor(maximumTime * range.sourceFps + 1e-7));
    return Math.max(0, Math.min(absoluteFrame, maximumFrame) - range.skip);
}

function frameCapAtTime(range, value) {
    const availableFrames = Math.max(1, Math.floor(Math.max(0, range.duration - range.startTime) * range.outputFps + 1e-7));
    const targetTime = Math.max(range.startTime, Math.min(range.duration, Number(value) || 0));
    const requestedFrames = Math.max(1, Math.round((targetTime - range.startTime) * range.outputFps));
    return Math.min(availableFrames, requestedFrames);
}

function setStartBoundaryTime(node, value, immediate = false) {
    const before = timeline(node);
    const preservedEnd = before.endTime;
    const keepOpenEnded = before.cap <= 0;
    setWidgetValue(node, "起始帧", startWidgetFrameAtTime(before, value));
    if (!keepOpenEnded) {
        setWidgetValue(node, "帧数读取上限", frameCapAtTime(timeline(node), preservedEnd));
    }
    const after = timeline(node);
    requestSeek(node, after.startTime, immediate);
    updateControls(node);
    return after.startTime;
}

function setEndBoundaryTime(node, value, immediate = false) {
    setWidgetValue(node, "帧数读取上限", frameCapAtTime(timeline(node), value));
    const after = timeline(node);
    requestSeek(node, after.endTime, immediate);
    updateControls(node);
    return after.endTime;
}

function cancelActivePointer(node) {
    const cancel = node._csyxActivePointerCancel;
    node._csyxActivePointerCancel = null;
    try { cancel?.(); } catch (_) {}
}

function invalidatePreviewWork(node) {
    node._csyxPreviewGeneration = (node._csyxPreviewGeneration || 0) + 1;
    node._csyxPreviewRequest?.abort();
    node._csyxPreviewRequest = null;
    node._csyxUploadGeneration = (node._csyxUploadGeneration || 0) + 1;
    cancelActivePointer(node);
    cancelScheduledSeek(node);
    node._csyxPendingSeekTime = null;
    node._csyxSeekInFlight = null;
}

function resetRangeForModeTransition(node) {
    setWidgetValue(node, "起始帧", 0);
    setWidgetValue(node, "帧数读取上限", 0);
}

function updateControls(node) {
    const video = node._csyxVideo;
    if (!video) return;
    const range = timeline(node);
    const currentTime = displayedTime(node);
    const currentFrame = Math.max(0, Math.round(currentTime * range.sourceFps));
    if (node._csyxFrameLabel) node._csyxFrameLabel.textContent = `${currentFrame}/${range.totalFrames}`;
    if (node._csyxPlayButton) node._csyxPlayButton.textContent = video.paused ? "▶" : "Ⅱ";
    const safeDuration = Math.max(range.duration, 0.001);
    const startPercent = Math.max(0, Math.min(100, range.startTime / safeDuration * 100));
    const endPercent = Math.max(startPercent, Math.min(100, range.endTime / safeDuration * 100));
    const currentPercent = Math.max(0, Math.min(100, currentTime / safeDuration * 100));
    if (node._csyxRangeBar) {
        node._csyxRangeBar.style.left = `${startPercent}%`;
        node._csyxRangeBar.style.width = `${endPercent - startPercent}%`;
    }
    if (node._csyxProgressBar) node._csyxProgressBar.style.width = `${currentPercent}%`;
    if (node._csyxStartMarker) node._csyxStartMarker.style.left = `${startPercent}%`;
    if (node._csyxEndMarker) node._csyxEndMarker.style.left = `${endPercent}%`;
    if (node._csyxStartMarker) {
        node._csyxStartMarker.title = `拖拽设置起始：${range.startTime.toFixed(3)}秒`;
        node._csyxStartMarker.setAttribute("aria-valuemin", "0");
        node._csyxStartMarker.setAttribute("aria-valuemax", String(range.endTime));
        node._csyxStartMarker.setAttribute("aria-valuenow", String(range.startTime));
    }
    if (node._csyxEndMarker) {
        node._csyxEndMarker.title = `拖拽设置结束：${range.endTime.toFixed(3)}秒`;
        node._csyxEndMarker.setAttribute("aria-valuemin", String(range.startTime));
        node._csyxEndMarker.setAttribute("aria-valuemax", String(range.duration));
        node._csyxEndMarker.setAttribute("aria-valuenow", String(range.endTime));
    }
    const [width, height] = outputDimensions(node);
    const selection = widget(node, "视频")?.value || "未选择视频";
    const mode = node._csyxPreviewMode === "lightweight" ? "轻量预览，不影响实际输出" : "原始预览";
    if (node._csyxInfoLine) {
        node._csyxInfoLine.textContent = `${selection} | 输出 ${width || "?"}x${height || "?"} | ${range.outputFps.toFixed(3)}fps | 预计 ${range.expectedFrames}帧 | ${mode}`;
    }
}

function updateLayout(node) {
    scheduleLayout(node, () => {
        const width = Math.max(220, Number(node.size?.[0] || 360) - 20);
        const aspect = Math.max(0.25, Math.min(4, Number(node._csyxAspect || 16 / 9)));
        const videoHeight = Math.max(130, Math.min(360, width / aspect));
        if (node._csyxVideo) node._csyxVideo.style.height = `${videoHeight}px`;
        setDOMWidgetHeight(node._csyxPanelWidget, videoHeight + 72, 220);
        ensureNodeHeight(node);
    });
}

function loadDescriptor(node, descriptor, info) {
    if (!descriptor?.filename || !node._csyxVideo) return;
    node._csyxIgnoreVideoDuration = false;
    if (info) node._csyxVideoInfo = info;
    node._csyxPreviewMode = descriptor.preview_mode || "original";
    node._csyxAspect = Number(info?.width || descriptor.width || 16) / Math.max(1, Number(info?.height || descriptor.height || 9));
    const url = descriptorUrl(descriptor);
    if (!url) return;
    const video = node._csyxVideo;
    if (video.dataset.csyxSrc !== url || video.error || !video.getAttribute("src")) {
        cancelScheduledSeek(node);
        node._csyxPendingSeekTime = null;
        node._csyxSeekInFlight = null;
        video.pause();
        video.muted = true;
        video.dataset.csyxSrc = url;
        video.src = `${url}#t=0.001`;
        video.load();
    }
    if (node._csyxStatus) {
        node._csyxStatus.textContent = "正在载入首帧…";
        node._csyxStatus.dataset.kind = "loading";
    }
    updateControls(node);
    updateLayout(node);
}

async function requestPreview(node, filename) {
    if (!filename || filename === "无视频文件" || widget(node, "批量模式")?.value) return;
    node._csyxPreviewRequest?.abort();
    const controller = new AbortController();
    node._csyxPreviewRequest = controller;
    const generation = (node._csyxPreviewGeneration || 0) + 1;
    node._csyxPreviewGeneration = generation;
    if (node._csyxStatus) {
        node._csyxStatus.textContent = "正在准备预览…";
        node._csyxStatus.dataset.kind = "loading";
    }
    try {
        const payload = await fetchJSON(`/csyx/video_preview?filename=${encodeURIComponent(filename)}`, controller.signal);
        if (controller.signal.aborted || generation !== node._csyxPreviewGeneration) return;
        node.properties = node.properties || {};
        node.properties._csyxVideoSelection = filename;
        loadDescriptor(node, payload.preview, payload.info);
    } catch (error) {
        const text = mediaErrorText(error);
        if (!text || controller.signal.aborted) return;
        if (node._csyxStatus) {
            node._csyxStatus.textContent = `预览失败：${text}（不影响执行）`;
            node._csyxStatus.dataset.kind = "error";
        }
        console.error("[CSYX] video preview:", error);
    }
}

function clearVideo(node, discardInfo = false) {
    invalidatePreviewWork(node);
    if (discardInfo) {
        node._csyxVideoInfo = null;
        node._csyxPreviewMode = null;
        node._csyxAspect = 16 / 9;
        node._csyxIgnoreVideoDuration = true;
    }
    if (!node._csyxVideo) return;
    node._csyxVideo.pause();
    node._csyxVideo.removeAttribute("src");
    delete node._csyxVideo.dataset.csyxSrc;
    node._csyxVideo.load();
}

function applyVideoMode(node, batch) {
    const previousMode = node._csyxBatchMode;
    const modeChanged = typeof previousMode === "boolean" && previousMode !== batch;
    node._csyxBatchMode = batch;

    if (batch || modeChanged) clearVideo(node, true);
    if (modeChanged) resetRangeForModeTransition(node);

    if (batch) {
        if (node._csyxStatus) node._csyxStatus.textContent = "批量模式：执行后显示当前文件预览";
    } else {
        const selected = widget(node, "视频")?.value || node.properties?._csyxVideoSelection;
        if (selected && selected !== "无视频文件") requestPreview(node, selected);
    }
    updateControls(node);
    updateLayout(node);
}

function ensurePanel(node) {
    if (node._csyxPanel) return;
    const panel = document.createElement("div");
    panel.style.cssText = "width:100%;display:flex;flex-direction:column;gap:4px;box-sizing:border-box;overflow:hidden;";
    stopPointerPropagation(panel);
    panel.addEventListener("contextmenu", (event) => {
        event.preventDefault();
        event.stopPropagation();
        app.canvas?.processContextMenu?.(node, event);
    });
    const setDropActive = (active) => {
        panel.style.outline = active ? "2px dashed #5cf" : "";
        panel.style.outlineOffset = active ? "-2px" : "";
    };
    panel.addEventListener("dragenter", (event) => {
        if (!acceptsVideoDrag(event)) return;
        event.preventDefault();
        event.stopPropagation();
        setDropActive(true);
    });
    panel.addEventListener("dragover", (event) => {
        if (!acceptsVideoDrag(event)) return;
        event.preventDefault();
        event.stopPropagation();
        if (event.dataTransfer) event.dataTransfer.dropEffect = "copy";
        setDropActive(true);
    });
    panel.addEventListener("dragleave", (event) => {
        if (event.relatedTarget && panel.contains(event.relatedTarget)) return;
        setDropActive(false);
    });
    panel.addEventListener("drop", async (event) => {
        event.preventDefault();
        event.stopPropagation();
        setDropActive(false);
        const file = droppedVideo(event);
        if (!file) {
            if (node._csyxStatus) node._csyxStatus.textContent = "拖入的文件不是受支持的视频";
            return;
        }
        await handleUpload(node, file);
    });

    const video = document.createElement("video");
    video.preload = "auto";
    video.playsInline = true;
    video.muted = true;
    video.style.cssText = "width:100%;height:180px;display:block;background:#111;object-fit:contain;border-radius:5px;";
    panel.appendChild(video);

    const controls = document.createElement("div");
    controls.style.cssText = "display:flex;align-items:center;gap:6px;height:22px;";
    const play = document.createElement("button");
    play.textContent = "▶";
    play.title = "播放/暂停";
    play.style.cssText = "width:28px;height:22px;padding:0;";
    const frameLabel = document.createElement("span");
    frameLabel.style.cssText = "min-width:70px;text-align:center;font-size:11px;";
    const seek = document.createElement("div");
    seek.style.cssText = "position:relative;flex:1;height:16px;cursor:pointer;touch-action:none;";
    const track = document.createElement("div");
    track.style.cssText = "position:absolute;left:0;right:0;top:6px;height:5px;background:rgba(255,255,255,.14);border-radius:5px;overflow:hidden;";
    const range = document.createElement("div");
    range.style.cssText = "position:absolute;height:100%;background:rgba(65,155,255,.38);";
    const progress = document.createElement("div");
    progress.style.cssText = "position:absolute;left:0;height:100%;background:rgba(255,255,255,.72);";
    const makeRangeMarker = (color, label) => {
        const marker = document.createElement("div");
        marker.dataset.csyxRangeHandle = "true";
        marker.tabIndex = 0;
        marker.setAttribute("role", "slider");
        marker.setAttribute("aria-label", label);
        marker.style.cssText = "position:absolute;top:-3px;width:14px;height:22px;transform:translateX(-7px);cursor:ew-resize;touch-action:none;z-index:5;border-radius:3px;";
        const line = document.createElement("div");
        line.style.cssText = `position:absolute;left:6px;top:3px;width:3px;height:16px;background:${color};border-radius:2px;box-shadow:0 0 2px #000`;
        marker.appendChild(line);
        marker.addEventListener("focus", () => { marker.style.background = "rgba(255,255,255,.12)"; });
        marker.addEventListener("blur", () => { marker.style.background = ""; });
        return marker;
    };
    const startMarker = makeRangeMarker("#5cf", "视频起始位置");
    const endMarker = makeRangeMarker("#f96", "视频结束位置");
    track.append(range, progress);
    seek.append(track, startMarker, endMarker);
    controls.append(play, frameLabel, seek);
    panel.appendChild(controls);

    const buttons = document.createElement("div");
    buttons.style.cssText = "display:flex;gap:4px;height:22px;";
    const makeButton = (text) => {
        const button = document.createElement("button");
        button.textContent = text;
        button.style.cssText = "flex:1;height:22px;padding:0;font-size:11px;";
        buttons.appendChild(button);
        return button;
    };
    const setStart = makeButton("设为起始");
    const setEnd = makeButton("设为结束");
    const reset = makeButton("重置范围");
    panel.appendChild(buttons);

    const status = document.createElement("div");
    status.style.cssText = "font-size:10px;line-height:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;opacity:.9;";
    const infoLine = document.createElement("div");
    infoLine.style.cssText = status.style.cssText;
    panel.append(status, infoLine);

    const panelWidget = node.addDOMWidget("csyx_video_panel", "custom", panel, {
        serialize: false,
        hideOnZoom: false,
        getValue: () => null,
        setValue: () => {},
    });
    panelWidget.serialize = false;
    node._csyxPanel = panel;
    node._csyxPanelWidget = panelWidget;
    node._csyxVideo = video;
    node._csyxPlayButton = play;
    node._csyxFrameLabel = frameLabel;
    node._csyxSeek = seek;
    node._csyxRangeBar = range;
    node._csyxProgressBar = progress;
    node._csyxStartMarker = startMarker;
    node._csyxEndMarker = endMarker;
    node._csyxStatus = status;
    node._csyxInfoLine = infoLine;
    node._csyxAspect = 16 / 9;

    video.addEventListener("loadedmetadata", () => {
        if (video.videoWidth && video.videoHeight) node._csyxAspect = video.videoWidth / video.videoHeight;
        const queued = node._csyxPendingSeekTime;
        requestSeek(node, Number.isFinite(queued) ? queued : initialPreviewTime(node), true);
        updateControls(node);
        updateLayout(node);
    });
    video.addEventListener("durationchange", () => {
        if (Number.isFinite(node._csyxPendingSeekTime)) applyPendingSeek(node);
        updateControls(node);
    });
    video.addEventListener("loadeddata", () => {
        if (Number.isFinite(node._csyxPendingSeekTime)) applyPendingSeek(node);
        setReadyStatus(node);
        updateControls(node);
    });
    video.addEventListener("canplay", () => {
        setReadyStatus(node);
        updateControls(node);
    });
    video.addEventListener("seeked", () => settleSeek(node));
    video.addEventListener("timeupdate", () => {
        const rangeInfo = timeline(node);
        if (!video.paused && rangeInfo.endTime > rangeInfo.startTime && video.currentTime >= rangeInfo.endTime) {
            video.pause();
            video.currentTime = rangeInfo.endTime;
        }
        if (Number.isFinite(node._csyxPendingSeekTime) && !video.seeking) settleSeek(node);
        updateControls(node);
    });
    video.addEventListener("play", () => updateControls(node));
    video.addEventListener("pause", () => updateControls(node));
    video.addEventListener("error", () => {
        if (!video.getAttribute("src")) return;
        if (status) {
            status.textContent = "浏览器无法播放该预览；实际工作流仍可尝试执行";
            status.dataset.kind = "error";
        }
    });
    play.onclick = () => {
        if (!video.src) return;
        const rangeInfo = timeline(node);
        if (video.paused) {
            if (video.currentTime < rangeInfo.startTime || video.currentTime >= rangeInfo.endTime) video.currentTime = rangeInfo.startTime;
            video.muted = false;
            video.play().catch(() => {});
        } else video.pause();
    };

    const installBoundaryDrag = (marker, kind) => {
        const applyBoundary = (event, immediate = false) => {
            const rect = seek.getBoundingClientRect();
            const percent = Math.max(0, Math.min(1, (event.clientX - rect.left) / Math.max(1, rect.width)));
            const targetTime = percent * previewDuration(node);
            return kind === "start"
                ? setStartBoundaryTime(node, targetTime, immediate)
                : setEndBoundaryTime(node, targetTime, immediate);
        };
        marker.addEventListener("pointerdown", (event) => {
            if (!video.src) return;
            if (event.button != null && event.button !== 0) return;
            event.preventDefault();
            event.stopPropagation();
            cancelActivePointer(node);
            const pointerId = event.pointerId;
            marker.setPointerCapture?.(pointerId);
            applyBoundary(event);
            const move = (current) => {
                current.preventDefault();
                applyBoundary(current);
            };
            let active = true;
            const cleanup = () => {
                if (!active) return;
                active = false;
                try { marker.releasePointerCapture?.(pointerId); } catch (_) {}
                marker.removeEventListener("pointermove", move);
                marker.removeEventListener("pointerup", up);
                marker.removeEventListener("pointercancel", cancel);
                if (node._csyxActivePointerCancel === cleanup) node._csyxActivePointerCancel = null;
            };
            const up = (current) => {
                applyBoundary(current, true);
                cleanup();
            };
            const cancel = () => cleanup();
            node._csyxActivePointerCancel = cleanup;
            marker.addEventListener("pointermove", move);
            marker.addEventListener("pointerup", up);
            marker.addEventListener("pointercancel", cancel);
        });
        marker.addEventListener("keydown", (event) => {
            if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
            event.preventDefault();
            event.stopPropagation();
            const rangeInfo = timeline(node);
            const current = kind === "start" ? rangeInfo.startTime : rangeInfo.endTime;
            const step = kind === "start" ? 1 / rangeInfo.sourceFps : 1 / rangeInfo.outputFps;
            const target = event.key === "Home"
                ? (kind === "start" ? 0 : rangeInfo.startTime + step)
                : event.key === "End"
                    ? (kind === "start" ? rangeInfo.endTime - step : rangeInfo.duration)
                    : current + (event.key === "ArrowLeft" ? -step : step);
            if (kind === "start") setStartBoundaryTime(node, target, true);
            else setEndBoundaryTime(node, target, true);
        });
    };
    installBoundaryDrag(startMarker, "start");
    installBoundaryDrag(endMarker, "end");

    seek.addEventListener("pointerdown", (event) => {
        if (event.target?.closest?.('[data-csyx-range-handle="true"]')) return;
        if (!video.src) return;
        if (event.button != null && event.button !== 0) return;
        event.preventDefault();
        event.stopPropagation();
        cancelActivePointer(node);
        const rect = seek.getBoundingClientRect();
        const seekTo = (current, immediate = false) => {
            const percent = Math.max(0, Math.min(1, (current.clientX - rect.left) / Math.max(1, rect.width)));
            requestSeek(node, percent * previewDuration(node), immediate);
        };
        const pointerId = event.pointerId;
        seek.setPointerCapture?.(pointerId);
        seekTo(event);
        const move = (current) => seekTo(current);
        let active = true;
        const cleanupPointer = () => {
            if (!active) return;
            active = false;
            try { seek.releasePointerCapture?.(pointerId); } catch (_) {}
            seek.removeEventListener("pointermove", move);
            seek.removeEventListener("pointerup", up);
            seek.removeEventListener("pointercancel", cancel);
            if (node._csyxActivePointerCancel === cleanupPointer) node._csyxActivePointerCancel = null;
        };
        const up = (current) => {
            seekTo(current, true);
            cleanupPointer();
        };
        const cancel = () => cleanupPointer();
        node._csyxActivePointerCancel = cleanupPointer;
        seek.addEventListener("pointermove", move);
        seek.addEventListener("pointerup", up);
        seek.addEventListener("pointercancel", cancel);
    });
    setStart.onclick = () => {
        setStartBoundaryTime(node, displayedTime(node), true);
    };
    setEnd.onclick = () => {
        setEndBoundaryTime(node, displayedTime(node), true);
    };
    reset.onclick = () => {
        setWidgetValue(node, "起始帧", 0);
        setWidgetValue(node, "帧数读取上限", 0);
        requestSeek(node, 0, true);
    };
    updateLayout(node);
}

async function handleUpload(node, file) {
    if (node._csyxUploading) return;
    node._csyxUploading = true;
    const generation = node._csyxUploadGeneration || 0;
    if (node._csyxStatus) {
        node._csyxStatus.textContent = `正在上传：${file.name}`;
        node._csyxStatus.dataset.kind = "loading";
    }
    try {
        const filename = await uploadMedia(file);
        if (generation !== (node._csyxUploadGeneration || 0)) return;
        const values = await refreshCombo(node, "视频", "/csyx/video_list", filename);
        if (generation !== (node._csyxUploadGeneration || 0)) return;
        if (!values.includes(filename)) throw new Error("当前 FFmpeg 环境不支持该视频扩展名");
        const combo = widget(node, "视频");
        if (combo) combo.value = filename;
        await requestPreview(node, filename);
    } catch (error) {
        if (generation !== (node._csyxUploadGeneration || 0)) return;
        const text = mediaErrorText(error);
        if (node._csyxStatus) node._csyxStatus.textContent = `上传失败：${text}`;
        console.error("[CSYX] video upload:", error);
    } finally {
        node._csyxUploading = false;
    }
}

function ensureUpload(node) {
    if (!node._csyxUploadWidget) {
        node._csyxUploadWidget = node.addWidget("button", "选择视频上传", null, () => {
            chooseFile(VIDEO_ACCEPT, (file) => handleUpload(node, file));
        });
    }
    if (!node._csyxDragInstalled) {
        node._csyxDragInstalled = true;
        const originalDragOver = node.onDragOver;
        const originalDragDrop = node.onDragDrop;
        node.onDragOver = function(event) {
            if (acceptsVideoDrag(event)) return true;
            return originalDragOver?.call(this, event) ?? false;
        };
        node.onDragDrop = async function(event) {
            const file = droppedVideo(event);
            if (!file) {
                const handled = await originalDragDrop?.call(this, event);
                return handled ?? false;
            }
            event?.preventDefault?.();
            await handleUpload(node, file);
            return true;
        };
    }
}

function setup(node) {
    if (node._csyxVideoSetup) return;
    node._csyxVideoSetup = true;
    ensureUpload(node);
    ensurePanel(node);
    installModeVisibility(
        node,
        ["文件夹路径", "视频编号", "索引模式"],
        ["视频", "选择视频上传"],
        (batch) => applyVideoMode(node, batch),
    );
    wrapWidgetCallback(node, "视频", "_csyxVideoWrapped", (value) => requestPreview(node, value));
    for (const name of ["起始帧", "跳过前X帧", "帧数读取上限", "间隔", "强制帧率", "自定义宽度", "自定义高度"]) {
        wrapWidgetCallback(node, name, `_csyx_${name}`, () => updateControls(node));
    }
    const selected = widget(node, "视频")?.value || node.properties?._csyxVideoSelection;
    if (!widget(node, "批量模式")?.value && selected && selected !== "无视频文件") requestPreview(node, selected);
}

app.registerExtension({
    name: "B站-此生已陷.视频加载.可靠预览",
    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (!matchesNodeClass(nodeType, nodeData, NODE_NAME)) return;
        const originalCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function() {
            originalCreated?.apply(this, arguments);
            setTimeout(() => setup(this), 0);
        };
        const originalConfigure = nodeType.prototype.onConfigure;
        nodeType.prototype.onConfigure = function() {
            originalConfigure?.apply(this, arguments);
            setTimeout(() => setup(this), 0);
        };
        const originalResize = nodeType.prototype.onResize;
        nodeType.prototype.onResize = function() {
            originalResize?.apply(this, arguments);
            updateLayout(this);
        };
        const originalExecuted = nodeType.prototype.onExecuted;
        nodeType.prototype.onExecuted = function(message) {
            originalExecuted?.apply(this, arguments);
            setup(this);
            if (!messageMatchesMode(this, message)) return;
            if (message?.actual_index !== undefined) {
                const indexWidget = widget(this, "视频编号");
                if (indexWidget) indexWidget.value = message.actual_index[0];
            }
            const info = message?.video_info?.[0];
            if (info) {
                this._csyxVideoInfo = {
                    ...(this._csyxVideoInfo || {}),
                    width: info.source_width,
                    height: info.source_height,
                    fps: info.source_fps,
                    total_frames: info.source_frame_count,
                    duration: info.source_duration,
                };
            }
            const descriptor = message?.video_preview?.[0] || message?.direct_preview?.[0] || message?.video?.[0];
            if (descriptor) loadDescriptor(this, descriptor, this._csyxVideoInfo);
            const previewError = message?.preview_error?.[0];
            if (previewError && this._csyxStatus) {
                this._csyxStatus.textContent = previewError;
                this._csyxStatus.dataset.kind = "error";
            }
            updateControls(this);
        };
        const originalRemoved = nodeType.prototype.onRemoved;
        nodeType.prototype.onRemoved = function() {
            this._csyxPreviewRequest?.abort();
            clearVideo(this);
            this._csyxPanel?.remove();
            originalRemoved?.apply(this, arguments);
        };
        const originalMenu = nodeType.prototype.getExtraMenuOptions;
        nodeType.prototype.getExtraMenuOptions = function(_, options) {
            originalMenu?.apply(this, arguments);
            if (!Array.isArray(options)) return;
            const range = timeline(this);
            const [width, height] = outputDimensions(this);
            options.unshift({ content: `${width || "?"}x${height || "?"}@${range.outputFps.toFixed(3)}fps`, disabled: true });
        };
    },
});
