import { api } from "../../scripts/api.js";

export function widget(node, name) {
    return (node.widgets || []).find((item) => item.name === name);
}

export function numberValue(node, name, fallback = 0) {
    const item = widget(node, name);
    const value = item == null ? fallback : Number(item.value);
    return Number.isFinite(value) ? value : fallback;
}

export function setWidgetValue(node, name, value) {
    const item = widget(node, name);
    if (!item) return;
    item.value = value;
    item.callback?.(value);
}

export function rememberWidget(widgetItem) {
    if (!widgetItem || widgetItem._csyxRemembered) return;
    widgetItem._csyxRemembered = true;
    widgetItem._csyxOriginalType = widgetItem.type;
    widgetItem._csyxOriginalComputeSize = widgetItem.computeSize;
}

export function setWidgetVisible(widgetItem, visible) {
    if (!widgetItem) return;
    rememberWidget(widgetItem);
    widgetItem.hidden = !visible;
    if (visible) {
        widgetItem.type = widgetItem._csyxOriginalType;
        widgetItem.computeSize = widgetItem._csyxOriginalComputeSize;
    } else {
        // `hidden` is the current API. The legacy type/size fallback keeps old LiteGraph builds usable.
        widgetItem.type = "hidden";
        widgetItem.computeSize = () => [0, -4];
    }
}

export function setDOMWidgetHeight(domWidget, height, minWidth = 0) {
    if (!domWidget) return;
    const safeHeight = Math.max(0, Math.round(height));
    domWidget.computedHeight = safeHeight;
    domWidget.computeLayoutSize = () => ({
        minHeight: safeHeight,
        maxHeight: safeHeight,
        minWidth,
    });
    domWidget.computeSize = (width) => [width || minWidth || 200, safeHeight];
}

export function ensureNodeHeight(node) {
    const computed = node?.computeSize?.();
    if (!Array.isArray(computed) || !node?.size) return;
    const requiredHeight = Number(computed[1] || 0);
    if (requiredHeight > Number(node.size[1] || 0) + 1) {
        node.setSize?.([Number(node.size[0] || computed[0] || 300), requiredHeight]);
    }
}

export function scheduleLayout(node, callback) {
    if (!node || node._csyxLayoutPending) return;
    node._csyxLayoutPending = true;
    requestAnimationFrame(() => {
        node._csyxLayoutPending = false;
        callback?.();
        node.graph?.setDirtyCanvas?.(true, true);
    });
}

export function descriptorUrl(descriptor) {
    if (!descriptor?.filename) return "";
    return api.apiURL("/view?" + new URLSearchParams({
        filename: descriptor.filename,
        subfolder: descriptor.subfolder || "",
        type: descriptor.type || "input",
    }).toString());
}

export async function fetchJSON(path, signal) {
    const response = await api.fetchApi(path, { method: "GET", signal });
    let body = {};
    try { body = await response.json(); } catch (_) {}
    if (!response.ok) throw new Error(body.error || `HTTP ${response.status}`);
    return body;
}

export function matchesNodeClass(nodeType, nodeData, expectedName) {
    return [nodeData?.name, nodeType?.ComfyClass, nodeType?.comfyClass, nodeType?.type]
        .some((value) => value === expectedName);
}

export function messageMatchesMode(node, message) {
    const reported = message?.batch_mode?.[0];
    return typeof reported !== "boolean" || reported === Boolean(widget(node, "批量模式")?.value);
}

export async function uploadMedia(file) {
    const body = new FormData();
    body.append("image", file);
    body.append("subfolder", "");
    body.append("type", "input");
    const response = await api.fetchApi("/upload/image", { method: "POST", body });
    let payload = {};
    try { payload = await response.json(); } catch (_) {}
    if (response.status === 413) {
        throw new Error("文件超过当前 ComfyUI/云端平台的上传大小限制，请调高 --max-upload-size 或把文件放入 input 目录");
    }
    if (!response.ok || !payload.name) throw new Error(payload.error || `上传失败 HTTP ${response.status}`);
    const subfolder = payload.subfolder ? String(payload.subfolder).replaceAll("\\", "/") : "";
    return subfolder ? `${subfolder}/${payload.name}` : payload.name;
}

export async function refreshCombo(node, widgetName, endpoint, selected) {
    const combo = widget(node, widgetName);
    if (!combo?.options) return [];
    const payload = await fetchJSON(endpoint);
    const values = Array.isArray(payload.files) ? payload.files : [];
    combo.options.values = values;
    if (selected && values.includes(selected)) combo.value = selected;
    else if (values.length && !values.includes(combo.value)) combo.value = values[0];
    return values;
}

export function chooseFile(accept, onFile) {
    const input = document.createElement("input");
    input.type = "file";
    input.accept = accept;
    input.onchange = () => {
        const file = input.files?.[0];
        if (file) onFile(file);
    };
    input.click();
}

export function dataTransferFiles(dataTransfer) {
    const files = Array.from(dataTransfer?.files || []).filter(Boolean);
    if (files.length) return files;
    const fromItems = [];
    for (const item of Array.from(dataTransfer?.items || [])) {
        if (item?.kind && item.kind !== "file") continue;
        try {
            const file = item?.getAsFile?.();
            if (file) fromItems.push(file);
        } catch (_) {}
    }
    return fromItems;
}

export function dataTransferMayContainFiles(dataTransfer) {
    if (dataTransferFiles(dataTransfer).length) return true;
    if (Array.from(dataTransfer?.items || []).some((item) => !item?.kind || item.kind === "file")) return true;
    return Array.from(dataTransfer?.types || []).some((type) => String(type).toLowerCase() === "files");
}

export function stopPointerPropagation(element) {
    for (const eventName of ["pointerdown", "mousedown", "mouseup", "click", "dblclick"]) {
        element.addEventListener(eventName, (event) => event.stopPropagation());
    }
}

export function mediaErrorText(error) {
    if (!error) return "未知错误";
    if (error.name === "AbortError") return "";
    return error.message || String(error);
}

export function installModeVisibility(node, batchNames, singleNames, onChanged) {
    for (const item of (node.widgets || [])) rememberWidget(item);
    const batchWidget = widget(node, "批量模式");
    const apply = () => {
        const batch = Boolean(batchWidget?.value);
        for (const name of batchNames) setWidgetVisible(widget(node, name), batch);
        for (const name of singleNames) setWidgetVisible(widget(node, name), !batch);
        onChanged?.(batch);
        scheduleLayout(node);
    };
    if (batchWidget && !batchWidget._csyxModeWrapped) {
        batchWidget._csyxModeWrapped = true;
        const original = batchWidget.callback;
        batchWidget.callback = function(value) {
            original?.call(this, value);
            apply();
        };
    }
    apply();
    return apply;
}

export function wrapWidgetCallback(node, name, marker, callback) {
    const item = widget(node, name);
    if (!item || item[marker]) return;
    item[marker] = true;
    const original = item.callback;
    item.callback = function(value) {
        original?.call(this, value);
        callback(value);
    };
}
