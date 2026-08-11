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

const NODE_NAME = "B站-此生已陷-图片加载节点";
const IMAGE_RE = /\.(png|jpe?g|webp|bmp|tiff?|gif|ico|jfif|ppm|pgm|avif|heic|heif)$/i;
const IMAGE_ACCEPT = "image/*,.png,.jpg,.jpeg,.webp,.bmp,.tiff,.tif,.gif,.ico,.jfif,.ppm,.pgm,.avif,.heic,.heif";

function isImageFile(file) {
    return Boolean(file && (IMAGE_RE.test(file.name || "") || file.type?.startsWith("image/")));
}

function droppedImage(event) {
    return dataTransferFiles(event?.dataTransfer).find(isImageFile) || null;
}

function acceptsImageDrag(event) {
    const files = dataTransferFiles(event?.dataTransfer);
    if (files.length) return files.some(isImageFile);
    const items = Array.from(event?.dataTransfer?.items || []);
    if (items.some((item) => item?.type?.startsWith("image/"))) return true;
    // New browsers may expose only the generic Files type until the drop event.
    return dataTransferMayContainFiles(event?.dataTransfer);
}

function updateLayout(node) {
    scheduleLayout(node, () => {
        const width = Math.max(180, Number(node.size?.[0] || 300) - 20);
        const aspect = Math.max(0.2, Math.min(5, Number(node._csyxImageAspect || 4 / 3)));
        const imageHeight = Math.max(100, Math.min(420, width / aspect));
        if (node._csyxImage) node._csyxImage.style.height = `${imageHeight}px`;
        if (node._csyxImageEmpty) node._csyxImageEmpty.style.height = `${imageHeight}px`;
        setDOMWidgetHeight(node._csyxImageWidget, imageHeight + 20, 180);
        ensureNodeHeight(node);
    });
}

function usableImageSelection(value) {
    return typeof value === "string"
        && value.trim() !== ""
        && value !== "无图片文件"
        && IMAGE_RE.test(value);
}

function showEmptyPreview(node, message = "暂无图片预览") {
    node._csyxImageRequest?.abort();
    node._csyxImageLoadGeneration = (node._csyxImageLoadGeneration || 0) + 1;
    if (node._csyxImage) {
        node._csyxImage.onload = null;
        node._csyxImage.onerror = null;
        node._csyxImage.removeAttribute("src");
        node._csyxImage.style.display = "none";
    }
    if (node._csyxImageEmpty) {
        node._csyxImageEmpty.textContent = message;
        node._csyxImageEmpty.style.display = "flex";
    }
    if (node._csyxImageInfo) node._csyxImageInfo.textContent = message;
    updateLayout(node);
}

function loadDescriptor(node, descriptor) {
    if (!descriptor?.filename || !node._csyxImage) {
        showEmptyPreview(node);
        return;
    }
    const url = descriptorUrl(descriptor);
    const generation = (node._csyxImageLoadGeneration || 0) + 1;
    node._csyxImageLoadGeneration = generation;
    const image = node._csyxImage;
    image.style.display = "block";
    if (node._csyxImageEmpty) node._csyxImageEmpty.style.display = "none";
    image.onload = () => {
        if (generation !== node._csyxImageLoadGeneration) return;
        node._csyxImageAspect = image.naturalWidth / Math.max(1, image.naturalHeight);
        if (node._csyxImageInfo) {
            const mode = descriptor.preview_mode === "lightweight" ? "轻量预览，不影响实际输出" : "原始预览";
            node._csyxImageInfo.textContent = `${descriptor.width || image.naturalWidth}×${descriptor.height || image.naturalHeight} | ${mode}`;
        }
        updateLayout(node);
    };
    image.onerror = () => {
        if (generation !== node._csyxImageLoadGeneration) return;
        showEmptyPreview(node);
    };
    image.src = url;
}

async function requestPreview(node, filename) {
    if (widget(node, "批量模式")?.value) return;
    if (!usableImageSelection(filename)) {
        showEmptyPreview(node);
        return;
    }
    node._csyxImageRequest?.abort();
    const controller = new AbortController();
    node._csyxImageRequest = controller;
    const requestGeneration = (node._csyxImageRequestGeneration || 0) + 1;
    node._csyxImageRequestGeneration = requestGeneration;
    if (node._csyxImageInfo) node._csyxImageInfo.textContent = "正在准备预览…";
    try {
        const payload = await fetchJSON(`/csyx/image_preview?filename=${encodeURIComponent(filename)}`, controller.signal);
        if (controller.signal.aborted || requestGeneration !== node._csyxImageRequestGeneration) return;
        node.properties = node.properties || {};
        node.properties._csyxImageSelection = filename;
        loadDescriptor(node, payload.preview);
    } catch (error) {
        const text = mediaErrorText(error);
        if (!text || controller.signal.aborted) return;
        // Stale workflow values and encrypted placeholders are normal before an image exists.
        showEmptyPreview(node);
        console.debug?.("[CSYX] image preview unavailable:", text);
    }
}

