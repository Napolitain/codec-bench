import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
    sourceCatalog,
    encoderCatalog,
    compareCurves,
    linkedSession,
    otherMachines,
    methodNames,
} from "../src/codec_bench/web/catalog.mjs";

for (const [a, b, expected] of JSON.parse(readFileSync(0, "utf8"))) {
    const actual = compareCurves(a, b);
    if (expected.reason) assert.equal(actual.reason, expected.reason);
    else {
        assert.ok(Math.abs(actual.percent - expected.percent) < 1e-9);
        assert.ok(Math.abs(actual.coverage - expected.coverage) < 1e-12);
        assert.deepEqual(actual.range, expected.range);
    }
}

// Fixtures exercise cross-device identity without publishing sample measurements.
const original = {
    id: "rtx",
    cpu: "Intel Core i7",
    os: "Linux",
    arch: "x86_64",
    protocol: "sdr1080-v4",
    comparison_profile: "offline",
    rates: [1, 2, 3, 5, 8, 12],
    references: { terrain: "hash-a" },
    suite: { frames: 240, width: 1920, height: 1080, fps: 30 },
    encoders: {
        "x264-medium": { codec: "h264", device: "Intel Core i7" },
        nvenc: { codec: "av1", device: "RTX 4070" },
    },
};
const mac = {
    ...original,
    id: "mac",
    cpu: "Apple M4 Pro",
    os: "Darwin",
    arch: "arm64",
    encoders: {
        "x264-medium": { codec: "h264", device: "Apple M4 Pro" },
        videotoolbox: { codec: "hevc", device: "Apple M4 Pro" },
    },
};
const repeated = { ...original, id: "prior" };
const differentSource = {
    ...original,
    id: "other-seed",
    references: { terrain: "hash-b" },
};
const differentClock = {
    ...original,
    id: "other-clock",
    suite: { ...original.suite, fps: 60 },
};
const groups = sourceCatalog([
    original,
    mac,
    repeated,
    differentSource,
    differentClock,
]);
assert.equal(groups.length, 3);
assert.deepEqual(
    groups[0].entries.map((r) => r.id),
    ["rtx", "mac", "prior"],
);
const all = encoderCatalog(groups[0], "all");
assert.equal(all.length, 4);
assert.deepEqual(
    all.find((g) => g.encoder === "nvenc").runs.map((r) => r.id),
    ["rtx", "prior"],
);
assert.equal(
    all.find((g) => g.encoder === "videotoolbox").device,
    "Apple M4 Pro",
);
assert.equal(encoderCatalog(groups[0], "h264").length, 2);

const [terrain, gradients] = sourceCatalog([{
    ...mac,
    references: { terrain: "hash-a", gradients: "hash-c" },
    scene_encoders: { terrain: ["videotoolbox"], gradients: ["x264-medium"] },
}]);
assert.deepEqual(encoderCatalog(terrain, "all").map((g) => g.encoder), ["videotoolbox"]);
assert.equal(encoderCatalog(gradients, "hevc").length, 0);

const matched = { ...mac, comparison_profile: "realtime", rates: [2, 5, 8] };
const archive = { ...mac, id: "archive", comparison_profile: undefined, protocol: "sdr1080-v3" };
const profiles = sourceCatalog([archive, mac, matched, { ...matched, rates: [3] }]);
assert.deepEqual(Object.values(methodNames), ["Offline", "Real-time"]);
assert.deepEqual(profiles.map(g => g.profile), ["offline", "realtime", "realtime"]);
assert.ok(profiles.every(g => g.entries.length === 1));
const catalog = [{ ...mac, archived_curves: { "terrain/videotoolbox": archive.id } }, original];
assert.equal(linkedSession(catalog, archive.id, "terrain", "videotoolbox"), mac.id);
assert.equal(linkedSession(catalog, archive.id, "terrain", null), mac.id);
assert.equal(linkedSession(catalog, mac.id, "terrain", "videotoolbox"), mac.id);
assert.equal(linkedSession(catalog, archive.id, "terrain", "nvenc"), undefined);
assert.equal(linkedSession(catalog, archive.id, "gradients", "videotoolbox"), undefined);
assert.ok(otherMachines(all, all.find(g => g.cpu === mac.cpu)).every(g => g.cpu === original.cpu));
assert.deepEqual(otherMachines([all[0]], all[0]), [all[0]]);
assert.equal(otherMachines(all, null), all);

// Runs with different encoders from one machine merge, and a later run leads its group.
const hardwareFirst = { ...mac, id: "first" };
const everything = { ...mac, id: "later", encoders: { ...mac.encoders, svt: { codec: "av1", device: mac.cpu } } };
const [combined] = sourceCatalog([everything, hardwareFirst]);
assert.deepEqual(
    encoderCatalog(combined, "all").map((g) => [g.encoder, g.runs.map((r) => r.id)]),
    [["x264-medium", ["later", "first"]], ["videotoolbox", ["later", "first"]], ["svt", ["later"]]],
);

// Newer 10-bit runs stay separate and do not replace the 8-bit default source.
const deep = { ...mac, id: "deep", protocol: "sdr1080-10bit-v1", suite: { ...mac.suite, bit_depth: 10 } };
assert.deepEqual(sourceCatalog([deep, mac]).map((s) => s.entries[0].id), ["mac", "deep"]);
