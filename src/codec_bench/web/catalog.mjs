"use strict";

export const methodNames = {offline: "Offline", realtime: "Real-time"};

export function linkedSession(entries, id, scene, encoder) {
    if (!id || entries.some((entry) => entry.id === id)) return id;
    return entries.find((entry) =>
        Object.entries(entry.archived_curves || {}).some(([curve, origin]) =>
            origin === id && (encoder ? curve === scene + "/" + encoder : curve.startsWith(scene + "/"))
        )
    )?.id;
}

// Group sources by the actual samples and playback conditions before offering a pair.
export function sourceCatalog(entries) {
    const groups = new Map();
    for (const entry of entries) {
        const { width, height, frames, fps } = entry.suite;
        const profile = entry.comparison_profile;
        if (!Object.hasOwn(methodNames, profile)) continue;
        for (const [scene, hash] of Object.entries(entry.references)) {
            const key = [
                scene,
                hash,
                width,
                height,
                frames,
                fps,
                entry.protocol,
                profile,
                entry.rates.join(","),
            ].join("/");
            if (!groups.has(key))
                groups.set(key, { key, scene, hash, profile, entries: [] });
            const measured = entry.scene_encoders?.[scene];
            const scoped = measured
                ? { ...entry, encoders: Object.fromEntries(measured.map((e) => [e, entry.encoders[e]])) }
                : entry;
            groups.get(key).entries.push(scoped);
        }
    }
    // Keep 8-bit sources first so that they stay the default for each scene.
    const depth = (group) => group.entries[0].suite.bit_depth || 8;
    return [...groups.values()].sort((a, b) => depth(a) - depth(b));
}

export function encoderCatalog(source, codec) {
    const groups = new Map();
    for (const entry of source.entries) {
        for (const [encoder, recipe] of Object.entries(entry.encoders)) {
            if (codec !== "all" && recipe.codec !== codec) continue;
            const key = JSON.stringify([
                encoder,
                recipe.device,
                entry.cpu,
                entry.os,
                entry.arch,
            ]);
            if (!groups.has(key))
                groups.set(key, {
                    key,
                    encoder,
                    codec: recipe.codec,
                    device: recipe.device,
                    cpu: entry.cpu,
                    os: entry.os,
                    runs: [],
                });
            groups.get(key).runs.push(entry);
        }
    }
    return [...groups.values()];
}

export function otherMachines(groups, baseline) {
    if (!baseline) return groups;
    const others = groups.filter((g) =>
        g.cpu !== baseline.cpu || g.os !== baseline.os || g.arch !== baseline.arch
    );
    return others.length ? others : groups;
}

function integralAt(curve, x) {
    const i = curve.x.findIndex((knot) => knot > x);
    const index = i < 0 ? curve.x.length - 2 : Math.max(0, i - 1);
    const offset = x - curve.x[index];
    return curve.coefficients[index].reduce(
        (value, c) => value * offset + c,
        0,
    );
}

// SciPy supplied the antiderivatives in the static artifact. Evaluate only within
// the common quality interval so a newly added device costs one additional curve.
export function compareCurves(a, b) {
    if (!a || !b) return {};
    if (a.reason || b.reason) return { reason: a.reason || b.reason };
    const lo = Math.max(a.x[0], b.x[0]),
        hi = Math.min(a.x.at(-1), b.x.at(-1));
    if (lo >= hi) return { reason: "No shared quality interval" };
    const difference =
        integralAt(b, hi) -
        integralAt(b, lo) -
        (integralAt(a, hi) - integralAt(a, lo));
    return {
        percent: 100 * Math.expm1(difference / (hi - lo)),
        range: [
            Math.max(a.range[0], b.range[0]),
            Math.min(a.range[1], b.range[1]),
        ],
        coverage:
            (hi - lo) /
            (Math.max(a.x.at(-1), b.x.at(-1)) - Math.min(a.x[0], b.x[0])),
    };
}
