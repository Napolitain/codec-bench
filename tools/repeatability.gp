# Input TSV columns: target Mbps, achieved Mbps, VMAF v1, luma PSNR dB.
# jq -r '.observations[] | [.target_mbps,.achieved_mbps,.metrics.vmaf_v1,.metrics.psnr_y] | @tsv' study.json > observations.tsv
# gnuplot -c tools/repeatability.gp observations.tsv repeatability.svg
set terminal svg size 960,560 font "sans-serif,12" background rgb "white"
set output ARG2
set encoding utf8
set border 3 lc rgb "#8b969a"
set tics out nomirror scale 0.4 textcolor rgb "#34424b"
set grid xtics ytics back lc rgb "#e3e8e9"
set key off
set multiplot layout 2,3 rowsfirst margins 0.10,0.98,0.13,0.82 spacing 0.09,0.14 \
    title "SVT-AV1 preset 6 on Mandelbrot\nFive independent encodes per target · 1080p30 · axes fitted to each target" font ",15"
array rates[3] = [1, 3, 8]
decade(x) = 10.0 ** floor(log10(x))
steps(x) = x <= 1 ? 1 : x <= 2 ? 2 : x <= 5 ? 5 : 10
tick(x) = decade(x) * steps(x / decade(x))
span(lo,hi) = hi - lo < 0.02 ? 0.02 : hi - lo
do for [metric=3:4] {
    do for [panel=1:3] {
        rate = rates[panel]
        set title (metric == 3 ? sprintf("%d Mbps target", rate) : "")
        set xlabel (metric == 4 ? "Achieved video bitrate (Mbps)" : "")
        set ylabel (panel > 1 ? "" : (metric == 3 ? "VMAF v1" : "Luma PSNR (dB)"))
        set autoscale
        stats ARG1 using (column(1) == rate ? column(2) : 1/0):(column(metric)) nooutput
        dx = span(STATS_min_x,STATS_max_x)
        dy = span(STATS_min_y,STATS_max_y)
        set xrange [STATS_min_x - 0.15*dx : STATS_max_x + 0.15*dx]
        set yrange [STATS_min_y - 0.15*dy : STATS_max_y + 0.15*dy]
        set xtics tick(dx/4.0)
        set ytics tick(dy/4.0)
        set format x "%.2f"
        set format y "%.2f"
        plot ARG1 using (column(1) == rate ? column(2) : 1/0):(column(metric)) \
            with points pointtype 7 pointsize 1.1 lc rgb (metric == 3 ? "#175e78" : "#944b28")
    }
}
unset multiplot
