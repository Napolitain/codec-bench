import { compareCurves, encoderCatalog, sourceCatalog } from "./catalog.mjs";
const el = (id) => document.getElementById(id);
const metricNames = {
    psnr_y: "PSNR · luma (dB)",
    ssim_all: "SSIM · all planes",
    vmaf_v1: "VMAF v1 · 1080p",
    vmaf_neg: "VMAF v0.6.1 NEG",
    ms_ssim: "MS-SSIM · luma",
    cambi: "Added banding · CAMBI ↓",
    psnr_u: "PSNR · Cb (dB)",
    psnr_v: "PSNR · Cr (dB)",
    psnr_all: "PSNR · all planes (dB)",
    ssim_y: "SSIM · luma",
    ssim_u: "SSIM · Cb",
    ssim_v: "SSIM · Cr",
    xpsnr_y: "XPSNR · luma (dB)",
    xpsnr_u: "XPSNR · Cb (dB)",
    xpsnr_v: "XPSNR · Cr (dB)",
};
const colors = ["#71edc6", "#c2a3ff"];
const scenes = {
    mandelbrot: [
        "Mandelbrot zoom",
        "Fine fractal boundaries move across the pixel grid.",
    ],
    terrain: [
        "Panning terrain",
        "A textured field moves across four spatial scales.",
    ],
    gradients: [
        "Gradients and shapes",
        "Moving edges and thin lines cross a smooth color ramp.",
    ],
};
const methodNames = {offline: "Offline", realtime: "Real-time", legacy: "Legacy · unpaced throughput"};
const codecNames = { h264: "H.264 / AVC", hevc: "H.265 / HEVC", av1: "AV1" };
function encoderName(id) {
    if (!id) return "";
    return id
        .replace(/^libx(264|265)-/, "x$1 · ")
        .replace(/^libaom-av1-good-/, "libaom · good · cpu-used ")
        .replace(/^libaom-av1-realtime-/, "libaom · realtime · cpu-used ")
        .replace(/^libsvtav1-rtc-/, "SVT-AV1 · RTC · preset ")
        .replace(/^libsvtav1-/, "SVT-AV1 · preset ")
        .replace(/^(h264|hevc|av1)_nvenc-/, "NVENC · ")
        .replace(/^(h264|hevc|av1)_qsv-/, "Quick Sync · ")
        .replace(/^(h264|hevc)_videotoolbox-/, "VideoToolbox · ")
        .replace(/^(h264|hevc|av1)_amf-/, "AMD AMF · ")
        .replace(/^(h264|hevc|av1)_vaapi-/, "AMD VAAPI · ");
}
function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text !== undefined) element.textContent = text;
    if (className) element.className = className;
    return element;
}
const selectedMetrics = ["psnr_y", "ssim_all", "vmaf_v1"];
const params = new URLSearchParams(location.search);
for (let i = 0; i < selectedMetrics.length; i++) {
    const metric = params.get("m" + i);
    if (Object.hasOwn(metricNames, metric)) selectedMetrics[i] = metric;
}
let selectedRate = Number(params.get("rate")) || 3;
let mobileChart = 0;
let traceSide = params.get("trace") || "b";
let traceMetric = Object.hasOwn(metricNames, params.get("timeline"))
    ? params.get("timeline")
    : "vmaf_v1";
const traceCache = new Map();
Chart.defaults.color = "#aeb9c7";
Chart.defaults.font.family = "Geist, system-ui, sans-serif";
Chart.defaults.font.size = 10;
Chart.defaults.borderColor = "#303842";
let run,
    sources = [],
    source,
    groups = [],
    sides = [],
    loadVersion = 0,
    plots = [],
    timeline,
    detail,
    activePoint,
    selectionVersion = 0;
