
import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const AUDIO_EXT_SET = new Set([".mp3",".wav",".flac",".ogg",".aac",".m4a",".wma",".opus",".aiff",".wv",".ape",".au",".ra",".mid",".mp2",".ac3",".dts",".amr"]);
function isAudioFile(file) {
    if (file.type && (file.type.startsWith("audio/") || ["audio/mpeg","audio/wav","audio/x-wav","audio/flac","audio/ogg","audio/aac","audio/x-m4a","audio/mp4","audio/opus","audio/webm"].includes(file.type))) return true;
    return AUDIO_EXT_SET.has("." + file.name.split(".").pop().toLowerCase());
}

app.registerExtension({
    name: "B站-此生已陷.音频加载",
    async beforeRegisterNodeDef(nodeType, nodeData, appInstance) {
        if (nodeData.name !== "B站-此生已陷-音频加载节点") return;

        function forwardToCanvas(e) {
            e.preventDefault(); e.stopPropagation();
            const cvs = app?.canvas?.canvas;
            if (!cvs) return;
            if (e instanceof WheelEvent) cvs.dispatchEvent(new WheelEvent(e.type, e));
            else cvs.dispatchEvent(new MouseEvent(e.type, e));
        }

        // --- 拖拽串行化 ---
        var _globalDragLock = false;

        function enableDragDrop(node) {
            if (node._csyx_dragdrop) return;
            node._csyx_dragdrop = true;

            node.onDragOver = function(e) {
                if (_globalDragLock) return false;
                const types = e?.dataTransfer?.types || [];
                if (!types.includes("Files")) return false;
                const files = e.dataTransfer.files;
                if (!files || !files.length) return false;
                for (let i = 0; i < files.length; i++) { if (isAudioFile(files[i])) return true; }
                return false;
            };

            node.onDragDrop = async function(e) {
                if (_globalDragLock) return false;
                if (!e?.dataTransfer?.types?.includes("Files")) return false;
                const files = e.dataTransfer.files;
                if (!files || !files.length) return false;
                _globalDragLock = true;
                try {
                    for (let i = 0; i < files.length; i++) {
                        const file = files[i];
                        if (!isAudioFile(file)) continue;
                        const body = new FormData();
                        body.append("image", file);
                        body.append("subfolder", "");
                        body.append("type", "input");
                        const resp = await api.fetchApi("/upload/image", { method: "POST", body });
                        if (resp.status !== 200) throw new Error("status " + resp.status);
                        const data = await resp.json();
                        const fname = data.name;
                        const aw = node.widgets?.find(w => w.name === "音频");
                        if (aw && aw.options) {
                            try {
                                const lr = await api.fetchApi("/csyx/audio_list", { method: "GET" });
                                if (lr.status === 200) aw.options.values = (await lr.json()).files;
                            } catch(_) {}
                            if (!aw.options.values || !aw.options.values.includes(fname)) {
                                if (!aw.options.values) aw.options.values = [];
                                aw.options.values.push(fname);
                                aw.options.values.sort();
                            }
                            aw.value = fname;
                        }
                        const src = api.apiURL("/view?" + new URLSearchParams({ filename: fname, subfolder: "", type: "input" }).toString());
                        ensureAudioWidget(node); setAudioSrc(node, src);
                        break; // 一次只处理第一个音频文件
                    }
                } catch(err) {
                    console.error("[csyx] audio drag-drop upload error:", err);
                } finally {
                    _globalDragLock = false;
                }
                return true;
            };
        }

        function ensureUploadButton(node) {
            if (node._csyx_upload_btn) return;
            const w = node.addWidget("button", "选择音频上传", null, () => {
                const fi = document.createElement("input");
                fi.type = "file"; fi.accept = "audio/*,.mp3,.wav,.flac,.ogg,.aac,.m4a,.wma,.opus,.aiff,.wv,.ape,.au,.ra,.mid,.mp2,.ac3,.dts,.amr";
                fi.onchange = async () => {
                    if (!fi.files || !fi.files.length) return;
                    try {
                        const body = new FormData();
                        body.append("image", fi.files[0]); body.append("subfolder", ""); body.append("type", "input");
                        const resp = await api.fetchApi("/upload/image", { method: "POST", body });
                        if (resp.status === 200) {
                            const data = await resp.json(); const fname = data.name;
                            const aw = node.widgets?.find(w => w.name === "音频");
                            if (aw) {
                                const lr = await api.fetchApi("/csyx/audio_list", { method: "GET" });
                                if (lr.status === 200) { aw.options.values = (await lr.json()).files || [fname]; }
                                else { if (!aw.options.values.includes(fname)) { aw.options.values.push(fname); aw.options.values.sort(); } }
                                aw.value = fname;
                            }
                            const src = api.apiURL("/view?" + new URLSearchParams({ filename: fname, subfolder: "", type: "input" }).toString());
                            ensureAudioWidget(node); setAudioSrc(node, src);
                        }
                    } catch(e) { console.error("[B站-此生已陷] 音频上传失败:", e); alert("音频上传失败: " + e.message); }
                };
                fi.click();
            });
            w._csyx_orig_type = w.type; node._csyx_upload_btn = w;
        }

        function ensureAudioWidget(node) {
            if (node._csyx_audio) return;
            const el = document.createElement("audio");
            el.setAttribute("data-csyx-audio", "1");
            el.controls = true; el.preload = "metadata"; el.crossOrigin = "anonymous";
            Object.assign(el.style, {
                width: "100%", display: "block", outline: "none", border: "none",
                borderRadius: "4px", margin: "0", padding: "0",
            });
            node._csyx_audio = el;
            el.addEventListener("loadedmetadata", () => { adjustHeight(node); });
            ["wheel"].forEach(ev => el.addEventListener(ev, forwardToCanvas, { passive: false }));
            ["mousedown","mouseup","click","dblclick"].forEach(ev => el.addEventListener(ev, forwardToCanvas));
            el.addEventListener("contextmenu", (e) => {
                e.preventDefault(); e.stopPropagation();
                if (app?.canvas) app.canvas.processContextMenu(node, e);
            });
            const w = node.addDOMWidget("csyx_audio", "custom", el, {
                serialize: false, hideOnZoom: false,
                getValue() { return null; }, setValue() {}
            });
            node._csyx_audio_widget = w;
            if (w.element && w.element !== el) {
                w.element.addEventListener("wheel", forwardToCanvas, { passive: false });
                w.element.addEventListener("mousedown", forwardToCanvas);
            }
        }

        function setAudioSrc(node, src) {
            if (!node._csyx_audio || !src) return;
            node.properties = node.properties || {}; node.properties._csyx_audio_src = src;
            const el = node._csyx_audio; el.src = src; el.load();
        }

        function adjustHeight(node) {
            const curW = node.size?.[0] || 300;
            let wh = 0;
            for (const wgt of (node.widgets || [])) {
                if (wgt === node._csyx_audio_widget) continue;
                if (wgt.type === "hidden") continue;
                wh += (wgt.computedHeight || 26) + 4;
            }
            const hdr = (typeof LiteGraph !== "undefined" && LiteGraph.NODE_TITLE_HEIGHT) || 26;
            const audioH = 54;
            const totalH = hdr + wh + audioH + 16;
            if (Math.abs((node.size?.[1] || 0) - totalH) > 2) {
                node.setSize([curW, totalH]);
            }
            if (node.graph?.setDirtyCanvas) node.graph.setDirtyCanvas(true, true);
            if (app?.graph?.setDirtyCanvas) app.graph.setDirtyCanvas(true, true);
        }

        function updateWidgetVisibility(node) {
            const bt = node.widgets?.find(w => w.name === "批量模式");
            const isBatch = bt ? bt.value : false;
            const bOnly = ["文件夹路径","音频编号","索引模式"];
            const sOnly = ["音频","选择音频上传"];
            for (const wgt of (node.widgets || [])) {
                if (bOnly.includes(wgt.name)) {
                    if (isBatch) wgt.type = wgt._csyx_orig_type || wgt.type;
                    else { if (!wgt._csyx_orig_type) wgt._csyx_orig_type = wgt.type; wgt.type = "hidden"; }
                } else if (sOnly.includes(wgt.name)) {
                    if (!isBatch) wgt.type = wgt._csyx_orig_type || wgt.type;
                    else { if (!wgt._csyx_orig_type) wgt._csyx_orig_type = wgt.type; wgt.type = "hidden"; }
                }
            }
            adjustHeight(node);
        }

        const origCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function() {
            if (origCreated) origCreated.apply(this, arguments); const node = this;
            setTimeout(() => {
                for (const wgt of (node.widgets || [])) wgt._csyx_orig_type = wgt.type;
                const bt = node.widgets?.find(w => w.name === "批量模式");
                if (bt) {
                    const oc = bt.callback;
                    bt.callback = function(v) { if (oc) oc.call(this, v); updateWidgetVisibility(node); };
                }
                const as = node.widgets?.find(w => w.name === "音频");
                if (as) {
                    const oc2 = as.callback;
                    as.callback = function(v) {
                        if (oc2) oc2.call(this, v);
                        if (v && v !== "无音频文件") {
                            const src = api.apiURL("/view?" + new URLSearchParams({ filename: v, subfolder: "", type: "input" }).toString());
                            ensureAudioWidget(node); setAudioSrc(node, src);
                        }
                    };
                }
                ensureUploadButton(node); ensureAudioWidget(node); enableDragDrop(node); updateWidgetVisibility(node);
            }, 50);
        };

        const origExec = nodeType.prototype.onExecuted;
        nodeType.prototype.onExecuted = function(message) {
            if (origExec) origExec.apply(this, arguments); if (!message) return;
            if (message.actual_index !== undefined) {
                const w = this.widgets?.find(w => w.name === "音频编号");
                if (w) w.value = message.actual_index[0];
            }
            ensureUploadButton(this); ensureAudioWidget(this);
            adjustHeight(this);
        };

        const origConf = nodeType.prototype.onConfigure;
        nodeType.prototype.onConfigure = function(config) {
            if (origConf) origConf.apply(this, arguments); const node = this;
            setTimeout(() => {
                for (const wgt of (node.widgets || [])) { if (!wgt._csyx_orig_type) wgt._csyx_orig_type = wgt.type; }
                ensureUploadButton(node); ensureAudioWidget(node); updateWidgetVisibility(node);
                if (node.properties?._csyx_audio_src) setAudioSrc(node, node.properties._csyx_audio_src);
                adjustHeight(node);
            }, 300);
        };

        const origDraw = nodeType.prototype.onDrawForeground;
        nodeType.prototype.onDrawForeground = function(ctx) {
            if (origDraw) origDraw.apply(this, arguments);
            const el = this._csyx_audio; const src = this.properties?._csyx_audio_src;
            if (!el || !src) return;
            if (!el.src || el.src === "" || el.src === location.href) { el.src = src; el.load(); }
        };

        // --- 节点删除时清理 ---
        const origRemoved = nodeType.prototype.onRemoved;
        nodeType.prototype.onRemoved = function() {
            if (origRemoved) origRemoved.apply(this, arguments);
            if (this._csyx_audio) {
                this._csyx_audio.pause();
                this._csyx_audio.removeAttribute("src");
                this._csyx_audio.load();
                this._csyx_audio.remove();
                this._csyx_audio = null;
            }
            this._csyx_audio_widget = null;
            this._csyx_upload_btn = null;
            this._csyx_dragdrop = false;
        };
    }
});
