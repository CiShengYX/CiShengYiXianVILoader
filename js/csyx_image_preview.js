
import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

app.registerExtension({
    name: "CsShengYiXian.ImageLoader",
    async beforeRegisterNodeDef(nodeType, nodeData, appInstance) {
        if (nodeData.name !== "B站-此生已陷-图片加载节点") return;

        var PAD = 14;
        var GAP = 4;
        var BOTTOM_PAD = 16;

        /* ---- 纯 Canvas 绘制方案：不用 DOM widget，图片直接画在 canvas 上，保证不溢出 ---- */

        function getNodeWidth(node) {
            return (node.size && node.size[0]) ? node.size[0] : 300;
        }

        function getImgH(node) {
            var w = getNodeWidth(node);
            var ar = (node._csyx_img_ar && node._csyx_img_ar > 0) ? node._csyx_img_ar : (4 / 3);
            return Math.max(80, Math.floor((w - PAD * 2) / ar));
        }

        function adjustHeight(node) {
            if (!node) return;
            var w = getNodeWidth(node);
            var imgH = getImgH(node);
            if (!isFinite(imgH) || imgH < 80) imgH = 200;

            // 找最后一个可见 widget 的 bottom 位置
            var titleH = 26;
            if (typeof LiteGraph !== "undefined" && LiteGraph.NODE_TITLE_HEIGHT) {
                titleH = LiteGraph.NODE_TITLE_HEIGHT;
            }
            var lastBottom = titleH;
            var ws = node.widgets || [];
            for (var i = 0; i < ws.length; i++) {
                var wg = ws[i];
                if (!wg || wg.type === "hidden") continue;
                if (typeof wg.last_y === "number") {
                    var wh = (wg.computedHeight && wg.computedHeight > 0) ? wg.computedHeight : 22;
                    lastBottom = Math.max(lastBottom, wg.last_y + wh);
                }
            }
            var totalH = lastBottom + imgH + BOTTOM_PAD;
            if (!isFinite(totalH) || totalH < 100) totalH = 300;

            // 只在高度变化时调用 setSize，避免无限循环
            var curH = node.size ? node.size[1] : 0;
            if (Math.abs(curH - totalH) > 2) {
                node.setSize([w, totalH]);
            }
            if (node.graph && node.graph.setDirtyCanvas) node.graph.setDirtyCanvas(true, true);
        }

        /* 加载图片（仅用隐藏 <img> 预加载，实际绘制在 onDrawForeground 中） */
        function doLoadImage(node, filename, subfolder, type) {
            try {
                if (!node || !filename) return;
                var src = api.apiURL("/view?" + new URLSearchParams({
                    filename: filename,
                    subfolder: subfolder || "",
                    type: type || "input"
                }).toString());
                node.properties = node.properties || {};
                node.properties._csyx_img_src = src;
                node.properties._csyx_img_fname = filename;
                node.properties._csyx_img_subfolder = subfolder || "";
                node.properties._csyx_img_type = type || "input";

                // 用隐藏 img 预加载
                var img = new Image();
                img.onload = function() {
                    node._csyx_img_w = img.naturalWidth;
                    node._csyx_img_h = img.naturalHeight;
                    node._csyx_img_ar = img.naturalWidth / img.naturalHeight;
                    node._csyx_img_loaded = img;
                    node.previewMediaType = "image";
                    node.images = [{ filename: node.properties._csyx_img_fname || "", subfolder: node.properties._csyx_img_subfolder || "", type: node.properties._csyx_img_type || "input" }];
                    adjustHeight(node);
                };
                img.onerror = function() {
                    node._csyx_img_ar = 4 / 3;
                    adjustHeight(node);
                };
                img.src = src;
            } catch(e) { console.error("[csyx] loadImage error:", e); }
        }

        /* 拖拽文件上传 — 扩展名 + MIME 双判断 */
        function enableDragDrop(node) {
            if (node._csyx_dragdrop) return;
            node._csyx_dragdrop = true;
            const IMG_EXT = new Set([".png",".jpg",".jpeg",".webp",".bmp",".tiff",".tif",".gif",".ico",".jfif",".ppm",".pgm",".svg",".heic",".heif",".avif",".psd",".raw",".dng"]);

            function isImageFile(file) {
                if (file.type && file.type.startsWith("image/")) return true;
                return IMG_EXT.has("." + file.name.split(".").pop().toLowerCase());
            }

            node.onDragOver = function(e) {
                const types = e?.dataTransfer?.types || [];
                return types.includes("Files");
            };

            node.onDragDrop = async function(e) {
                if (!e?.dataTransfer?.types?.includes("Files")) return false;
                const files = e.dataTransfer.files;
                if (!files || !files.length) return false;

                for (let i = 0; i < files.length; i++) {
                    const file = files[i];
                    if (!isImageFile(file)) continue;
                    try {
                        const body = new FormData();
                        body.append("image", file);
                        body.append("subfolder", "");
                        body.append("type", "input");
                        const resp = await api.fetchApi("/upload/image", { method: "POST", body });
                        if (resp.status !== 200) throw new Error("status " + resp.status);
                        const data = await resp.json();
                        const fname = data.name;
                        const ws = node.widgets || [];
                        const iw = ws.find(w => w.name === "图片");
                        if (iw && iw.options) {
                            try {
                                const lr = await api.fetchApi("/csyx/image_list", { method: "GET" });
                                if (lr.status === 200) iw.options.values = (await lr.json()).files;
                            } catch(_) { /* fallback: push manually */ }
                            if (!iw.options.values || !iw.options.values.includes(fname)) {
                                if (!iw.options.values) iw.options.values = [];
                                iw.options.values.push(fname);
                                iw.options.values.sort();
                            }
                            iw.value = fname;
                        }
                        doLoadImage(node, fname, "", "input");
                    } catch(err) {
                        console.error("[csyx] drag-drop upload error:", err);
                    }
                }
                return true;
            };
        }

        /* 上传按钮 */
        function ensureUploadBtn(node) {
            if (node._csyx_upload_btn) return;
            try {
                var bw = node.addWidget("button", "选择图片上传", null, function() {
                    var fi = document.createElement("input");
                    fi.type = "file"; fi.accept = "image/*";
                    fi.onchange = function() {
                        if (!fi.files || !fi.files.length) return;
                        var body = new FormData();
                        body.append("image", fi.files[0]);
                        body.append("subfolder", "");
                        body.append("type", "input");
                        api.fetchApi("/upload/image", { method: "POST", body }).then(function(resp) {
                            if (resp.status !== 200) throw new Error("status " + resp.status);
                            return resp.json();
                        }).then(function(data) {
                            var fname = data.name;
                            var ws = node.widgets || [];
                            var iw = null;
                            for (var j = 0; j < ws.length; j++) { if (ws[j].name === "图片") { iw = ws[j]; break; } }
                            if (iw && iw.options) {
                                api.fetchApi("/csyx/image_list", { method: "GET" }).then(function(lr) {
                                    if (lr.status === 200) return lr.json();
                                    return { files: [fname] };
                                }).then(function(jd) {
                                    if (jd && jd.files) iw.options.values = jd.files;
                                    iw.value = fname;
                                });
                            }
                            doLoadImage(node, fname, "", "input");
                        }).catch(function(e) {
                            console.error("[csyx] upload error:", e);
                        });
                    };
                    fi.click();
                });
                node._csyx_upload_btn = bw;
            } catch(e) { console.error("[csyx] ensureUploadBtn error:", e); }
        }

        /* 批量/单文件模式切换 */
        function syncVisibility(node) {
            try {
                var ws = node.widgets || [];
                var bt = null;
                for (var i = 0; i < ws.length; i++) { if (ws[i].name === "批量模式") { bt = ws[i]; break; } }
                var isBatch = bt ? bt.value : false;
                for (var i = 0; i < ws.length; i++) {
                    var wgt = ws[i];
                    if (wgt.name === "文件夹路径" || wgt.name === "图片编号" || wgt.name === "索引模式") {
                        if (isBatch) { wgt.type = wgt._csyx_ot || wgt.type; }
                        else { if (!wgt._csyx_ot) wgt._csyx_ot = wgt.type; wgt.type = "hidden"; }
                    } else if (wgt.name === "图片" || wgt.name === "选择图片上传") {
                        if (!isBatch) { wgt.type = wgt._csyx_ot || wgt.type; }
                        else { if (!wgt._csyx_ot) wgt._csyx_ot = wgt.type; wgt.type = "hidden"; }
                    }
                }
                requestAnimationFrame(function() { adjustHeight(node); });
            } catch(e) { console.error("[csyx] syncVisibility error:", e); }
        }

        // ========== 生命周期 ==========

        var _onCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function() {
            if (_onCreated) _onCreated.apply(this, arguments);
            var nd = this;
            setTimeout(function() {
                try {
                    var ws = nd.widgets || [];
                    for (var i = 0; i < ws.length; i++) { ws[i]._csyx_ot = ws[i].type; }
                    var bt = null;
                    for (var i = 0; i < ws.length; i++) { if (ws[i].name === "批量模式") { bt = ws[i]; break; } }
                    if (bt) {
                        var _oc = bt.callback;
                        bt.callback = function(v) { if (_oc) _oc.call(this, v); syncVisibility(nd); };
                    }
                    var is = null;
                    for (var i = 0; i < ws.length; i++) { if (ws[i].name === "图片") { is = ws[i]; break; } }
                    if (is) {
                        var _oc2 = is.callback;
                        is.callback = function(v) {
                            if (_oc2) _oc2.call(this, v);
                            if (v && v !== "无图片文件") doLoadImage(nd, v, "", "input");
                        };
                    }
                    ensureUploadBtn(nd);
                    enableDragDrop(nd);
                    syncVisibility(nd);
                } catch(e) { console.error("[csyx] onCreated error:", e); }
            }, 50);
        };

        var _onResize = nodeType.prototype.onResize;
        nodeType.prototype.onResize = function() {
            if (_onResize) _onResize.apply(this, arguments);
            if (this._csyx_resizing) return;
            this._csyx_resizing = true;
            var self = this;
            setTimeout(function() {
                try { adjustHeight(self); } catch(e) {}
                self._csyx_resizing = false;
            }, 10);
        };

        var _onExec = nodeType.prototype.onExecuted;
        nodeType.prototype.onExecuted = function(msg) {
            if (_onExec) _onExec.apply(this, arguments);
            if (!msg) return;
            try {
                if (msg.actual_index !== undefined) {
                    var ws = this.widgets || [];
                    for (var i = 0; i < ws.length; i++) {
                        if (ws[i].name === "图片编号") { ws[i].value = msg.actual_index[0]; break; }
                    }
                }
                ensureUploadBtn(this);
                if (msg.images && msg.images.length > 0) {
                    var im = msg.images[0];
                    doLoadImage(this, im.filename, im.subfolder, im.type);
                } else if (msg.preview_image && msg.preview_image.length > 0) {
                    var pi = msg.preview_image[0];
                    doLoadImage(this, pi.filename, pi.subfolder, pi.type);
                }
            } catch(e) { console.error("[csyx] onExecuted error:", e); }
        };

        var _onConf = nodeType.prototype.onConfigure;
        nodeType.prototype.onConfigure = function(cfg) {
            if (_onConf) _onConf.apply(this, arguments);
            var nd = this;
            setTimeout(function() {
                try {
                    var ws = nd.widgets || [];
                    for (var i = 0; i < ws.length; i++) { if (!ws[i]._csyx_ot) ws[i]._csyx_ot = ws[i].type; }
                    ensureUploadBtn(nd);
                    syncVisibility(nd);
                    if (nd.properties && nd.properties._csyx_img_fname) {
                        doLoadImage(nd,
                            nd.properties._csyx_img_fname || "",
                            nd.properties._csyx_img_subfolder || "",
                            nd.properties._csyx_img_type || "input");
                    }
                } catch(e) { console.error("[csyx] onConfigure error:", e); }
            }, 300);
        };

        /* onDrawForeground：纯 Canvas 绘制图片 + 分辨率文字，完全在节点边界内 */
        var _onDraw = nodeType.prototype.onDrawForeground;
        nodeType.prototype.onDrawForeground = function(ctx) {
            if (_onDraw) _onDraw.apply(this, arguments);

            // 没有加载好的图片就不画
            var img = this._csyx_img_loaded;
            if (!img || !img.complete || img.naturalWidth <= 0) return;

            var nodeW = this.size ? this.size[0] : 300;
            var imgH = getImgH(this);
            if (!isFinite(imgH) || imgH < 80) imgH = 200;

            // 找最后一个可见 widget 的 bottom 作为图片绘制起点
            var drawY = 26;
            var ws = this.widgets || [];
            for (var i = 0; i < ws.length; i++) {
                var wg = ws[i];
                if (!wg || wg.type === "hidden") continue;
                if (typeof wg.last_y === "number") {
                    var wh = (wg.computedHeight && wg.computedHeight > 0) ? wg.computedHeight : 22;
                    drawY = Math.max(drawY, wg.last_y + wh + GAP);
                }
            }

            var drawX = PAD;
            var drawW = nodeW - PAD * 2;
            var drawH = imgH;

            // 圆角裁剪区域
            ctx.save();
            ctx.beginPath();
            var r = 4;
            ctx.moveTo(drawX + r, drawY);
            ctx.lineTo(drawX + drawW - r, drawY);
            ctx.quadraticCurveTo(drawX + drawW, drawY, drawX + drawW, drawY + r);
            ctx.lineTo(drawX + drawW, drawY + drawH - r);
            ctx.quadraticCurveTo(drawX + drawW, drawY + drawH, drawX + drawW - r, drawY + drawH);
            ctx.lineTo(drawX + r, drawY + drawH);
            ctx.quadraticCurveTo(drawX, drawY + drawH, drawX, drawY + drawH - r);
            ctx.lineTo(drawX, drawY + r);
            ctx.quadraticCurveTo(drawX, drawY, drawX + r, drawY);
            ctx.closePath();
            ctx.clip();

            // 背景
            ctx.fillStyle = "#1a1a1a";
            ctx.fillRect(drawX, drawY, drawW, drawH);

            // object-fit: contain 方式绘制图片
            var imgAr = img.naturalWidth / img.naturalHeight;
            var dx = drawX, dy = drawY, dw = drawW, dh = drawH;
            if (imgAr > drawW / drawH) {
                dh = drawW / imgAr;
                dy = drawY + (drawH - dh) / 2;
            } else {
                dw = drawH * imgAr;
                dx = drawX + (drawW - dw) / 2;
            }
            try { ctx.drawImage(img, dx, dy, dw, dh); } catch(e) {}

            // 恢复裁剪，分辨率文字画在节点底部（裁剪区域外）
            ctx.restore();

            // 分辨率文字：显示在节点底部
            if (this._csyx_img_w && this._csyx_img_h) {
                var nodeH = this.size ? this.size[1] : 300;
                ctx.save();
                ctx.fillStyle = "#888";
                ctx.font = "11px sans-serif";
                ctx.textAlign = "center";
                ctx.textBaseline = "bottom";
                ctx.fillText(this._csyx_img_w + " x " + this._csyx_img_h, nodeW / 2, nodeH - 8);
                ctx.restore();
            }
        };
    }
});
