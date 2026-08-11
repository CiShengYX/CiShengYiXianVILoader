import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const sourcePath = path.join(here, "..", "js", "csyx_media_common.js");
const imagePreviewPath = path.join(here, "..", "js", "csyx_image_preview.js");
const audioPreviewPath = path.join(here, "..", "js", "csyx_audio_preview.js");
let source = fs.readFileSync(sourcePath, "utf8");
source = source.replace(/import \{ api \} from [^;]+;/, "");
source = source.replaceAll("export ", "");
source += "\nglobalThis.__exports = { setWidgetVisible, setDOMWidgetHeight, ensureNodeHeight, installModeVisibility, descriptorUrl, dataTransferFiles, dataTransferMayContainFiles, matchesNodeClass, messageMatchesMode };";

const context = {
    api: { apiURL: (value) => `/base${value}` },
    requestAnimationFrame: (callback) => callback(),
    URLSearchParams,
    FormData: class {},
    document: {},
    console,
};
vm.createContext(context);
vm.runInContext(source, context, { filename: sourcePath });
const helpers = context.__exports;

const originalCompute = () => [120, 20];
const item = { type: "combo", computeSize: originalCompute };
helpers.setWidgetVisible(item, false);
assert.equal(item.hidden, true);
assert.equal(item.type, "hidden");
assert.deepEqual(Array.from(item.computeSize()), [0, -4]);
helpers.setWidgetVisible(item, true);
assert.equal(item.hidden, false);
assert.equal(item.type, "combo");
assert.equal(item.computeSize, originalCompute);

const domWidget = {};
helpers.setDOMWidgetHeight(domWidget, 123, 200);
assert.equal(domWidget.computedHeight, 123);
assert.deepEqual({ ...domWidget.computeLayoutSize() }, { minHeight: 123, maxHeight: 123, minWidth: 200 });

const sizedNode = {
    size: [300, 100],
    computeSize: () => [300, 250],
    setSize(value) { this.size = value; },
};
helpers.ensureNodeHeight(sizedNode);
assert.equal(sizedNode.size[0], 300);
assert.equal(sizedNode.size[1], 250);

const node = {
    widgets: [
        { name: "批量模式", value: false, type: "toggle" },
        { name: "文件夹路径", type: "text" },
        { name: "视频", type: "combo" },
    ],
    graph: { setDirtyCanvas() {} },
};
const apply = helpers.installModeVisibility(node, ["文件夹路径"], ["视频"]);
assert.equal(node.widgets[1].hidden, true);
assert.equal(node.widgets[2].hidden, false);
for (let index = 0; index < 5; index++) {
    node.widgets[0].value = true;
    apply();
    assert.equal(node.widgets[1].hidden, false);
    assert.equal(node.widgets[2].hidden, true);
    node.widgets[0].value = false;
    apply();
    assert.equal(node.widgets[1].hidden, true);
    assert.equal(node.widgets[2].hidden, false);
}

const url = helpers.descriptorUrl({ filename: "a b.mp4", subfolder: "中文", type: "input" });
assert.match(url, /^\/base\/view\?/);
assert.match(url, /filename=a\+b.mp4/);

const droppedVideo = { name: "clip.mp4", type: "video/mp4" };
assert.deepEqual(Array.from(helpers.dataTransferFiles({ files: [droppedVideo] })), [droppedVideo]);
assert.deepEqual(
    Array.from(helpers.dataTransferFiles({ items: [{ kind: "file", getAsFile: () => droppedVideo }] })),
    [droppedVideo],
);
assert.equal(helpers.dataTransferMayContainFiles({ types: ["Files"] }), true);
assert.equal(helpers.dataTransferMayContainFiles({ files: [], items: [{ kind: "file", type: "" }] }), true);
assert.equal(helpers.dataTransferMayContainFiles({ types: ["text/plain"] }), false);

assert.equal(helpers.matchesNodeClass({ ComfyClass: "目标节点" }, {}, "目标节点"), true);
assert.equal(helpers.matchesNodeClass({}, { name: "目标节点" }, "目标节点"), true);
assert.equal(helpers.matchesNodeClass({ comfyClass: "其他节点" }, {}, "目标节点"), false);
const modeNode = { widgets: [{ name: "批量模式", value: true }] };
assert.equal(helpers.messageMatchesMode(modeNode, { batch_mode: [true] }), true);
assert.equal(helpers.messageMatchesMode(modeNode, { batch_mode: [false] }), false);
assert.equal(helpers.messageMatchesMode(modeNode, {}), true);
assert.match(source, /response\.status === 413/);

const imagePreviewSource = fs.readFileSync(imagePreviewPath, "utf8");
assert.match(imagePreviewSource, /function usableImageSelection/);
assert.match(imagePreviewSource, /showEmptyPreview\(node\)/);
assert.match(imagePreviewSource, /empty\.textContent = "暂无图片预览"/);
assert.doesNotMatch(imagePreviewSource, /预览失败：/);
assert.doesNotMatch(imagePreviewSource, /图片预览失败/);
assert.match(imagePreviewSource, /image\.style\.cssText = .*display:none/);

assert.match(imagePreviewSource, /function acceptsImageDrag/);
assert.match(imagePreviewSource, /dataTransferMayContainFiles\(event\?\.dataTransfer\)/);
assert.match(imagePreviewSource, /panel\.addEventListener\("drop"/);
assert.match(imagePreviewSource, /const originalDragDrop = node\.onDragDrop/);

const audioPreviewSource = fs.readFileSync(audioPreviewPath, "utf8");
assert.match(audioPreviewSource, /function acceptsAudioDrag/);
assert.match(audioPreviewSource, /dataTransferMayContainFiles\(event\?\.dataTransfer\)/);
assert.match(audioPreviewSource, /panel\.addEventListener\("drop"/);
assert.match(audioPreviewSource, /const originalDragDrop = node\.onDragDrop/);

console.log("frontend common tests: ok");
