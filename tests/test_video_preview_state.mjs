import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const scriptPath = path.join(here, "..", "js", "csyx_video_preview.js");
let source = fs.readFileSync(scriptPath, "utf8");

source = source
    .replace(/^import\s+\{\s*app\s*\}\s+from\s+"[^"]+";\s*/m, "")
    .replace(/import\s+\{[\s\S]*?\}\s+from\s+"\.\/csyx_media_common\.js";\s*/, "");
source += "\nglobalThis.__videoPreviewTest = { clampPreviewTime, requestSeek, applyPendingSeek, settleSeek, startWidgetFrameAtTime, frameCapAtTime };\n";

const animationFrames = new Map();
let nextAnimationFrame = 1;
const noop = () => {};
const context = {
    console,
    app: { registerExtension: noop },
    chooseFile: noop,
    dataTransferFiles: () => [],
    dataTransferMayContainFiles: () => false,
    descriptorUrl: () => "",
    ensureNodeHeight: noop,
    fetchJSON: noop,
    installModeVisibility: noop,
    mediaErrorText: () => "",
    numberValue: (_node, _name, fallback = 0) => fallback,
    refreshCombo: noop,
    scheduleLayout: noop,
    setDOMWidgetHeight: noop,
    setWidgetValue: noop,
    stopPointerPropagation: noop,
    uploadMedia: noop,
    widget: () => null,
    wrapWidgetCallback: noop,
    requestAnimationFrame(callback) {
        const id = nextAnimationFrame++;
        animationFrames.set(id, callback);
        return id;
    },
    cancelAnimationFrame(id) {
        animationFrames.delete(id);
    },
    setTimeout,
    clearTimeout,
    URL,
};
context.globalThis = context;
vm.createContext(context);
vm.runInContext(source, context, { filename: scriptPath });

const {
    clampPreviewTime,
    requestSeek,
    applyPendingSeek,
    settleSeek,
    startWidgetFrameAtTime,
    frameCapAtTime,
} = context.__videoPreviewTest;

function makeNode() {
    return {
        widgets: [],
        _csyxVideoInfo: { duration: 10, fps: 25, total_frames: 250 },
        _csyxVideo: {
            currentTime: 0,
            duration: 10,
            readyState: 0,
            seeking: false,
            paused: true,
        },
    };
}

assert.equal(clampPreviewTime(makeNode(), -3), 0);
assert.equal(clampPreviewTime(makeNode(), 12), 10);

{
    const range = {
        sourceFps: 25,
        outputFps: 25,
        duration: 10,
        startTime: 2,
        endTime: 8,
        skip: 10,
    };
    assert.equal(startWidgetFrameAtTime(range, 4), 90, "start handle did not account for skipped source frames");
    assert.equal(startWidgetFrameAtTime(range, 9), 189, "start handle crossed the end boundary");
    assert.equal(frameCapAtTime(range, 6), 100, "end handle did not convert time to output-frame cap");
    assert.equal(frameCapAtTime(range, 20), 200, "end handle exceeded media duration");
}

{
    const node = makeNode();
    requestSeek(node, 5, true);
    assert.equal(node._csyxPendingSeekTime, 5, "seek must be retained while metadata is unavailable");
    assert.equal(node._csyxVideo.currentTime, 0, "unready media must not be forced to seek early");

    node._csyxVideo.readyState = 1;
    assert.equal(applyPendingSeek(node), true);
    assert.equal(node._csyxVideo.currentTime, 5, "queued seek must apply after metadata loads");

    node._csyxVideo.readyState = 2;
    settleSeek(node);
    assert.equal(node._csyxPendingSeekTime, null, "completed seek must clear pending state");
}

{
    const node = makeNode();
    node._csyxVideo.readyState = 2;
    requestSeek(node, 2, false);
    requestSeek(node, 7, false);

    assert.equal(animationFrames.size, 1, "rapid pointer moves must coalesce into one animation frame");
    assert.equal(node._csyxVideo.currentTime, 0);

    const [[id, callback]] = animationFrames;
    animationFrames.delete(id);
    callback();
    assert.equal(node._csyxVideo.currentTime, 7, "coalesced seek must use the latest pointer position");
}

const frontendSource = fs.readFileSync(scriptPath, "utf8");
assert.match(frontendSource, /installBoundaryDrag\(startMarker, "start"\)/);
assert.match(frontendSource, /installBoundaryDrag\(endMarker, "end"\)/);
assert.match(frontendSource, /setPointerCapture/);
assert.match(frontendSource, /touch-action:none/);
assert.match(frontendSource, /role", "slider"/);

console.log("video preview state tests: ok");
