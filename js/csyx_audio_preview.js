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
    refreshCombo,
    scheduleLayout,
    setDOMWidgetHeight,
    stopPointerPropagation,
    uploadMedia,
    widget,
    wrapWidgetCallback,
} from "./csyx_media_common.js";

const NODE_NAME = "B站-此生已陷-音频加载节点";
const AUDIO_RE = /\.(mp3|wav|flac|ogg|aac|m4a|wma|opus|aiff?|wv|ape|au|ra|mp2|ac3|dts|amr)$/i;
const AUDIO_ACCEPT = "audio/*,.mp3,.wav,.flac,.ogg,.aac,.m4a,.wma,.opus,.aiff,.aif,.wv,.ape,.au,.ra,.mp2,.ac3,.dts,.amr";

function isAudioFile(file) {
    return Boolean(file && (AUDIO_RE.test(file.name || "") || file.type?.startsWith("audio/")));
}

function droppedAudio(event) {
    return dataTransferFiles(event?.dataTransfer).find(isAudioFile) || null;
}

function acceptsAudioDrag(event) {
    const files = dataTransferFiles(event?.dataTransfer);
    if (files.length) return files.some(isAudioFile);
    const items = Array.from(event?.dataTransfer?.items || []);
    if (items.some((item) => item?.type?.startsWith("audio/"))) return true;
    // New browsers may expose only the generic Files type until the drop event.
    return dataTransferMayContainFiles(event?.dataTransfer);
}

function updateLayout(node) {
    scheduleLayout(node, () => {
        setDOMWidgetHeight(node._csyxAudioWidget, 72, 200);
        ensureNodeHeight(node);
    });
}

function loadDescriptor(node, descriptor) {
    if (!descriptor?.filename || !node._csyxAudio) return;
    const url = descriptorUrl(descriptor);
    const audio = node._csyxAudio;
    if (audio.dataset.csyxSrc !== url) {
        audio.pause();
        audio.dataset.csyxSrc = url;
        audio.src = url;
        audio.load();
    }
    if (node._csyxAudioInfo) {
        node._csyxAudioInfo.textContent = descriptor.preview_mode === "lightweight"
            ? "轻量预览，不影响实际输出"
            : "原始预览";
    }
}

async function requestPreview(node, filename) {
    if (!filename || filename === "无音频文件" || widget(node, "批量模式")?.value) return;
    node._csyxAudioRequest?.abort();
    const controller = new AbortController();
    node._csyxAudioRequest = controller;
    const generation = (node._csyxAudioGeneration || 0) + 1;
    node._csyxAudioGeneration = generation;
    if (node._csyxAudioInfo) node._csyxAudioInfo.textContent = "正在准备预览…";
    try {
        const payload = await fetchJSON(`/csyx/audio_preview?filename=${encodeURIComponent(filename)}`, controller.signal);
        if (controller.signal.aborted || generation !== node._csyxAudioGeneration) return;
        node.properties = node.properties || {};
        node.properties._csyxAudioSelection = filename;
        loadDescriptor(node, payload.preview);
    } catch (error) {
        const text = mediaErrorText(error);
        if (!text || controller.signal.aborted) return;
        if (node._csyxAudioInfo) node._csyxAudioInfo.textContent = `预览失败：${text}（不影响执行）`;
        console.error("[CSYX] audio preview:", error);
    }
}

function clearAudio(node) {
    node._csyxAudioRequest?.abort();
    if (!node._csyxAudio) return;
    node._csyxAudio.pause();
    node._csyxAudio.removeAttribute("src");
    delete node._csyxAudio.dataset.csyxSrc;
    node._csyxAudio.load();
}

