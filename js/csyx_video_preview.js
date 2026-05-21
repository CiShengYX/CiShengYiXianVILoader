
import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

document.addEventListener("visibilitychange", () => {
    if (document.hidden) return;
    document.querySelectorAll("video[data-csyx]").forEach(v => {
        if (v.src && v.paused && v._csyx_should_play) v.play().catch(() => {});
    });
});

function _w(node, name) { return (node.widgets || []).find(w => w.name === name); }
function _wv(node, name, fb) { const w = _w(node, name); return w ? Number(w.value) : (fb || 0); }
function _ws(node, name, val) { const w = _w(node, name); if (w) w.value = val; }

app.registerExtension({
    name: "B站-此生已陷.视频加载",
    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== "B站-此生已陷-视频加载节点") return;

        function fwd(e) {
            e.preventDefault(); e.stopPropagation();
            const cvs = app?.canvas?.canvas;
            if (!cvs) return;
            cvs.dispatchEvent(e instanceof WheelEvent ? new WheelEvent(e.type, e) : new MouseEvent(e.type, e));
        }
        function viewUrl(fname, type) {
            return api.apiURL("/view?filename=" + encodeURIComponent(fname)
                + "&subfolder=&type=" + encodeURIComponent(type || "input")
                + "&format=video%2Fmp4");
        }

        // ============================================================
        // 单一容器 = 视频 + 编辑控件
        // ============================================================
        function ensurePanel(node) {
            if (node._panel) return;

            const ct = document.createElement("div");
            ct.style.cssText = "width:100%;pointer-events:auto;display:flex;flex-direction:column;gap:2px;";

            // --- 视频 ---
            const video = document.createElement("video");
            video.setAttribute("data-csyx", "1");
            video.loop = false; video.autoplay = false; video.playsInline = true;
            video.muted = true; video.crossOrigin = "anonymous";
            video.style.cssText = "width:100%;display:block;background:#000;objectFit:contain;outline:none;border:none;border-radius:4px;";

            video.addEventListener("loadedmetadata", () => {
                if (video.videoWidth && video.videoHeight) node._ar = video.videoWidth / video.videoHeight;
                refreshPanel(node);
                resizeNode(node);
            });
            video.addEventListener("timeupdate", () => {
                checkRangeEnd(node);
                refreshControls(node);
            });
            video.addEventListener("seeked", () => refreshControls(node));
            video.addEventListener("play", () => refreshControls(node));
            video.addEventListener("pause", () => refreshControls(node));
            ["wheel"].forEach(ev => video.addEventListener(ev, fwd, { passive: false }));
            ["mousedown","mouseup","click","dblclick"].forEach(ev => video.addEventListener(ev, fwd));
            video.addEventListener("contextmenu", e => {
                e.preventDefault(); e.stopPropagation();
                app?.canvas?.processContextMenu(node, e);
            });
            video.addEventListener("dblclick", e => { e.preventDefault(); e.stopPropagation(); }, true);
            ct.appendChild(video);

            // --- 控件栏：播放 | 帧计数器 | 进度条 ---
            const bar = document.createElement("div");
            bar.style.cssText = "display:flex;align-items:center;gap:5px;padding:0;height:20px;";

            const playBtn = document.createElement("button");
            playBtn.textContent = "▶"; playBtn.title = "播放/暂停";
            playBtn.style.cssText = "width:26px;height:20px;padding:0;background:var(--comfy-input-bg);color:var(--input-text);border:1px solid var(--border-color);border-radius:3px;cursor:pointer;font-size:11px;line-height:1;flex-shrink:0;";

            const fLbl = document.createElement("div");
            fLbl.style.cssText = "font-size:11px;opacity:0.90;white-space:nowrap;min-width:64px;text-align:center;flex-shrink:0;";

            // 进度条：底色灰 → 范围蓝 → 进度白 → 起始/结束标记
            const pWrap = document.createElement("div");
            pWrap.style.cssText = "position:relative;flex:1;height:16px;cursor:pointer;min-width:40px;";

            const track = document.createElement("div");
            track.style.cssText = "position:absolute;left:0;right:0;top:6px;height:5px;background:rgba(255,255,255,0.10);border-radius:999px;overflow:hidden;";
            const range = document.createElement("div");
            range.style.cssText = "position:absolute;top:0;height:100%;left:0;width:100%;background:rgba(80,160,255,0.30);";
            const prog = document.createElement("div");
            prog.style.cssText = "position:absolute;left:0;top:0;height:100%;width:0%;background:rgba(255,255,255,0.70);";

            const sMkr = document.createElement("div");
            sMkr.style.cssText = "position:absolute;top:0;width:3px;height:16px;background:#6cf;border-radius:2px;transform:translateX(-1.5px);pointer-events:none;";
            sMkr.title = "起始帧";
            const eMkr = document.createElement("div");
            eMkr.style.cssText = "position:absolute;top:0;width:3px;height:16px;background:#f96;border-radius:2px;transform:translateX(-1.5px);pointer-events:none;";
            eMkr.title = "结束帧";

            track.appendChild(range); track.appendChild(prog);
            pWrap.appendChild(track); pWrap.appendChild(sMkr); pWrap.appendChild(eMkr);
            bar.appendChild(playBtn); bar.appendChild(fLbl); bar.appendChild(pWrap);
            ct.appendChild(bar);

            // --- 按钮行 ---
            const btns = document.createElement("div");
            btns.style.cssText = "display:flex;gap:3px;";
            const btn = (lbl, tip) => {
                const b = document.createElement("button"); b.textContent = lbl; b.title = tip;
                b.style.cssText = "flex:1;min-width:56px;padding:3px 0;background:var(--comfy-input-bg);color:var(--input-text);border:1px solid var(--border-color);border-radius:3px;cursor:pointer;font-size:11px;";
                return b;
            };
            const setS = btn("设为起始", "将当前帧设为起始帧");
            const setE = btn("设为结束", "将当前帧设为结束帧");
            const rst = btn("重置范围", "清除帧范围限制");
            btns.appendChild(setS); btns.appendChild(setE); btns.appendChild(rst);
            ct.appendChild(btns);

            // --- 信息行 ---
            const info = document.createElement("div");
            info.style.cssText = "font-size:10px;line-height:1.3;opacity:0.80;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;";
            ct.appendChild(info);

            // --- 注册 DOM widget ---
            const w = node.addDOMWidget("csyx_panel", "custom", ct, {
                serialize: false, hideOnZoom: false,
                getValue() { return null; }, setValue() {}
            });
            w.computeSize = function(wd) {
                const cw = Math.max(wd, 460);
                const vh = Math.max(200, (cw - 16) / (node._ar || 16/9));
                return [cw, vh + 62];
            };

            node._panel = ct; node._pw = w; node._v = video; node._ar = 16/9;
            node._pBtn = playBtn; node._fLbl = fLbl; node._pWrap = pWrap;
            node._range = range; node._prog = prog; node._sMkr = sMkr; node._eMkr = eMkr;
            node._info = info;

            // --- 事件 ---
            playBtn.onclick = e => {
                e.preventDefault(); e.stopPropagation();
                if (!video.src) return;
                const { fps, sf, ef } = getRange(node);
                if (video.paused) {
                    const cf = Math.round((video.currentTime || 0) * fps);
                    // 如果当前在范围外或已播完，跳回起始帧
                    if (cf < sf || cf >= ef) video.currentTime = sf / Math.max(1, fps);
                    video.muted = false;
                    video.play();
                } else {
                    video.pause();
                }
                refreshControls(node);
            };

            setS.onclick = () => {
                if (!video.src) return;
                const fps = dispFps(node);
                const cf = Math.max(0, Math.round((video.currentTime || 0) * fps));
                _ws(node, "起始帧", cf);
                video.currentTime = cf / Math.max(1, fps);
                refreshPanel(node);
            };
            setE.onclick = () => {
                if (!video.src) return;
                const fps = dispFps(node);
                const cf = Math.max(0, Math.round((video.currentTime || 0) * fps));
                const sf = _wv(node, "起始帧", 0);
                _ws(node, "帧数读取上限", Math.max(0, cf - sf));
                refreshPanel(node);
            };
            rst.onclick = () => {
                _ws(node, "起始帧", 0); _ws(node, "帧数读取上限", 0);
                if (video.src) video.currentTime = 0;
                refreshPanel(node);
            };

            pWrap.addEventListener("pointerdown", e => {
                if (!video.src) return;
                const wasPlaying = !video.paused;
                video.pause();
                e.preventDefault(); e.stopPropagation();
                const seek = ev => {
                    const r = pWrap.getBoundingClientRect();
                    if (!r.width) return;
                    const pct = Math.max(0, Math.min(1, (ev.clientX - r.left) / r.width));
                    const { fps, total } = getRange(node);
                    video.currentTime = Math.round(total * pct) / Math.max(1, fps);
                    refreshControls(node);
                };
                seek(e);
                const mv = me => seek(me);
                const up = () => {
                    pWrap.removeEventListener("pointermove", mv);
                    pWrap.removeEventListener("pointerup", up);
                    pWrap.removeEventListener("pointercancel", up);
                    // 拖拽结束后恢复播放状态
                    if (wasPlaying) { video.muted = false; video.play(); }
                };
                pWrap.addEventListener("pointermove", mv);
                pWrap.addEventListener("pointerup", up);
                pWrap.addEventListener("pointercancel", up);
            });

            refreshPanel(node);
        }

        function loadVideo(node, src) {
            if (!node._v || !src) return;
            node.properties = node.properties || {};
            node.properties._src = src;
            const el = node._v;
            el.src = src; el.muted = true; el.load();
            el._csyx_should_play = true;
            el.play().catch(() => {});
        }

        // ============================================================
        // 帧范围 / 播完即停
        // ============================================================
        function dispFps(node) {
            const ff = _wv(node, "强制帧率", 0);
            return ff > 0 ? ff : (node._vfps || 30);
        }
        function getRange(node) {
            const fps = dispFps(node);
            const el = node._v;
            const dur = (el && Number.isFinite(el.duration)) ? el.duration : 0;
            const total = Math.max(1, Math.round(dur * fps));
            const sf = Math.max(0, _wv(node, "起始帧", 0));
            const fc = Math.max(0, _wv(node, "帧数读取上限", 0));
            const ef = fc > 0 ? Math.min(total, sf + fc) : total;
            return { fps, total, sf, ef };
        }
        function checkRangeEnd(node) {
            const el = node._v; if (!el || el.paused) return;
            const { fps, sf, ef } = getRange(node);
            const cf = Math.round((el.currentTime || 0) * fps);
            // 到达结束帧 → 暂停（仅播一次，不重复）
            if (cf >= ef) {
                el.pause();
                el.currentTime = ef / Math.max(1, fps);
            }
        }

        // ============================================================
        // UI 刷新
        // ============================================================
        function refreshControls(node) {
            const { fps, total, sf, ef } = getRange(node);
            const el = node._v;
            const cf = el ? Math.max(0, Math.round((el.currentTime || 0) * fps)) : 0;
            const hasRange = _wv(node, "帧数读取上限", 0) > 0;

            // 播放按钮
            if (node._pBtn) {
                if (el && !el.paused) {
                    node._pBtn.textContent = "Ⅱ";
                } else if (el && cf >= ef - 1) {
                    node._pBtn.textContent = "↺";  // 已播完，可重播
                } else {
                    node._pBtn.textContent = "▶";
                }
            }
            // 帧计数器
            if (node._fLbl) node._fLbl.textContent = `${cf}/${total}`;

            // 进度条：有范围时前后灰、中间蓝；无范围时全蓝
            if (hasRange) {
                const sp = total > 0 ? (sf / total) * 100 : 0;
                const ep = total > 0 ? (ef / total) * 100 : 100;
                if (node._range) { node._range.style.left = sp + "%"; node._range.style.width = Math.max(0, ep - sp) + "%"; }
            } else {
                if (node._range) { node._range.style.left = "0%"; node._range.style.width = "100%"; }
            }
            const cp = total > 0 ? (cf / total) * 100 : 0;
            if (node._prog) node._prog.style.width = cp + "%";

            const sp2 = total > 0 ? (sf / total) * 100 : 0;
            const ep2 = total > 0 ? (ef / total) * 100 : 100;
            if (node._sMkr) node._sMkr.style.left = sp2 + "%";
            if (node._eMkr) node._eMkr.style.left = ep2 + "%";
            if (node._sMkr) node._sMkr.title = "起始: " + sf;
            if (node._eMkr) node._eMkr.title = "结束: " + ef;

            // 信息行
            const pn = node._info; if (!pn) return;
            const nm = (_w(node, "视频")?.value) || "";
            const vw = node._vw2 || (el?.videoWidth) || 0;
            const vh = node._vh2 || (el?.videoHeight) || 0;
            const cw = _wv(node, "自定义宽度", 0);
            const ch = _wv(node, "自定义高度", 0);
            const ow = cw > 0 ? cw : vw;
            const oh = ch > 0 ? ch : vh;

            let parts = [`${ow}x${oh}`, `${fps}fps`, `${cf}/${total}`];
            if (hasRange) parts.push(`范围 ${sf}-${ef}`);
            pn.textContent = (nm || "(未选择视频)") + " | " + parts.join(" | ");
        }

        function refreshPanel(node) {
            refreshControls(node);
            resizeNode(node);
        }

        function resizeNode(node) {
            requestAnimationFrame(() => {
                const cw = Math.max(node.size?.[0] || 300, 460);
                let wh = 0;
                for (const w of (node.widgets || [])) {
                    if (w === node._pw) continue;
                    if (w.type === "hidden") continue;
                    wh += (w.computedHeight || 22) + 4;
                }
                const hdr = (typeof LiteGraph !== "undefined" && LiteGraph.NODE_TITLE_HEIGHT) || 26;
                const vh = Math.max(200, (cw - 16) / (node._ar || 16/9));
                if (node._pw) node._pw.computedHeight = vh + 62;
                node.setSize([cw, hdr + wh + vh + 62 + 8]);
                app?.graph?.setDirtyCanvas?.(true, true);
            });
        }

        // ============================================================
        // 批量模式
        // ============================================================
        function toggleBatch(node) {
            const bt = _w(node, "批量模式");
            const isBatch = bt ? bt.value : false;
            for (const w of (node.widgets || [])) {
                if (["文件夹路径","视频编号","索引模式"].includes(w.name)) {
                    if (isBatch) w.type = w._ot || w.type;
                    else { if (!w._ot) w._ot = w.type; w.type = "hidden"; }
                } else if (["视频","选择视频上传"].includes(w.name)) {
                    if (!isBatch) w.type = w._ot || w.type;
                    else { if (!w._ot) w._ot = w.type; w.type = "hidden"; }
                }
            }
            resizeNode(node);
        }

        // ============================================================
        // 拖拽上传
        // ============================================================
        function enableDragDrop(node) {
            if (node._dd) return; node._dd = true;
            const EXT = new Set([".mp4",".avi",".mov",".mkv",".wmv",".flv",".webm",".m4v",".mpg",".mpeg",".3gp",".ogv",".ogx",".ts",".m2ts",".m2t",".vob",".divx",".xvid",".rm",".rmvb",".asf",".f4v",".mts",".mxf",".mjpeg",".mjpg",".dat",".vro",".dav",".mod",".tod",".m2p",".m2v",".mp2",".mpv",".mpe",".m1v",".m1s",".264",".265",".h264",".hevc",".yuv",".nut",".m3u8"]);
            const isVid = f => {
                if (f.type && f.type.startsWith("video/")) return true;
                const parts = f.name.split(".");
                if (parts.length > 1) return EXT.has("." + parts.pop().toLowerCase());
                return true;  // 无后缀 → 放行，让后端 ffmpeg 判断
            };
            node.onDragOver = e => (e?.dataTransfer?.types || []).includes("Files");
            node.onDragDrop = async e => {
                if (!e?.dataTransfer?.types?.includes("Files")) return false;
                const f = e.dataTransfer.files[0];
                if (!f || !isVid(f)) return false;
                try {
                    const bd = new FormData(); bd.append("image", f); bd.append("subfolder", ""); bd.append("type", "input");
                    const r = await api.fetchApi("/upload/image", { method: "POST", body: bd });
                    if (r.status !== 200) throw new Error("status " + r.status);
                    const nm = (await r.json()).name;
                    const vw = _w(node, "视频");
                    if (vw?.options) {
                        try { const lr = await api.fetchApi("/csyx/video_list"); if (lr.status === 200) vw.options.values = (await lr.json()).files; } catch (_) {}
                        if (!vw.options.values.includes(nm)) { vw.options.values.push(nm); vw.options.values.sort(); }
                        vw.value = nm;
                    }
                    loadVideo(node, viewUrl(nm, "input"));
                } catch(err) { console.error("[CSYX] 拖拽上传失败:", err); }
                return true;
            };
        }

        // ============================================================
        // 上传按钮
        // ============================================================
        function ensureUploadBtn(node) {
            if (node._ubtn) return;
            const w = node.addWidget("button", "选择视频上传", null, () => {
                                const fi = document.createElement("input"); fi.type = "file"; fi.accept = "video/*,.mp4,.avi,.mov,.mkv,.wmv,.flv,.webm,.m4v,.mpg,.mpeg,.3gp,.ogv,.ogx,.ts,.m2ts,.m2t,.vob,.divx,.xvid,.rm,.rmvb,.asf,.f4v,.mts,.mxf,.mjpeg,.mjpg,.dat,.vro,.dav,.mod,.tod,.m2p,.m2v,.mp2,.mpv,.mpe,.m1v,.264,.265,.h264,.hevc,.yuv,.nut";
                fi.onchange = async () => {
                    if (!fi.files?.length) return;
                    try {
                        const bd = new FormData(); bd.append("image", fi.files[0]); bd.append("subfolder", ""); bd.append("type", "input");
                        const r = await api.fetchApi("/upload/image", { method: "POST", body: bd });
                        if (r.status === 200) {
                            const nm = (await r.json()).name;
                            const vw = _w(node, "视频");
                            if (vw) {
                                const lr = await api.fetchApi("/csyx/video_list");
                                if (lr.status === 200) vw.options.values = (await lr.json()).files || [nm];
                                else { if (!vw.options.values.includes(nm)) { vw.options.values.push(nm); vw.options.values.sort(); } }
                                vw.value = nm;
                            }
                            loadVideo(node, viewUrl(nm, "input"));
                        }
                    } catch(e) { console.error("[CSYX] 上传失败:", e); }
                };
                fi.click();
            });
            w._ot = w.type; node._ubtn = w;
        }

        // ============================================================
        // 生命周期
        // ============================================================
        const _onCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function() {
            if (_onCreated) _onCreated.apply(this, arguments);
            const node = this;
            setTimeout(() => {
                for (const w of (node.widgets || [])) w._ot = w.type;
                const bt = _w(node, "批量模式");
                if (bt) { const oc = bt.callback; bt.callback = function(v) { if (oc) oc.call(this, v); toggleBatch(node); }; }
                const vs = _w(node, "视频");
                if (vs) {
                    const oc2 = vs.callback;
                    vs.callback = function(v) {
                        if (oc2) oc2.call(this, v);
                        if (v && v !== "无视频文件") loadVideo(node, viewUrl(v, "input"));
                    };
                }
                for (const nm of ["起始帧","帧数读取上限","间隔","强制帧率","自定义宽度","自定义高度"]) {
                    const w = _w(node, nm); if (!w) continue;
                    const orig = w.callback;
                    w.callback = function(v) { if (orig) orig.call(this, v); refreshPanel(node); };
                }
                ensureUploadBtn(node);
                ensurePanel(node);
                enableDragDrop(node);
                toggleBatch(node);
                if (node.properties?._src) loadVideo(node, node.properties._src);
            }, 50);
        };

        const _onRemoved = nodeType.prototype.onRemoved;
        nodeType.prototype.onRemoved = function() {
            if (this._v) { this._v.pause(); this._v.removeAttribute("src"); this._v.load(); }
            if (_onRemoved) _onRemoved.apply(this, arguments);
        };

        const _onExec = nodeType.prototype.onExecuted;
        nodeType.prototype.onExecuted = function(msg) {
            if (_onExec) _onExec.apply(this, arguments);
            if (!msg) return;
            if (msg.actual_index !== undefined) {
                const w = _w(this, "视频编号");
                if (w) w.value = msg.actual_index[0];
            }
            ensureUploadBtn(this); ensurePanel(this);
            const load = info => {
                const src = viewUrl(info.filename, info.type || "input");
                this.properties = this.properties || {};
                this.properties._src = src;
                if (info.width) { this._vw2 = info.width; this._vh2 = info.height; }
                if (info.fps) this._vfps = info.fps;
                if (info.frames) this._vframes = info.frames;
                loadVideo(this, src);
            };
            if (msg.direct_preview?.length > 0) load(msg.direct_preview[0]);
            if (msg.video?.length > 0) { const v = msg.video[0]; load(typeof v === "string" ? { filename: v } : v); }
            setTimeout(() => refreshPanel(this), 400);
        };

        const _onConf = nodeType.prototype.onConfigure;
        nodeType.prototype.onConfigure = function(cfg) {
            if (_onConf) _onConf.apply(this, arguments);
            const node = this;
            setTimeout(() => {
                for (const w of (node.widgets || [])) { if (!w._ot) w._ot = w.type; }
                ensureUploadBtn(node); ensurePanel(node);
                toggleBatch(node);
                if (node.properties?._src) loadVideo(node, node.properties._src);
                resizeNode(node);
            }, 300);
        };

        const _onDraw = nodeType.prototype.onDrawForeground;
        nodeType.prototype.onDrawForeground = function(ctx) {
            if (_onDraw) _onDraw.apply(this, arguments);
            const el = this._v; const src = this.properties?._src;
            if (!el || !src) return;
            if (!el.src || el.src === "" || el.src === location.href) {
                el.src = src; el.load(); el._csyx_should_play = true; el.play().catch(() => {});
            }
        };

        const _onMenu = nodeType.prototype.getExtraMenuOptions;
        nodeType.prototype.getExtraMenuOptions = function(_, opts) {
            if (_onMenu) _onMenu.apply(this, arguments);
            const parts = [];
            if (this._vw2 && this._vh2) parts.push(this._vw2 + "x" + this._vh2);
            if (this._vfps) parts.push(this._vfps + "fps");
            if (this._vframes) parts.push(this._vframes + "帧");
            if (parts.length) opts.unshift({ content: parts.join("@"), disabled: true });
        };
    }
});