const runCache = new Map();
const sideIds = ["anchor", "candidate"];
const sessionIds = ["aRun", "bRun"];
const fmt = (x, digits = 2) => (x === null ? "∞" : x.toFixed(digits));
const rate = (p) => (p.bytes * 8 * run.suite.fps) / run.suite.frames / 1e6;
const fps = (p) =>
    run.suite.frames /
    [...p.seconds].sort((a, b) => a - b)[Math.floor(p.seconds.length / 2)];
async function get(url) {
    const r = await fetch(url);
    if (!r.ok) throw Error("Could not load " + url);
    return r.json();
}
function choices(node, list, current) {
    node.replaceChildren(...list.map(([k, v]) => new Option(v, k)));
    if (list.some(([k]) => k === current)) node.value = current;
}
function shortDevice(text) {
    return text
        .replace(/Intel\(R\) Core\(TM\) /g, "Intel Core ")
        .replace(/^NVIDIA GeForce /, "GeForce ");
}
function shortCodec(codec) {
    return { h264: "H.264", hevc: "HEVC", av1: "AV1" }[codec] || codec;
}
function sideName(index) {
    const side = sides[index],
        other = sides[1 - index];
    const name = encoderName(side.group.encoder);
    if (side.group.codec !== other.group.codec)
        return shortCodec(side.group.codec) + " · " + name;
    if (side.group.encoder !== other.group.encoder) return name;
    if (side.group.device !== other.group.device)
        return name + " · " + shortDevice(side.group.device);
    return name + (index === 0 ? " · baseline" : " · comparison");
}
function historyLabel(entry) {
    const id = entry.id;
    return (
        id.slice(0, 4) +
        "-" +
        id.slice(4, 6) +
        "-" +
        id.slice(6, 8) +
        " " +
        id.slice(9, 11) +
        ":" +
        id.slice(11, 13) +
        ":" +
        id.slice(13, 15) +
        " UTC · " +
        entry.protocol.split("-").at(-1) +
        (entry.profile === "pilot" ? " · pilot" : "")
    );
}
function setSessions(index, group, selectedId) {
    choices(
        el(sessionIds[index]),
        group.runs.map((r) => [r.id, historyLabel(r)]),
        selectedId,
    );
}
function setGroups(preferred) {
    groups = encoderCatalog(source, el("codec").value);
    for (let i = 0; i < 2; i++) {
        const select = el(sideIds[i]),
            pick = preferred[i];
        select.replaceChildren();
        const devices = new Map();
        for (const g of groups) {
            const device =
                shortDevice(g.device) +
                (g.device !== g.cpu ? " · " + shortDevice(g.cpu) : "") +
                (g.os ? " · " + g.os : "");
            if (!devices.has(device)) {
                const section = document.createElement("optgroup");
                section.label = device;
                devices.set(device, section);
                select.append(section);
            }
            devices
                .get(device)
                .append(
                    new Option(
                        shortCodec(g.codec) + " · " + encoderName(g.encoder),
                        g.key,
                    ),
                );
        }
        const matching = groups.filter((g) =>
            g.runs.some((r) => r.id === pick.id),
        );
        const available = matching.length ? matching : groups;
        const fallback =
            i === 0
                ? available.find((g) =>
                      [
                          "libx264-medium",
                          "libx265-medium",
                          "libsvtav1-6",
                      ].includes(g.encoder),
                  ) || available[0]
                : available.find((g) => g.encoder.endsWith("_nvenc-p6")) ||
                  available.find((g) => !g.encoder.startsWith("lib")) ||
                  available.at(-1);
        const selected =
            groups.find(
                (g) =>
                    g.encoder === pick.encoder &&
                    g.runs.some((r) => r.id === pick.id),
            ) ||
            groups.find((g) => g.key === pick.key) ||
            fallback;
        select.value = selected.key;
        setSessions(i, selected, pick.id);
    }
}
function preferences() {
    return sideIds.map((key, i) => ({
        key: el(key).value,
        encoder: groups.find((g) => g.key === el(key).value)?.encoder,
        id: el(sessionIds[i]).value,
    }));
}
function setSource(preferred, codec) {
    source = sources.find((s) => s.key === el("scene").value);
    const codecs = [
        ...new Set(
            source.entries.flatMap((e) =>
                Object.values(e.encoders).map((r) => r.codec),
            ),
        ),
    ];
    choices(
        el("codec"),
        [["all", "All codecs"], ...codecs.map((k) => [k, codecNames[k] || k])],
        codec,
    );
    setGroups(preferred);
}
function opts(title) {
    const axis = {
        border: { display: false },
        ticks: { maxTicksLimit: 5, padding: 4 },
    };
    return {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        interaction: { mode: "nearest", intersect: false },
        plugins: {
            legend: { display: false },
            tooltip: {
                backgroundColor: "#0c1016",
                borderColor: "#47525e",
                borderWidth: 1,
                cornerRadius: 6,
                padding: 9,
                callbacks: {
                    label(context) {
                        return (
                            context.dataset.label +
                            " · " +
                            fmt(context.parsed.y, 3)
                        );
                    },
                },
            },
        },
        scales: {
            x: {
                ...axis,
                type: "linear",
                title: { display: true, text: title, color: "#9aa7b6" },
                grid: { display: false },
            },
            y: { ...axis, grid: { color: "#2c333c", drawTicks: false } },
        },
    };
}
function metricLabel(
    key,
    protocol = sides.every((s) => s.run.protocol === "sdr1080-v2")
        ? "sdr1080-v2"
        : "",
) {
    if (protocol === "sdr1080-v2" && key.startsWith("xpsnr_")) {
        return metricNames[key].replace("XPSNR", "Encode-weighted XPSNR");
    }
    return metricNames[key];
}
function metricSelector(node, current, change, protocol) {
    choices(
        node,
        Object.keys(metricNames).map((key) => [
            key,
            metricLabel(key, protocol),
        ]),
        current,
    );
    node.onchange = change;
}
function curvePanel(metric, index, series) {
    const panel = document.createElement("article"),
        select = document.createElement("select");
    select.setAttribute("aria-label", "Chart " + (index + 1) + " metric");
    const box = document.createElement("div"),
        canvas = document.createElement("canvas"),
        caption = document.createElement("p");
    panel.className = "panel";
    panel.classList.toggle("active", index === mobileChart);
    box.className = "plot";
    caption.className = "bd";
    metricSelector(select, metric, () => {
        selectedMetrics[index] = select.value;
        params.set("m" + index, select.value);
        render();
        el("charts")
            .querySelectorAll("select")
            [index].focus({ preventScroll: true });
    });
    if (
        metric.startsWith("xpsnr_") &&
        sides[0].run.protocol !== sides[1].run.protocol
    ) {
        box.className = "plot incompatible";
        box.textContent =
            "These sessions use different XPSNR masking weights. Choose two v3 sessions for reference-weighted XPSNR.";
        panel.append(select, box);
        el("charts").append(panel);
        return;
    }
    const readings = node("div", undefined, "readings");
    for (const rows of series) {
        const p = rows.find((p) => p.target_mbps === selectedRate);
        if (!p) continue;
        const value = node("div", undefined, "score-reading");
        value.append(
            node("span", sideName(p.side), "score-label"),
            node(
                "strong",
                fmt(p.metrics[metric], metric.includes("ssim") ? 4 : 2),
            ),
            node("span", fmt(rate(p)) + " Mbps", "score-rate"),
        );
        readings.append(value);
    }
    canvas.setAttribute("role", "img");
    canvas.setAttribute(
        "aria-label",
        metricLabel(metric) + " against achieved bitrate",
    );
    box.append(canvas);
    panel.append(select, readings, box, caption);
    el("charts").append(panel);
    const datasets = series.map((rows, i) => ({
        label: sideName(i),
        data: rows.map((p) => ({ x: rate(p), y: p.metrics[metric], point: p })),
        showLine: true,
        borderWidth: 2.25,
        pointRadius: rows.map((p) =>
            p.target_mbps === selectedRate ? 5.5 : 2.75,
        ),
        pointHoverRadius: 6,
        pointBorderWidth: rows.map((p) =>
            p.target_mbps === selectedRate ? 2 : 1,
        ),
        pointBorderColor: rows.map((p) =>
            p.target_mbps === selectedRate ? "#ffffff" : colors[i],
        ),
        pointStyle: i ? "rectRot" : "circle",
        borderDash: i ? [5, 4] : [],
        backgroundColor: colors[i],
        borderColor: colors[i],
    }));
    const options = opts("Achieved bitrate (Mbps)");
    options.plugins.tooltip.callbacks.title = (hits) => {
        const point = hits[0].raw.point;
        return (
            fmt(rate(point)) +
            " Mbps achieved · " +
            point.target_mbps +
            " Mbps target"
        );
    };
    options.onClick = (_event, hits) => {
        if (hits.length) {
            const h = hits[0];
            selectPoint(datasets[h.datasetIndex].data[h.index].point);
        }
    };
    plots.push(
        new Chart(canvas, { type: "scatter", data: { datasets }, options }),
    );
    const curves = sides.map(
        (s) => s.curves[source.scene + "/" + s.group.encoder]?.[metric],
    );
    const b = compareCurves(...curves);
    if (b?.percent !== undefined) {
        caption.textContent =
            (run.protocol === "sdr1080-v2" && metric.startsWith("xpsnr_")
                ? "Legacy encode-side weighting · "
                : "") +
            (b.coverage < 0.75 ? "Limited overlap · " : "") +
            "BD-rate " +
            (b.percent > 0 ? "+" : "") +
            fmt(b.percent, 1) +
            "% vs " +
            sideName(0) +
            " · shared " +
            b.range.map((n) => fmt(n, 3)).join("–");
    } else {
        caption.textContent =
            b?.reason ||
            (metric === "cambi"
                ? "Higher values indicate more added banding."
                : "BD-rate unavailable for this pair.");
    }
}
function row(cells) {
    const tr = document.createElement("tr");
    for (const content of cells) {
        const td = document.createElement("td");
        td.append(content);
        tr.append(td);
    }
    return tr;
}
function bar(label, value, fraction) {
    const box = node("div", undefined, "bar"),
        header = node("div", undefined, "bar-label");
    header.append(node("span", label), node("span", value, "bar-value"));
    const track = node("div", undefined, "bar-track"),
        fill = node("div", undefined, "bar-fill");
    fill.style.width = Math.max(0, Math.min(100, 100 * fraction)) + "%";
    track.append(fill);
    box.append(header, track);
    return box;
}
function selectPoint(point) {
    selectedRate = point.target_mbps;
    traceSide = point.side === 0 ? "a" : "b";
    render();
    el("detail").scrollIntoView({ block: "center" });
}
function syncUrl() {
    params.delete("run");
    params.set("scene", source.scene);
    if (sources.some((s) => s !== source && s.scene === source.scene))
        params.set("source", source.key);
    else params.delete("source");
    params.set("codec", el("codec").value);
    params.set("method", source.profile);
    sides.forEach((s, i) => {
        params.set(sessionIds[i], s.run.id);
        params.set(sideIds[i], s.group.encoder);
    });
    params.set("rate", selectedRate);
    params.set("trace", traceSide);
    params.set("timeline", traceMetric);
    history.replaceState(null, "", "?" + params + location.hash);
}
function renderPaced(points) {
    const panel = el("paced-panel");
    panel.hidden = source.profile !== "realtime";
    if (panel.hidden) return;
    el("paced-a").textContent = sideName(0);
    el("paced-b").textContent = sideName(1);
    const fields = [
        ["Startup · ms", "startup_ms"], ["First frame · ms", "first_frame_ms"],
        ["Median · ms", "median_ms"], ["p95 · ms", "p95_ms"], ["p99 · ms", "p99_ms"],
        ["Median input lateness · ms", "median_input_late_ms"],
        ["Delivered FPS", "delivered_fps"], ["Deadline misses / " + run.suite.frames, "deadline_misses"],
        ["Peak backlog · frames", "peak_backlog_frames"], ["Paced Mbps", "mbps"],
        ["Rate error · %", "target_error_pct"], ["CPU ms/frame", "cpu_ms_per_frame"],
    ];
    el("paced-rows").replaceChildren(...fields.map(([label, key]) => row([
        label, ...points.map(p => p.paced[key] == null ? "Unavailable" : fmt(p.paced[key], Number.isInteger(p.paced[key]) ? 0 : 2))
    ])));
}