function clearImage(node, message = "暂无图片预览") { showEmptyPreview(node, message); }

function ensurePanel(node) {
    if (node._csyxImagePanel) return;
    const panel = document.createElement("div");
    panel.style.cssText = "width:100%;display:flex;flex-direction:column;gap:3px;overflow:hidden;box-sizing:border-box;";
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
        if (!acceptsImageDrag(event)) return;
        event.preventDefault();
        event.stopPropagation();
        setDropActive(true);
    });
    panel.addEventListener("dragover", (event) => {
        if (!acceptsImageDrag(event)) return;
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
        const file = droppedImage(event);
        if (!file) return;
        event.preventDefault();
        event.stopPropagation();
        setDropActive(false);
        await handleUpload(node, file);
    });
    const image = document.createElement("img");
    image.alt = "图片预览";
    image.style.cssText = "width:100%;height:160px;display:none;object-fit:contain;background:#111;border-radius:5px;";
    const empty = document.createElement("div");
    empty.textContent = "暂无图片预览";
    empty.style.cssText = "width:100%;height:160px;display:flex;align-items:center;justify-content:center;background:#111;border-radius:5px;color:#aaa;font-size:12px;box-sizing:border-box;";
    const info = document.createElement("div");
    info.style.cssText = "height:16px;font-size:10px;line-height:16px;text-align:center;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;opacity:.85;";
    panel.append(image, empty, info);
    const domWidget = node.addDOMWidget("csyx_image_panel", "custom", panel, {
        serialize: false,
        hideOnZoom: false,
        getValue: () => null,
        setValue: () => {},
    });
    domWidget.serialize = false;
    node._csyxImagePanel = panel;
    node._csyxImage = image;
    node._csyxImageEmpty = empty;
    node._csyxImageInfo = info;
    node._csyxImageWidget = domWidget;
    node._csyxImageAspect = 4 / 3;
    updateLayout(node);
}

async function handleUpload(node, file) {
    if (node._csyxImageUploading) return;
    node._csyxImageUploading = true;
    try {
        const filename = await uploadMedia(file);
        const values = await refreshCombo(node, "图片", "/csyx/image_list", filename);
        if (!values.includes(filename)) throw new Error("当前 Pillow 环境不支持该图片格式");
        const combo = widget(node, "图片");
        if (combo) combo.value = filename;
        await requestPreview(node, filename);
    } catch (error) {
        const text = mediaErrorText(error);
        if (node._csyxImageInfo) node._csyxImageInfo.textContent = `上传失败：${text}`;
        console.error("[CSYX] image upload:", error);
    } finally {
        node._csyxImageUploading = false;
    }
}

function ensureUpload(node) {
    if (!node._csyxImageUploadWidget) {
        node._csyxImageUploadWidget = node.addWidget("button", "选择图片上传", null, () => {
            chooseFile(IMAGE_ACCEPT, (file) => handleUpload(node, file));
        });
    }
    if (!node._csyxImageDragInstalled) {
        node._csyxImageDragInstalled = true;
        const originalDragOver = node.onDragOver;
        const originalDragDrop = node.onDragDrop;
        node.onDragOver = function(event) {
            if (acceptsImageDrag(event)) return true;
            return originalDragOver?.call(this, event) ?? false;
        };
        node.onDragDrop = async function(event) {
            const file = droppedImage(event);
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
    if (node._csyxImageSetup) return;
    node._csyxImageSetup = true;
    ensureUpload(node);
    ensurePanel(node);
    installModeVisibility(
        node,
        ["文件夹路径", "图片编号", "索引模式"],
        ["图片", "选择图片上传"],
        (batch) => {
            if (batch) {
                clearImage(node, "批量模式：执行后显示当前图片");
            } else {
                const selected = widget(node, "图片")?.value || node.properties?._csyxImageSelection;
                requestPreview(node, selected);
            }
            updateLayout(node);
        },
    );
    wrapWidgetCallback(node, "图片", "_csyxImageWrapped", (value) => requestPreview(node, value));
    const selected = widget(node, "图片")?.value || node.properties?._csyxImageSelection;
    if (!widget(node, "批量模式")?.value) requestPreview(node, selected);
}

app.registerExtension({
    name: "B站-此生已陷.图片加载.可靠预览",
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
                const indexWidget = widget(this, "图片编号");
                if (indexWidget) indexWidget.value = message.actual_index[0];
            }
            const descriptor = message?.preview_image?.[0] || message?.images?.[0];
            if (descriptor) loadDescriptor(this, descriptor);
            const previewError = message?.preview_error?.[0];
            if (previewError && !descriptor) showEmptyPreview(this);
        };
        const originalRemoved = nodeType.prototype.onRemoved;
        nodeType.prototype.onRemoved = function() {
            clearImage(this);
            this._csyxImagePanel?.remove();
            originalRemoved?.apply(this, arguments);
        };
    },
});