function ensurePanel(node) {
    if (node._csyxAudioPanel) return;
    const panel = document.createElement("div");
    panel.style.cssText = "width:100%;height:70px;display:flex;flex-direction:column;gap:3px;box-sizing:border-box;overflow:hidden;";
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
        if (!acceptsAudioDrag(event)) return;
        event.preventDefault();
        event.stopPropagation();
        setDropActive(true);
    });
    panel.addEventListener("dragover", (event) => {
        if (!acceptsAudioDrag(event)) return;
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
        const file = droppedAudio(event);
        if (!file) return;
        event.preventDefault();
        event.stopPropagation();
        setDropActive(false);
        await handleUpload(node, file);
    });
    const audio = document.createElement("audio");
    audio.controls = true;
    audio.preload = "metadata";
    audio.style.cssText = "width:100%;height:54px;display:block;";
    const info = document.createElement("div");
    info.style.cssText = "height:14px;font-size:10px;line-height:14px;text-align:center;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;opacity:.85;";
    panel.append(audio, info);
    const domWidget = node.addDOMWidget("csyx_audio_panel", "custom", panel, {
        serialize: false,
        hideOnZoom: false,
        getValue: () => null,
        setValue: () => {},
    });
    domWidget.serialize = false;
    node._csyxAudioPanel = panel;
    node._csyxAudio = audio;
    node._csyxAudioInfo = info;
    node._csyxAudioWidget = domWidget;
    audio.addEventListener("error", () => {
        if (!audio.getAttribute("src")) return;
        info.textContent = "浏览器无法播放该预览；实际工作流仍可尝试执行";
    });
    updateLayout(node);
}

async function handleUpload(node, file) {
    if (node._csyxAudioUploading) return;
    node._csyxAudioUploading = true;
    try {
        const filename = await uploadMedia(file);
        const values = await refreshCombo(node, "音频", "/csyx/audio_list", filename);
        if (!values.includes(filename)) throw new Error("当前 FFmpeg 环境不支持该音频扩展名");
        const combo = widget(node, "音频");
        if (combo) combo.value = filename;
        await requestPreview(node, filename);
    } catch (error) {
        const text = mediaErrorText(error);
        if (node._csyxAudioInfo) node._csyxAudioInfo.textContent = `上传失败：${text}`;
        console.error("[CSYX] audio upload:", error);
    } finally {
        node._csyxAudioUploading = false;
    }
}

function ensureUpload(node) {
    if (!node._csyxAudioUploadWidget) {
        node._csyxAudioUploadWidget = node.addWidget("button", "选择音频上传", null, () => {
            chooseFile(AUDIO_ACCEPT, (file) => handleUpload(node, file));
        });
    }
    if (!node._csyxAudioDragInstalled) {
        node._csyxAudioDragInstalled = true;
        const originalDragOver = node.onDragOver;
        const originalDragDrop = node.onDragDrop;
        node.onDragOver = function(event) {
            if (acceptsAudioDrag(event)) return true;
            return originalDragOver?.call(this, event) ?? false;
        };
        node.onDragDrop = async function(event) {
            const file = droppedAudio(event);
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
    if (node._csyxAudioSetup) return;
    node._csyxAudioSetup = true;
    ensureUpload(node);
    ensurePanel(node);
    installModeVisibility(
        node,
        ["文件夹路径", "音频编号", "索引模式"],
        ["音频", "选择音频上传"],
        (batch) => {
            if (batch) {
                clearAudio(node);
                if (node._csyxAudioInfo) node._csyxAudioInfo.textContent = "批量模式：执行后显示当前音频";
            } else {
                const selected = widget(node, "音频")?.value || node.properties?._csyxAudioSelection;
                if (selected && selected !== "无音频文件") requestPreview(node, selected);
            }
            updateLayout(node);
        },
    );
    wrapWidgetCallback(node, "音频", "_csyxAudioWrapped", (value) => requestPreview(node, value));
    const selected = widget(node, "音频")?.value || node.properties?._csyxAudioSelection;
    if (!widget(node, "批量模式")?.value && selected && selected !== "无音频文件") requestPreview(node, selected);
}

app.registerExtension({
    name: "B站-此生已陷.音频加载.可靠预览",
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
                const indexWidget = widget(this, "音频编号");
                if (indexWidget) indexWidget.value = message.actual_index[0];
            }
            const descriptor = message?.audio_preview?.[0];
            if (descriptor) loadDescriptor(this, descriptor);
            const previewError = message?.preview_error?.[0];
            if (previewError && this._csyxAudioInfo) this._csyxAudioInfo.textContent = previewError;
        };
        const originalRemoved = nodeType.prototype.onRemoved;
        nodeType.prototype.onRemoved = function() {
            clearAudio(this);
            this._csyxAudioPanel?.remove();
            originalRemoved?.apply(this, arguments);
        };
    },
});