function render() {
    selectionVersion++;
    timeline?.destroy();
    timeline = null;
    plots.forEach((c) => c.destroy());
    plots = [];
    for (const id of ["charts", "points", "rates", "speed-bars"])
        el(id).replaceChildren();
    const scene = source.scene;
    const series = sides.map((s, i) =>
        s.run.points
            .filter((p) => p.scene === scene && p.encoder === s.group.encoder)
            .map((p) => ({ ...p, side: i }))
            .sort((a, b) => rate(a) - rate(b)),
    );
    const [title, description] = scenes[scene] || [scene, ""];
    el("scene-title").textContent = title;
    el("scene-description").textContent = description;
    el("still").src = "./previews/" + scene + ".webp";
    el("still").alt = title + " lossless source, frame 120";
    el("preview-link").href = el("still").src;
    el("legend-a").textContent = sideName(0);
    el("legend-b").textContent = sideName(1);
    if (!run.rates.includes(selectedRate)) selectedRate = run.rates[0];
    for (const r of run.rates) {
        const btn = node("button", r);
        btn.type = "button";
        btn.setAttribute("aria-label", r + " Mbps target");
        btn.setAttribute("aria-pressed", r === selectedRate);
        btn.onclick = () => {
            selectedRate = r;
            render();
            el("rates")
                .querySelector('[aria-pressed="true"]')
                .focus({ preventScroll: true });
        };
        el("rates").append(btn);
    }
    const switcher = el("chart-switch");
    switcher.replaceChildren(
        ...selectedMetrics.map((m, i) => {
            const button = node("button", metricLabel(m).split(" · ")[0]);
            button.type = "button";
            button.setAttribute("aria-pressed", i === mobileChart);
            button.onclick = () => {
                mobileChart = i;
                [...el("charts").children].forEach((panel, j) =>
                    panel.classList.toggle("active", i === j),
                );
                [...switcher.children].forEach((item, j) =>
                    item.setAttribute("aria-pressed", i === j),
                );
            };
            return button;
        }),
    );
    selectedMetrics.forEach((m, i) => curvePanel(m, i, series));
    const selected = series.flatMap((rows) =>
        rows.filter((p) => p.target_mbps === selectedRate),
    );
    const fastest = Math.max(...selected.map(fps));
    el("speed-rate").textContent =
        selectedRate + " Mbps target · frames per second";
    for (const p of selected)
        el("speed-bars").append(
            bar(sideName(p.side), fmt(fps(p), 1), fps(p) / fastest),
        );
    renderPaced(selected);
    choices(
        el("trace-series"),
        [
            ["a", sideName(0)],
            ["b", sideName(1)],
        ],
        traceSide,
    );
    traceSide = el("trace-series").value;
    const tracePoint = selected.find(
        (p) => p.side === (traceSide === "a" ? 0 : 1),
    );
    el("trace-series").onchange = () => {
        traceSide = el("trace-series").value;
        syncUrl();
        showDetail(
            selected.find((p) => p.side === (traceSide === "a" ? 0 : 1)),
        ).catch(report);
    };
    for (const p of series
        .flat()
        .sort((a, b) => a.target_mbps - b.target_mbps || a.side - b.side)) {
        const btn = node("button", "Inspect");
        btn.setAttribute("aria-label", "Inspect " + p.id);
        btn.onclick = () => selectPoint(p);
        el("points").append(
            row([
                sideName(p.side),
                String(p.target_mbps),
                fmt(rate(p)),
                fmt(fps(p), 1),
                fmt(p.metrics.psnr_y),
                fmt(p.metrics.ssim_all, 4),
                fmt(p.metrics.vmaf_v1),
                btn,
            ]),
        );
    }
    el("row-count").textContent = series.flat().length + " points";
    if (tracePoint) showDetail(tracePoint).catch(report);
    syncUrl();
}
async function loadTrace(url) {
    const res = await fetch(url);
    if (!res.ok) throw Error("Could not load frame trace");
    const data = new Uint8Array(await res.arrayBuffer()),
        blob = new Blob([data]);
    const response =
        data[0] === 31
            ? new Response(
                  blob.stream().pipeThrough(new DecompressionStream("gzip")),
              )
            : new Response(blob);
    return response.json();
}
async function showDetail(p) {
    const inspected = sides[p.side].run;
    const token = ++selectionVersion,
        url = "./runs/" + inspected.id + "/traces/" + p.id + ".json.gz";
    el("window").textContent = "Loading frame scores…";
    el("trace").removeAttribute("href");
    if (!traceCache.has(url))
        traceCache.set(
            url,
            loadTrace(url).catch((error) => {
                traceCache.delete(url);
                throw error;
            }),
        );
    const trace = await traceCache.get(url);
    if (token !== selectionVersion) return;
    detail = trace;
    activePoint = p;
    el("detail").hidden = false;
    el("point-title").textContent =
        "Point details · " + fmt(rate(p)) + " Mbps achieved";
    el("trace").href = url;
    el("settings").textContent = JSON.stringify(
        {
            run: inspected.id,
            measurement_source_run: p.measurement_source_run,
            timing_source_run: p.timing_source_run,
            device: sides[p.side].group.device,
            protocol: inspected.protocol,
            xpsnr_weight_source:
                inspected.protocol === "sdr1080-v2"
                    ? "encoded candidate (legacy)"
                    : "lossless reference",
            recipe: inspected.encoders[p.encoder],
            timings_s: p.seconds,
            keyframes: p.keyframes,
            metrics: p.metrics,
        },
        null,
        2,
    );
    metricSelector(
        el("timeline-metric"),
        traceMetric,
        () => {
            traceMetric = el("timeline-metric").value;
            syncUrl();
            drawTimeline();
        },
        inspected.protocol,
    );
    drawTimeline();
}
function drawTimeline() {
    timeline?.destroy();
    const k = el("timeline-metric").value,
        w = detail.worst[k];
    el("window").textContent =
        "Worst " +
        w.frames +
        " frames · starts at " +
        fmt(w.start / run.suite.fps) +
        " s · mean " +
        fmt(w.mean, 3);
    timeline = new Chart(el("timeline"), {
        type: "line",
        data: {
            datasets: [
                {
                    label: metricLabel(k, sides[activePoint.side].run.protocol),
                    data: detail.frames[k].map((v, i) => ({
                        x: i / run.suite.fps,
                        y: v,
                    })),
                    borderWidth: 1.5,
                    pointRadius: 0,
                    borderColor: colors[activePoint.side],
                },
            ],
        },
        options: opts("Playback time (s)"),
        plugins: [
            {
                id: "worstWindow",
                beforeDatasetsDraw(chart) {
                    const { ctx, chartArea, scales } = chart;
                    const x = scales.x.getPixelForValue(
                        w.start / run.suite.fps,
                    );
                    const end = scales.x.getPixelForValue(
                        Math.min(run.suite.frames - 1, w.start + w.frames) /
                            run.suite.fps,
                    );
                    ctx.save();
                    ctx.fillStyle = "rgba(229,180,103,0.13)";
                    ctx.fillRect(x, chartArea.top, end - x, chartArea.height);
                    ctx.restore();
                },
            },
        ],
    });
}
function loadBundle(id) {
    if (!runCache.has(id)) {
        const base = "./runs/" + id + "/";
        runCache.set(
            id,
            Promise.all([
                get(base + "run.json"),
                get(base + "curves.json"),
            ]).catch((e) => {
                runCache.delete(id);
                throw e;
            }),
        );
    }
    return runCache.get(id);
}
async function loadPair() {
    const token = ++loadVersion;
    selectionVersion++;
    el("quality").setAttribute("aria-busy", "true");
    const selections = sideIds.map((k, i) => ({
        group: groups.find((g) => g.key === el(k).value),
        id: el(sessionIds[i]).value,
    }));
    const bundles = await Promise.all(selections.map((s) => loadBundle(s.id)));
    if (token !== loadVersion) return;
    sides = selections.map((s, i) => ({
        ...s,
        run: bundles[i][0],
        curves: bundles[i][1],
    }));
    run = sides[0].run;
    for (const [i, s] of sides.entries()) {
        const label = i ? "b" : "a";
        el("device-" + label).textContent = shortDevice(s.group.device);
        const record = el("record-" + label);
        const manifest = "./runs/" + s.run.id + "/run.json";
        record.textContent = historyLabel(s.run);
        record.href = manifest;
        el("raw-" + label).href = manifest;
    }
    el("host").textContent = JSON.stringify(
        Object.fromEntries(
            sides.map((s, i) => [
                i ? "comparison" : "baseline",
                {
                    session: s.run.id,
                    device: s.group.device,
                    protocol: s.run.protocol,
                    comparison_profile: s.run.comparison_profile || "legacy",
                    latency_contract: s.run.latency_contract,
                    host: s.run.host,
                    recipe: s.run.encoders[s.group.encoder],
                    tools: s.run.tools,
                    unavailable: s.run.unavailable,
                },
            ]),
        ),
        null,
        2,
    );
    const distinct = [...new Map(sides.map((s) => [s.run.id, s.run])).values()];
    el("status").textContent = distinct
        .map((r) => r.points.length + " measured points · " + r.id)
        .join(" / ");
    el("profile").textContent =
        distinct.length === 2
            ? "Cross-session comparison"
            : (run.profile === "pilot" ? "Pilot" : "Full benchmark") +
              " · " +
              run.protocol.split("-").at(-1);
    el("profile").textContent += " · " + methodNames[source.profile];
    el("specs").replaceChildren(
        ...[
            run.suite.width + " × " + run.suite.height,
            run.suite.fps + " FPS",
            run.suite.frames + " frames",
        ].map((t) => node("span", t)),
    );
    el("quality").setAttribute("aria-busy", "false");
    el("loading").hidden = true;
    el("bench").hidden = false;
    if (!["a", "b"].includes(traceSide))
        traceSide = traceSide === sides[0].group.encoder ? "a" : "b";
    render();
}
function report(e) {
    el("loading").hidden = false;
    el("loading").textContent = e.message;
    el("status").textContent = e.message;
}
function chooseMethod(catalog, method, scene, preferred, codec) {
    sources = sourceCatalog(
        catalog.filter((r) => (r.comparison_profile || "legacy") === method),
    );
    const selected =
        sources.find((s) => s.key === params.get("source")) ||
        sources.find(
            (s) =>
                s.scene === scene &&
                s.entries.some((e) => e.id === preferred[0].id),
        ) ||
        sources.find((s) => s.scene === scene) ||
        sources[0];
    choices(
        el("scene"),
        sources.map((s) => [
            s.key,
            (scenes[s.scene]?.[0] || s.scene) +
                (sources.some((t) => t !== s && t.scene === s.scene)
                    ? " · " +
                      s.hash.slice(0, 8) + " · " + (s.entries[0].rates || []).join("/") + " Mbps" +
                      " · " +
                      s.entries[0].suite.fps +
                      " fps"
                    : ""),
        ]),
        selected.key,
    );
    setSource(preferred, codec);
}

