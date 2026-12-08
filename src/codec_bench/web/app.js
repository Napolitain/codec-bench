"use strict";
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
const anchors = {
    h264: ["libx264-medium", "libx264-slow"],
    hevc: ["libx265-medium", "libx265-slow"],
    av1: ["libsvtav1-6", "libsvtav1-4"],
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
const codecNames = { h264: "H.264 / AVC", hevc: "H.265 / HEVC", av1: "AV1" };
function encoderName(id) {
    if (!id) return "";
    return id
        .replace(/^libx(264|265)-/, "x$1 · ")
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
let traceEncoder = params.get("trace") || "";
let traceMetric = Object.hasOwn(metricNames, params.get("timeline"))
    ? params.get("timeline")
    : "vmaf_v1";
const traceCache = new Map();
Chart.defaults.color = "#aeb9c7";
Chart.defaults.font.family = "Geist, system-ui, sans-serif";
Chart.defaults.font.size = 10;
Chart.defaults.borderColor = "#303842";
let run,
    bd,
    plots = [],
    timeline,
    detail,
    activePoint,
    selectionVersion = 0;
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
function settings() {
    const codec = el("codec").value,
        all = Object.keys(run.encoders).filter(
            (k) => run.encoders[k].codec === codec,
        );
    const base = anchors[codec].filter((k) => all.includes(k));
    choices(
        el("anchor"),
        (base.length ? base : all).map((k) => [k, encoderName(k)]),
        params.get("anchor"),
    );
    const candidates = all.filter((k) => k !== el("anchor").value);
    choices(
        el("candidate"),
        candidates.map((k) => [k, encoderName(k)]),
        params.get("candidate") ||
            candidates.find((k) => k.includes("nvenc")) ||
            candidates.at(-1),
    );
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
function metricLabel(key) {
    if (run?.protocol === "sdr1080-v2" && key.startsWith("xpsnr_")) {
        return metricNames[key].replace("XPSNR", "Encode-weighted XPSNR");
    }
    return metricNames[key];
}
function metricSelector(node, current, change) {
    choices(
        node,
        Object.keys(metricNames).map((key) => [key, metricLabel(key)]),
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
    const readings = node("div", undefined, "readings");
    for (const rows of series) {
        const p = rows.find((p) => p.target_mbps === selectedRate);
        if (!p) continue;
        const value = node("div", undefined, "score-reading");
        value.append(
            node("span", encoderName(p.encoder), "score-label"),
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
        label: encoderName(i ? el("candidate").value : el("anchor").value),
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
    const key = [
        el("scene").value,
        el("candidate").value,
        el("anchor").value,
    ].join("/");
    const b = bd[key]?.[metric];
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
            encoderName(el("anchor").value) +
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
    traceEncoder = point.encoder;
    render();
    el("detail").scrollIntoView({ block: "center" });
}
function syncUrl() {
    for (const k of ["run", "scene", "codec", "anchor", "candidate"])
        params.set(k, el(k).value);
    params.set("rate", selectedRate);
    params.set("trace", traceEncoder);
    params.set("timeline", traceMetric);
    history.replaceState(null, "", "?" + params + location.hash);
}
function render() {
    selectionVersion++;
    timeline?.destroy();
    timeline = null;
    plots.forEach((c) => c.destroy());
    plots = [];
    for (const id of ["charts", "points", "rates", "speed-bars"])
        el(id).replaceChildren();
    const scene = el("scene").value,
        names = [el("anchor").value, el("candidate").value];
    const series = names.map((n) =>
        run.points
            .filter((p) => p.scene === scene && p.encoder === n)
            .sort((a, b) => rate(a) - rate(b)),
    );
    const [title, description] = scenes[scene] || [scene, ""];
    el("scene-title").textContent = title;
    el("scene-description").textContent = description;
    el("still").src = "./previews/" + scene + ".webp";
    el("still").alt = title + " lossless source, frame 120";
    el("preview-link").href = el("still").src;
    el("legend-a").textContent = encoderName(names[0]);
    el("legend-b").textContent = encoderName(names[1]);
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
            bar(encoderName(p.encoder), fmt(fps(p), 1), fps(p) / fastest),
        );
    choices(
        el("trace-series"),
        selected.map((p) => [p.encoder, encoderName(p.encoder)]),
        names.includes(traceEncoder) ? traceEncoder : names[1] || names[0],
    );
    traceEncoder = el("trace-series").value;
    const tracePoint = selected.find((p) => p.encoder === traceEncoder);
    el("trace-series").onchange = () => {
        traceEncoder = el("trace-series").value;
        syncUrl();
        showDetail(selected.find((p) => p.encoder === traceEncoder)).catch(
            report,
        );
    };
    for (const p of series
        .flat()
        .sort(
            (a, b) =>
                a.target_mbps - b.target_mbps ||
                a.encoder.localeCompare(b.encoder),
        )) {
        const btn = node("button", "Inspect");
        btn.setAttribute("aria-label", "Inspect " + p.id);
        btn.onclick = () => selectPoint(p);
        el("points").append(
            row([
                encoderName(p.encoder),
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
    const token = ++selectionVersion,
        url = "./runs/" + run.id + "/traces/" + p.id + ".json.gz";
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
            protocol: run.protocol,
            xpsnr_weight_source:
                run.protocol === "sdr1080-v2"
                    ? "encoded candidate (legacy)"
                    : "lossless reference",
            recipe: run.encoders[p.encoder],
            timings_s: p.seconds,
            keyframes: p.keyframes,
            metrics: p.metrics,
        },
        null,
        2,
    );
    metricSelector(el("timeline-metric"), traceMetric, () => {
        traceMetric = el("timeline-metric").value;
        syncUrl();
        drawTimeline();
    });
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
                    label: metricLabel(k),
                    data: detail.frames[k].map((v, i) => ({
                        x: i / run.suite.fps,
                        y: v,
                    })),
                    borderWidth: 1.5,
                    pointRadius: 0,
                    borderColor:
                        colors[
                            activePoint.encoder === el("anchor").value ? 0 : 1
                        ],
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
function gpuName(host) {
    if (!host.nvidia) return "";
    return host.nvidia
        .split("\n")
        .map((line) => line.split(",")[1]?.trim())
        .filter(Boolean)
        .join(", ");
}
async function loadRun() {
    const id = el("run").value,
        base = "./runs/" + id + "/";
    const loaded = await Promise.all([
        get(base + "run.json"),
        get(base + "comparisons.json"),
    ]);
    if (el("run").value !== id) return;
    [run, bd] = loaded;
    choices(
        el("scene"),
        Object.keys(run.references).map((k) => [k, scenes[k]?.[0] || k]),
        params.get("scene") || "mandelbrot",
    );
    choices(
        el("codec"),
        [...new Set(Object.values(run.encoders).map((r) => r.codec))].map(
            (k) => [k, codecNames[k] || k],
        ),
        params.get("codec") || "h264",
    );
    settings();
    el("raw").href = base + "run.json";
    el("host").textContent = JSON.stringify(
        { host: run.host, tools: run.tools, unavailable: run.unavailable },
        null,
        2,
    );
    el("status").textContent =
        (run.profile === "pilot" ? "Pilot · " : "") +
        run.suite.width +
        " × " +
        run.suite.height +
        " · " +
        run.suite.fps +
        " fps · " +
        run.points.length +
        " measured points · " +
        [run.host.cpu, gpuName(run.host)].filter(Boolean).join(" · ");
    el("profile").textContent =
        (run.profile === "pilot" ? "Pilot run" : "Full run") +
        " · " +
        run.protocol.split("-").at(-1);
    el("specs").replaceChildren(
        ...[
            run.suite.width + " × " + run.suite.height,
            run.suite.fps + " FPS",
            run.suite.frames + " frames",
        ].map((t) => node("span", t)),
    );
    el("machine-cpu").textContent = run.host.cpu;
    el("machine-gpu").textContent =
        gpuName(run.host) || run.host.graphics || "Device unspecified";
    el("loading").hidden = true;
    el("bench").hidden = false;
    render();
}
function report(e) {
    el("loading").hidden = false;
    el("loading").textContent = e.message;
    el("status").textContent = e.message;
}
async function main() {
    const compact = matchMedia("(max-width:850px)");
    el("filters").open = !compact.matches;
    compact.addEventListener("change", (e) => {
        el("filters").open = !e.matches;
    });
    const catalog = await get("./catalog.json");
    if (catalog.length) {
        choices(
            el("run"),
            catalog.map((r) => [
                r.id,
                (r.profile === "pilot" ? "Pilot · " : "Full · ") +
                    (r.protocol?.split("-").at(-1) || "") +
                    " · " +
                    r.id.slice(0, 4) +
                    "-" +
                    r.id.slice(4, 6) +
                    "-" +
                    r.id.slice(6, 8) +
                    " · " +
                    r.cpu,
            ]),
            params.get("run"),
        );
        await loadRun();
    } else el("loading").textContent = "The first measured run is pending.";
    el("run").onchange = () => loadRun().catch(report);
    el("codec").onchange = () => {
        params.delete("anchor");
        params.delete("candidate");
        settings();
        render();
    };
    el("anchor").onchange = () => {
        params.set("anchor", el("anchor").value);
        settings();
        render();
    };
    el("candidate").onchange = el("scene").onchange = render;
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
