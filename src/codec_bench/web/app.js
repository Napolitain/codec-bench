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
const colors = ["#00675f", "#a04416"];
const selectedMetrics = ["psnr_y", "ssim_all", "vmaf_v1"];
const params = new URLSearchParams(location.search);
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
const pairs = (values) => values.map((x) => [x, x]);
function settings() {
    const codec = el("codec").value,
        all = Object.keys(run.encoders).filter(
            (k) => run.encoders[k].codec === codec,
        );
    const base = anchors[codec].filter((k) => all.includes(k));
    choices(
        el("anchor"),
        pairs(base.length ? base : all),
        params.get("anchor"),
    );
    const candidates = all.filter((k) => k !== el("anchor").value);
    choices(
        el("candidate"),
        pairs(candidates),
        params.get("candidate") ||
            candidates.find((k) => k.includes("nvenc")) ||
            candidates.at(-1),
    );
}
function opts(title) {
    return {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        plugins: { legend: { display: false } },
        scales: {
            x: {
                type: "linear",
                title: { display: true, text: title },
                grid: { color: "#e3eae5" },
            },
            y: { grid: { color: "#e3eae5" } },
        },
    };
}
function metricSelector(node, current, change) {
    choices(node, Object.entries(metricNames), current);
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
    box.className = "plot";
    caption.className = "bd";
    metricSelector(select, metric, () => {
        selectedMetrics[index] = select.value;
        render();
    });
    box.append(canvas);
    panel.append(select, box, caption);
    el("charts").append(panel);
    const datasets = series.map((rows, i) => ({
        label: i ? el("candidate").value : el("anchor").value,
        data: rows.map((p) => ({ x: rate(p), y: p.metrics[metric], point: p })),
        showLine: true,
        borderWidth: 2,
        pointRadius: 4,
        pointStyle: i ? "rectRot" : "circle",
        borderDash: i ? [5, 4] : [],
        backgroundColor: colors[i],
        borderColor: colors[i],
    }));
    const options = opts("Achieved bitrate (Mbps)");
    options.onClick = (_event, hits) => {
        if (hits.length) {
            const h = hits[0];
            showDetail(datasets[h.datasetIndex].data[h.index].point).catch(
                report,
            );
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
            (b.coverage < 0.75 ? "Limited overlap · " : "") +
            "BD-rate " +
            (b.percent > 0 ? "+" : "") +
            fmt(b.percent, 1) +
            "% vs " +
            el("anchor").value +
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
function render() {
    selectionVersion++;
    el("detail").hidden = true;
    timeline?.destroy();
    timeline = null;
    plots.forEach((c) => c.destroy());
    plots = [];
    el("charts").replaceChildren();
    el("points").replaceChildren();
    const scene = el("scene").value,
        names = [el("anchor").value, el("candidate").value];
    const series = names.map((n) =>
        run.points
            .filter((p) => p.scene === scene && p.encoder === n)
            .sort((a, b) => rate(a) - rate(b)),
    );
    el("still").src = "./" + scene + ".png";
    el("still").alt = scene + " reference frame";
    el("legend-a").textContent = names[0];
    el("legend-b").textContent = names[1];
    selectedMetrics.forEach((m, i) => curvePanel(m, i, series));
    for (const p of series
        .flat()
        .sort(
            (a, b) =>
                a.target_mbps - b.target_mbps ||
                a.encoder.localeCompare(b.encoder),
        )) {
        const button = document.createElement("button");
        button.textContent = "Inspect";
        button.setAttribute("aria-label", "Inspect " + p.id);
        button.onclick = () => showDetail(p).catch(report);
        el("points").append(
            row([
                p.encoder,
                String(p.target_mbps),
                fmt(rate(p)),
                fmt(fps(p), 1),
                fmt(p.metrics.psnr_y),
                fmt(p.metrics.ssim_all, 4),
                fmt(p.metrics.vmaf_v1),
                button,
            ]),
        );
    }
    for (const k of ["run", "scene", "codec", "anchor", "candidate"])
        params.set(k, el(k).value);
    history.replaceState(null, "", "?" + params);
}
async function showDetail(p) {
    const token = ++selectionVersion,
        url = "./runs/" + run.id + "/traces/" + p.id + ".json.gz";
    const res = await fetch(url);
    if (!res.ok) throw Error("Could not load frame trace");
    const data = new Uint8Array(await res.arrayBuffer());
    const blob = new Blob([data]);
    const decoded =
        data[0] === 31
            ? new Response(
                  blob.stream().pipeThrough(new DecompressionStream("gzip")),
              )
            : new Response(blob);
    const trace = await decoded.json();
    if (token !== selectionVersion) return;
    detail = trace;
    activePoint = p;
    el("detail").hidden = false;
    el("point-title").textContent =
        p.encoder + " · " + p.target_mbps + " Mbps target";
    el("trace").href = url;
    el("settings").textContent = JSON.stringify(
        {
            recipe: run.encoders[p.encoder],
            timings_s: p.seconds,
            keyframes: p.keyframes,
            metrics: p.metrics,
        },
        null,
        2,
    );
    metricSelector(el("timeline-metric"), "vmaf_v1", drawTimeline);
    drawTimeline();
    el("detail").scrollIntoView({ block: "nearest" });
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
                    label: metricNames[k],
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
        options: opts("Presentation time (s)"),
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
        pairs(Object.keys(run.references)),
        params.get("scene") || "mandelbrot",
    );
    choices(
        el("codec"),
        pairs([...new Set(Object.values(run.encoders).map((r) => r.codec))]),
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
    el("bench").hidden = false;
    render();
}
function report(e) {
    el("status").textContent = e.message;
}
async function main() {
    const catalog = await get("./catalog.json");
    if (catalog.length) {
        choices(
            el("run"),
            catalog.map((r) => [
                r.id,
                (r.profile === "pilot" ? "Pilot · " : "") +
                    r.cpu +
                    " · " +
                    r.id.slice(0, 8),
            ]),
            params.get("run"),
        );
        await loadRun();
    } else el("status").textContent = "The first measured run is pending.";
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
