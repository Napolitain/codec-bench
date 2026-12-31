// Minimal reader for traces.proto. The Python tests compare it with the protobuf library.
const text = new TextDecoder();

function* fields(bytes) {
    let at = 0;
    const varint = () => {
        // Multiplication keeps 64-bit nanosecond values exact below 2^53.
        for (let value = 0, scale = 1; ; scale *= 128) {
            if (at >= bytes.length) throw Error("Truncated trace");
            const byte = bytes[at++];
            value += (byte & 127) * scale;
            if (byte < 128) return value;
        }
    };
    while (at < bytes.length) {
        const tag = varint(),
            wire = tag % 8;
        const size = wire === 0 ? 0 : wire === 1 ? 8 : wire === 2 ? varint() : NaN;
        if (!(at + size <= bytes.length)) throw Error("Unreadable trace");
        const value = wire === 0 ? varint() : bytes.subarray(at, at + size);
        at += size;
        yield [Math.floor(tag / 8), value];
    }
}
function packed(bytes) {
    const values = [];
    for (let at = 0; at < bytes.length; ) {
        let value = 0,
            scale = 1;
        while (bytes[at] > 127) {
            value += (bytes[at++] & 127) * scale;
            scale *= 128;
        }
        values.push(value + bytes[at++] * scale);
    }
    return values;
}
const zigzag = (n) => (n % 2 ? -(n + 1) / 2 : n / 2);

function readSeries(bytes) {
    let metric = "",
        decimals = 0,
        deltas = [],
        infinite = [];
    const worst = { start: 0, frames: 0, mean: null };
    for (const [id, value] of fields(bytes)) {
        if (id === 1) metric = text.decode(value);
        else if (id === 2) decimals = value;
        else if (id === 3) deltas = packed(value).map(zigzag);
        else if (id === 4) infinite = packed(value);
        else if (id === 5) worst.start = value;
        else if (id === 6) worst.frames = value;
        else if (id === 7)
            worst.mean = new DataView(value.buffer, value.byteOffset, 8).getFloat64(0, true);
    }
    let total = 0;
    const scores = deltas.map((d) => (total += d) / 10 ** decimals);
    for (const index of infinite) scores[index] = null;
    return { metric, scores, worst };
}
// Returns { [targetMbps]: { frames, worst } } from decompressed bytes.
export function readCurve(bytes) {
    const points = {};
    let version = 0;
    for (const [id, value] of fields(bytes)) {
        if (id === 1) version = value;
        if (id !== 2) continue;
        let rate = 0;
        const detail = { frames: {}, worst: {} };
        for (const [key, item] of fields(value)) {
            if (key === 1) rate = item;
            if (key !== 2) continue;
            const { metric, scores, worst } = readSeries(item);
            detail.frames[metric] = scores;
            detail.worst[metric] = worst;
        }
        points[rate] = detail;
    }
    if (version !== 1) throw Error("Unsupported trace version " + version);
    return points;
}