async function main() {
    const compact = matchMedia("(max-width:850px)");
    el("filters").open = !compact.matches;
    compact.addEventListener("change", (e) => {
        el("filters").open = !e.matches;
    });
    const catalog = await get("./catalog.json");
    if (catalog.length) {
        const preferred = sideIds.map((k, i) => ({
            encoder: params.get(k),
            id: params.get(sessionIds[i]) || params.get("run"),
        }));
        const scene = params.get("scene") || "mandelbrot";
        const linkedRun = catalog.find((r) => preferred.some((p) => p.id === r.id));
        const available = new Set(catalog.map((r) => r.comparison_profile || "legacy"));
        const requested = params.get("method") ||
            (linkedRun && (linkedRun.comparison_profile || "legacy"));
        const method = available.has(requested) ? requested :
            Object.keys(methodNames).find((key) => available.has(key));
        for (const [key, name] of Object.entries(methodNames)) {
            const option = new Option(available.has(key) ? name : name + " · awaiting results", key);
            option.disabled = !available.has(key);
            el("method").append(option);
        }
        el("method").value = method;
        chooseMethod(catalog, method, scene, preferred,
            params.get("codec") || (params.has("run") ? "h264" : "all"));
        el("method").onchange = () => {
            chooseMethod(catalog, el("method").value, source.scene, [{}, {}], el("codec").value);
            loadPair().catch(report);
        };
        // A legacy link pins both sessions even when it specified no encoder.
        preferred.forEach((p, i) => {
            if (p.id)
                setSessions(
                    i,
                    groups.find((g) => g.key === el(sideIds[i]).value),
                    p.id,
                );
        });
        await loadPair();
    } else el("loading").textContent = "The first measured run is pending.";
    el("scene").onchange = () => {
        setSource(preferences(), el("codec").value);
        loadPair().catch(report);
    };
    el("codec").onchange = () => {
        setGroups(preferences());
        loadPair().catch(report);
    };
    sideIds.forEach((key, i) => {
        el(key).onchange = () => {
            setSessions(
                i,
                groups.find((g) => g.key === el(key).value),
                el(sessionIds[i]).value,
            );
            loadPair().catch(report);
        };
        el(sessionIds[i]).onchange = () => loadPair().catch(report);
    });
    const res = await fetch("./controls.json");
    if (res.ok) {
        const d = await res.json();
        el("controls").hidden = false;
        const controlKeys = {
            vmaf_v1: "VMAF v1",
            ssim_all: "SSIM · all",
            psnr_u: "PSNR · Cb",
            cambi: "Added banding",
            vmaf_neg: "VMAF NEG",
            jod: "ColorVideoVDP · JOD",
        };
        choices(el("control-metric"), Object.entries(controlKeys), "vmaf_v1");
        function drawControls() {
            const key = el("control-metric").value;
            const vals = Object.entries(d.measurements).map(
                ([name, scores]) => [
                    name,
                    key === "jod"
                        ? d.colorvideovdp?.scores?.[name]
                        : scores[key],
                ],
            );
            const upper =
                { ssim_all: 1, vmaf_neg: 100, vmaf_v1: 100, jod: 10 }[key] ||
                Math.max(
                    1,
                    ...vals.map(([, v]) => (Number.isFinite(v) ? v : 0)),
                );
            el("control-plot").replaceChildren(
                ...vals.map(([name, v]) =>
                    bar(
                        name,
                        v === undefined
                            ? "—"
                            : fmt(v, key === "ssim_all" ? 4 : 2),
                        Number.isFinite(v) ? v / upper : 0,
                    ),
                ),
            );
        }
        el("control-metric").onchange = drawControls;
        drawControls();
        for (const [name, c] of Object.entries(d.measurements))
            el("control-rows").append(
                row([
                    name,
                    fmt(c.psnr_u),
                    fmt(c.ssim_all, 4),
                    fmt(c.vmaf_neg),
                    fmt(c.vmaf_v1),
                    fmt(c.cambi),
                    d.colorvideovdp?.scores?.[name]?.toFixed(3) ?? "—",
                ]),
            );
    }
}
main().catch(report);
