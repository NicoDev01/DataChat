import { useEffect, useMemo, useRef, useState } from "react";
import { columnLabel, kpiLabel } from "../labels";
import * as echarts from "echarts/core";
import {
  BarChart,
  HeatmapChart,
  LineChart,
  PieChart,
  ScatterChart,
  TreemapChart,
} from "echarts/charts";
import {
  DataZoomComponent,
  GridComponent,
  LegendComponent,
  TitleComponent,
  TooltipComponent,
  VisualMapComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import {
  Activity,
  BarChart2,
  BarChart3,
  Download,
  Gauge,
  Grid3x3,
  Layers,
  LayoutGrid,
  PieChart as PieIcon,
  ScatterChart as ScatterIcon,
  SlidersHorizontal,
  TrendingUp,
} from "lucide-react";
import type { ChartConfig, ChartType } from "../types";

echarts.use([
  BarChart,
  LineChart,
  PieChart,
  ScatterChart,
  HeatmapChart,
  TreemapChart,
  GridComponent,
  TitleComponent,
  TooltipComponent,
  LegendComponent,
  VisualMapComponent,
  DataZoomComponent,
  CanvasRenderer,
]);

// Ruhige B2B-Farbpalette (Forest Emerald + Deep Pine + Soft Sage + Warm Amber + Slate)
const PALETTE_LIGHT = [
  "#1d7347",
  "#123d26",
  "#66b88e",
  "#b87414",
  "#3e5c76",
  "#84948a",
  "#c24d3a",
  "#4c7c62",
];

const PALETTE_DARK = [
  "#46b87c",
  "#8cd4ad",
  "#2a7a50",
  "#e6a64c",
  "#7aa2c4",
  "#96a69c",
  "#e07b6b",
  "#68a684",
];

function unitLabel(unit?: string): string {
  if (unit === "currency") return " €";
  if (unit === "percent") return " %";
  return unit && /^(USD|GBP|CHF|INR|\$|¥)$/.test(unit) ? " " + unit : "";
}

function formatVal(val: unknown, unit?: string): string {
  if (val === null || val === undefined) return "—";
  if (typeof val !== "number") return String(val);
  return val.toLocaleString("de-DE", { maximumFractionDigits: 6 }) + unitLabel(unit);
}

// Kacheln: gerundet lesbar (10.371,47 €). Der volle Wert steht im Tooltip und in der Tabelle.
function formatKpi(val: unknown, unit?: string): string {
  if (typeof val !== "number") return formatVal(val, unit);
  const abs = Math.abs(val);
  const digits = unit === "currency" || unit === "money" ? { minimumFractionDigits: 2, maximumFractionDigits: 2 }
    : { maximumFractionDigits: unit === "percent" || abs >= 100 ? 1 : abs >= 1 ? 2 : 4 };
  return val.toLocaleString("de-DE", digits) + unitLabel(unit);
}

function formatAxis(val: number, unit?: string): string {
  const abs = Math.abs(val);
  let base: string;
  if (abs >= 1_000_000) base = `${(val / 1_000_000).toFixed(1)}M`;
  else if (abs >= 1_000) base = `${(val / 1_000).toFixed(0)}k`;
  else base = val.toLocaleString("de-DE", { maximumFractionDigits: 1 });
  return base + unitLabel(unit);
}

const SWITCHER_META: Record<string, { label: string; Icon: typeof BarChart3 }> = {
  bar: { label: "Balken", Icon: BarChart3 },
  stacked_bar: { label: "Gestapelt", Icon: Layers },
  line: { label: "Linie", Icon: TrendingUp },
  area: { label: "Fläche", Icon: Activity },
  combo: { label: "Kombi", Icon: SlidersHorizontal },
  pie: { label: "Kreis", Icon: PieIcon },
  gauge: { label: "Fortschritt", Icon: Gauge },
  treemap: { label: "Anteile", Icon: LayoutGrid },
  histogram: { label: "Verteilung", Icon: BarChart2 },
  scatter: { label: "Streu", Icon: ScatterIcon },
  heatmap: { label: "Heatmap", Icon: Grid3x3 },
  waterfall: { label: "Wasserfall", Icon: BarChart3 },
};

const capLabel = columnLabel;

interface Props {
  chart: ChartConfig;
  title?: string;
  compact?: boolean;
  bare?: boolean;
  height?: number;
}

export function ChartView({ chart, title, compact = false, bare = false, height }: Props) {
  if (chart.type === "none") return null;

  // KPI-Highlight-Karten im Fernly-Stil
  if (chart.type === "kpi" && chart.kpis && chart.kpis.length > 0) {
    return (
      <div className={compact ? "grid grid-cols-2 gap-3" : "mt-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3"}>
        {chart.kpis.map((kpi, idx) => (
          <div
            key={idx}
            className={`rounded-[18px] px-5 py-4 ${idx === 0 ? "dc-hero-card" : "border"}`}
            style={
              idx === 0
                ? undefined
                : { background: "var(--surface)", borderColor: "var(--border)", boxShadow: "var(--shadow-sm)" }
            }
          >
            <p
              className="text-[12px] font-medium leading-snug line-clamp-2"
              style={{ color: idx === 0 ? "rgba(241,248,243,0.78)" : "var(--text-tertiary)" }}
            >
              {kpiLabel(kpi.label)}
            </p>
            <p
              className="mt-2 text-3xl font-semibold tracking-tight truncate"
              style={{ color: idx === 0 ? "#f1f8f3" : "var(--text-primary)" }}
              title={formatVal(kpi.value, kpi.unit)}
            >
              {formatKpi(kpi.value, kpi.unit)}
            </p>
          </div>
        ))}
      </div>
    );
  }

  return <InteractiveChart key={chart.type} chart={chart} title={title} compact={compact} bare={bare} height={height} />;
}

function escapeTooltip(value: unknown) {
  return String(value).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function InteractiveChart({ chart, title, compact, bare, height }: Props) {
  const [selectedType, setSelectedType] = useState<ChartType>(chart.type);
  const [themeTick, setThemeTick] = useState(0);
  const containerRef = useRef<HTMLDivElement>(null);
  const instanceRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    setSelectedType(chart.type);
  }, [chart.type]);

  useEffect(() => {
    const obs = new MutationObserver(() => setThemeTick((t) => t + 1));
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => obs.disconnect();
  }, []);

  const [narrow, setNarrow] = useState(false);
  const available = chart.available_types?.length ? chart.available_types : [chart.type];
  const activeType = available.includes(selectedType) ? selectedType : chart.type;


  const isHorizontalBar = activeType === "bar" && Boolean(chart.horizontal);
  const chartHeight =
    height ??
    (activeType === "heatmap"
      ? Math.min(Math.max(290, (chart.heatmap?.y_labels.length || 4) * 44 + 80), 440)
      : isHorizontalBar
        ? Math.min(Math.max(260, chart.data.length * 38 + 48), 440)
        : 310);

  const option = useMemo(() => {
    const isDark = document.documentElement.dataset.theme === "dark";
    const palette = isDark ? PALETTE_DARK : PALETTE_LIGHT;
    const textPrimary = isDark ? "#eaf1ec" : "#131a15";
    const textSecondary = isDark ? "#9aa79e" : "#647068";
    const borderCol = isDark ? "#232f27" : "#e6ebe8";
    const surfaceCol = isDark ? "#161e18" : "#fdfdfc";

    const units = chart.units || {};
    const yKeys = chart.y_keys || [];
    const primaryUnit = yKeys[0] ? units[yKeys[0]] : "number";
    const secondaryKey = chart.secondary_y_key || null;
    const secondaryUnit = secondaryKey ? units[secondaryKey] : "number";

    const baseTooltip = {
      confine: true,
      backgroundColor: surfaceCol,
      borderColor: borderCol,
      borderWidth: 1,
      padding: [10, 14],
      extraCssText: isDark
        ? "border-radius:12px;box-shadow:0 12px 32px rgba(0,0,0,0.55)"
        : "border-radius:12px;box-shadow:0 10px 28px -8px rgba(19,26,21,0.18)",
      textStyle: { color: textPrimary, fontSize: 12.5, fontFamily: "Plus Jakarta Sans, sans-serif" },
    };

    // 1. HEATMAP
    if (activeType === "heatmap" && chart.heatmap) {
      const hm = chart.heatmap;
      return {
        animationDuration: 400,
        tooltip: {
          ...baseTooltip,
          position: "top",
          formatter: (p: { value: [number, number, number] }) => {
            const [xi, yi, v] = p.value;
            return `<div style="font-size:12px">
              <div style="color:${textSecondary};margin-bottom:2px">${escapeTooltip(hm.y_labels[yi])} × ${escapeTooltip(hm.x_labels[xi])}</div>
              <b style="font-family:JetBrains Mono,monospace;font-size:13px">${formatVal(v)}</b>
            </div>`;
          },
        },
        grid: { left: 86, right: 20, top: 16, bottom: 60 },
        xAxis: {
          type: "category",
          data: hm.x_labels,
          axisLine: { show: false },
          axisTick: { show: false },
          axisLabel: { color: textSecondary, fontSize: 11.5, fontFamily: "Plus Jakarta Sans, sans-serif" },
        },
        yAxis: {
          type: "category",
          data: hm.y_labels,
          axisLine: { show: false },
          axisTick: { show: false },
          axisLabel: { color: textSecondary, fontSize: 11.5, fontFamily: "Plus Jakarta Sans, sans-serif" },
        },
        visualMap: {
          min: hm.min,
          max: hm.max,
          calculable: false,
          orient: "horizontal",
          left: "center",
          bottom: 4,
          itemHeight: 130,
          itemWidth: 10,
          textStyle: { color: textSecondary, fontSize: 11 },
          inRange: {
            color: hm.diverging
              ? isDark
                ? ["#b55645", "#5a322c", "#1e2721", "#235c3d", "#46b87c"]
                : ["#c86452", "#eab5a8", "#f3f5f4", "#86cca4", "#1d7347"]
              : isDark
                ? ["#1c261f", "#276442", "#46b87c"]
                : ["#edf5f0", "#7cc69d", "#1d7347"],
          },
        },
        series: [
          {
            type: "heatmap",
            data: hm.points,
            label: {
              show: !compact && hm.x_labels.length <= 7 && hm.y_labels.length <= 7,
              fontSize: 11,
              fontWeight: 500,
              fontFamily: "JetBrains Mono, monospace",
              color: textPrimary,
              formatter: (p: { value: [number, number, number] }) =>
                typeof p.value[2] === "number"
                  ? p.value[2].toLocaleString("de-DE", { maximumFractionDigits: 2 })
                  : "",
            },
            itemStyle: { borderColor: surfaceCol, borderWidth: 4, borderRadius: 8 },
          },
        ],
      };
    }

    // 1.5 SEMI-CIRCLE PROGRESS GAUGE (Fernly-Style Halbkreis-Bogen)
    if (activeType === "gauge") {
      const yk = yKeys[0];
      const fallbackSegments =
        chart.data.length > 0 && yk
          ? chart.data.map((d) => ({
              name: capLabel(String(d[chart.x_key] ?? "")),
              value: Math.max(0, Number(d[yk] ?? 0)),
            }))
          : [];
      const rawGauge = chart.gauge ?? {
        value:
          fallbackSegments.length > 0
            ? Math.round(
                (fallbackSegments[0].value * 1000) /
                  Math.max(
                    1e-6,
                    fallbackSegments.reduce((acc, s) => acc + s.value, 0)
                  )
              ) / 10
            : 0,
        label: fallbackSegments[0]?.name || "Fortschritt",
        segments: fallbackSegments,
      };

      const segments = rawGauge.segments.map((s) => ({
        name: capLabel(s.name),
        value: s.value,
      }));
      const segTotal = segments.reduce((acc, s) => acc + s.value, 0) || 1;
      const trackColor = isDark ? "#232f27" : "#e3e8e4";
      const gaugeColors = segments.map((seg, i) => {
        if (seg.name.toLowerCase() === "übrige") return trackColor;
        if (i === 0) return isDark ? "#46b87c" : "#1d7347";
        if (i === 1) return isDark ? "#e6a64c" : "#b87414";
        if (i === 2) return isDark ? "#728279" : "#9aa8a0";
        return palette[i % palette.length];
      });

      const pctText = `${rawGauge.value.toLocaleString("de-DE", { maximumFractionDigits: 1 })} %`;
      return {
        color: gaugeColors,
        animationDuration: 520,
        title: {
          text: pctText,
          subtext: capLabel(rawGauge.label),
          left: "center",
          top: compact ? "48%" : "46%",
          itemGap: 6,
          textStyle: {
            color: textPrimary,
            fontSize: compact || narrow ? 26 : 44,
            fontWeight: 600,
            fontFamily: "Plus Jakarta Sans, sans-serif",
          },
          subtextStyle: {
            color: textSecondary,
            fontSize: 13.5,
            fontWeight: 500,
            fontFamily: "Plus Jakarta Sans, sans-serif",
          },
        },
        tooltip: {
          ...baseTooltip,
          trigger: "item",
          formatter: (p: { name: string; value: number }) => {
            const share = ((p.value / segTotal) * 100).toLocaleString("de-DE", {
              maximumFractionDigits: 1,
            });
            const isPctSeg = segments.length === 2 && segments[1].name.toLowerCase() === "übrige";
            const valStr = isPctSeg ? `${share} %` : `${formatVal(p.value, yk ? units[yk] : "number")} (${share} %)`;
            return `<b>${escapeTooltip(p.name)}</b><br/>${valStr}`;
          },
        },
        legend: {
          bottom: 4,
          left: "center",
          icon: "circle",
          itemWidth: 10,
          itemHeight: 10,
          itemGap: 20,
          textStyle: {
            color: textSecondary,
            fontSize: 12.5,
            fontFamily: "Plus Jakarta Sans, sans-serif",
          },
        },
        series: [
          {
            type: "pie",
            startAngle: 180,
            endAngle: 0,
            radius: ["70%", "100%"],
            center: ["50%", "72%"],
            padAngle: 3,
            avoidLabelOverlap: true,
            itemStyle: {
              borderRadius: 10,
              borderColor: surfaceCol,
              borderWidth: 2,
            },
            label: { show: false },
            emphasis: {
              scale: true,
              scaleSize: 5,
            },
            data: segments,
          },
        ],
      };
    }

    // 2. PIE / DONUT (mit direkter Beschriftung & Gesamt-Mitte)
    if (activeType === "pie") {
      const yk = yKeys[0];
      const pieData = chart.data.map((d) => ({
        name: String(d[chart.x_key] ?? ""),
        value: Math.max(0, Number(d[yk] ?? 0)),
      }));
      const totalSum = pieData.reduce((acc, item) => acc + item.value, 0);
      return {
        color: palette,
        animationDuration: 460,
        title: {
          text: formatAxis(totalSum, units[yk]),
          subtext: "Gesamt",
          left: "center",
          top: narrow ? "31%" : compact ? "38%" : "39%",
          itemGap: 4,
          textStyle: {
            color: textPrimary,
            fontSize: compact || narrow ? 16 : 22,
            fontWeight: 600,
            fontFamily: "Plus Jakarta Sans, sans-serif",
          },
          subtextStyle: {
            color: textSecondary,
            fontSize: 11.5,
            fontFamily: "Plus Jakarta Sans, sans-serif",
          },
        },
        tooltip: {
          ...baseTooltip,
          trigger: "item",
          formatter: (p: { name: string; value: number; percent: number }) =>
            `<b>${escapeTooltip(p.name)}</b><br/>${formatVal(p.value, units[yk])} (${p.percent.toLocaleString("de-DE")} %)`,
        },
        legend: {
          bottom: 2,
          left: "center",
          type: narrow ? "scroll" : "plain",
          orient: narrow ? "vertical" : "horizontal",
          height: narrow ? 80 : undefined,
          formatter: (name: string) => {
            if (!narrow) return name;
            const value = pieData.find(d => d.name === name)?.value ?? 0;
            const pct = (value / (totalSum || 1)).toLocaleString("de-DE", {style: "percent", maximumFractionDigits: 1});
            return name + "   " + pct;
          },
          icon: "circle",
          textStyle: {
            color: textSecondary,
            fontSize: 12.5,
            fontFamily: "Plus Jakarta Sans, sans-serif",
          },
          itemWidth: 9,
          itemHeight: 9,
          itemGap: narrow ? 9 : 18,
        },
        series: [
          {
            type: "pie",
            radius: narrow ? ["44%", "64%"] : ["48%", "73%"],
            center: ["50%", narrow ? "38%" : "46%"],
            padAngle: 2.5,
            itemStyle: { borderRadius: 9, borderColor: surfaceCol, borderWidth: 3 },
            label: compact || narrow
              ? { show: false }
              : {
                  show: true,
                  formatter: (p: { name: string; percent: number }) =>
                    `{name|${p.name}}\n{pct|${Number(p.percent).toLocaleString("de-DE", {
                      maximumFractionDigits: 1,
                    })}\u00A0%}`,
                  rich: {
                    name: {
                      color: textPrimary,
                      fontSize: 12,
                      fontWeight: 600,
                      lineHeight: 16,
                      fontFamily: "Plus Jakarta Sans, sans-serif",
                    },
                    pct: {
                      color: textSecondary,
                      fontSize: 11.5,
                      fontFamily: "JetBrains Mono, monospace",
                      lineHeight: 15,
                    },
                  },
                },
            labelLine: compact || narrow
              ? { show: false }
              : {
                  show: true,
                  length: 14,
                  length2: 14,
                  smooth: 0.2,
                  lineStyle: { color: borderCol, width: 1.5 },
                },
            data: pieData,
          },
        ],
      };
    }

    // 2.5 TREEMAP (Anteile bei vielen Kategorien)
    if (activeType === "treemap") {
      const yk = yKeys[0];
      const totalSum = chart.data.reduce((acc, d) => acc + Math.max(0, Number(d[yk] ?? 0)), 0) || 1;
      return {
        color: palette,
        animationDuration: 420,
        tooltip: {
          ...baseTooltip,
          trigger: "item",
          formatter: (p: { name: string; value: number }) => {
            const pct = ((p.value / totalSum) * 100).toLocaleString("de-DE", {
              maximumFractionDigits: 1,
            });
            return `<b>${escapeTooltip(p.name)}</b><br/>${formatVal(p.value, units[yk])} (${pct} %)`;
          },
        },
        series: [
          {
            type: "treemap",
            roam: false,
            nodeClick: false,
            breadcrumb: { show: false },
            left: 4,
            right: 4,
            top: 8,
            bottom: 8,
            itemStyle: {
              borderRadius: 10,
              borderColor: surfaceCol,
              borderWidth: 3,
              gapWidth: 3,
            },
            label: {
              show: true,
              formatter: (p: { name: string; value: number }) =>
                `${p.name}\n${formatAxis(p.value, units[yk])}`,
              color: "#f4faf6",
              fontSize: 12,
              fontWeight: 600,
              lineHeight: 17,
              fontFamily: "Plus Jakarta Sans, sans-serif",
            },
            data: chart.data.map((d, i) => ({
              name: String(d[chart.x_key] ?? ""),
              value: Math.max(0, Number(d[yk] ?? 0)),
              itemStyle: { color: palette[i % palette.length] },
            })),
          },
        ],
      };
    }

    // 3. SCATTER
    if (activeType === "scatter") {
      const yk = yKeys[0];
      const xUnit = units[chart.x_key];
      const yUnit = units[yk];
      return {
        color: palette,
        animationDuration: 350,
        tooltip: {
          ...baseTooltip,
          trigger: "item",
          formatter: (p: { value: [number, number] }) =>
            `${escapeTooltip(chart.x_key)}: <b>${formatVal(p.value[0], xUnit)}</b><br/>${escapeTooltip(yk)}: <b>${formatVal(p.value[1], yUnit)}</b>`,
        },
        grid: { left: 60, right: 24, top: 20, bottom: 44 },
        xAxis: {
          type: "value",
          name: chart.x_key,
          nameLocation: "middle",
          nameGap: 28,
          nameTextStyle: { color: textSecondary, fontSize: 11.5 },
          splitLine: { lineStyle: { color: borderCol, type: "dashed" } },
          axisLabel: { color: textSecondary, fontSize: 11, formatter: (v: number) => formatAxis(v, xUnit) },
        },
        yAxis: {
          type: "value",
          splitLine: { lineStyle: { color: borderCol, type: "dashed" } },
          axisLabel: { color: textSecondary, fontSize: 11, formatter: (v: number) => formatAxis(v, yUnit) },
        },
        series: [
          {
            type: "scatter",
            symbolSize: 10,
            itemStyle: { opacity: 0.85 },
            data: chart.data.map((d) => [Number(d[chart.x_key] ?? 0), Number(d[yk] ?? 0)]),
          },
        ],
      };
    }

    // WASSERFALL: unsichtbare Basis plus Beitrag je Segment, Start- und Endwert als volle Balken
    if (activeType === "waterfall") {
      const unit = units.value;
      const up = isDark ? "#46b87c" : "#1d7347";
      const down = isDark ? "#e5735f" : "#c2412d";
      const total = isDark ? "#7d8a82" : "#8a968e";
      const labels = chart.data.map(d => String(d.label ?? ""));
      return {
        animationDuration: 400,
        grid: { left: 8, right: 16, top: 28, bottom: 8, containLabel: true },
        tooltip: {
          ...baseTooltip,
          trigger: "axis",
          axisPointer: { type: "shadow" },
          formatter: (params: { dataIndex: number }[]) => {
            const d = chart.data[params[0]?.dataIndex ?? 0];
            const v = Number(d.value);
            const text = d.kind === "total" ? formatVal(v, unit) : (v > 0 ? "+" : "") + formatVal(v, unit);
            return `<b>${escapeTooltip(d.label)}</b><br/>${text}`;
          },
        },
        xAxis: {
          type: "category", data: labels, axisLine: { show: false }, axisTick: { show: false },
          axisLabel: { color: textSecondary, fontSize: 11.5, rotate: labels.length > 7 ? 24 : 0, overflow: "truncate", width: 110 },
        },
        yAxis: {
          type: "value", splitNumber: 4, scale: true,
          splitLine: { lineStyle: { color: borderCol, type: "dashed" } },
          axisLabel: { color: textSecondary, fontSize: 11, fontFamily: "JetBrains Mono, monospace", formatter: (v: number) => formatAxis(v, unit) },
        },
        series: [
          { type: "bar", stack: "w", silent: true, itemStyle: { color: "transparent" },
            data: chart.data.map(d => Number(d.base ?? 0)) },
          { type: "bar", stack: "w", barMaxWidth: 44,
            label: { show: !compact, position: "top", color: textPrimary, fontSize: 11,
              formatter: (p: { dataIndex: number }) => {
                const d = chart.data[p.dataIndex];
                const v = Number(d.value);
                return (d.kind === "up" ? "+" : d.kind === "down" ? "−" : "") + formatAxis(Math.abs(v), unit);
              } },
            data: chart.data.map(d => ({
              value: Math.abs(Number(d.value)),
              itemStyle: { color: d.kind === "up" ? up : d.kind === "down" ? down : total, borderRadius: [4, 4, 4, 4] },
            })) },
        ],
      };
    }

    // 4. CARTESIAN (Bar, Horizontal Bar, Stacked Bar, Histogram, Line, Area, Combo Dual-Axis)
    const xCategories = chart.data.map((d) => String(d[chart.x_key] ?? ""));
    const showZoom = !compact && !bare && xCategories.length > (isHorizontalBar ? 12 : 20);
    // Reihen mit anderer Einheit (Anzahl neben €) bekommen in jeder Ansicht eine eigene Achse, sonst liegt die
    // kleinere Reihe als flache Linie bei null.
    const isCombo = secondaryKey !== null && !isHorizontalBar && ["combo", "line", "area", "bar"].includes(activeType);
    const isHistogram = activeType === "histogram";

    const series = yKeys.map((key, idx) => {
      const isSecondary = isCombo && key === secondaryKey;
      const isLine = activeType === "line" || activeType === "area" || (activeType === "combo" && isSecondary);
      const isArea = activeType === "area" && !isSecondary;
      const isStacked = activeType === "stacked_bar";
      const isForecast = key.toLowerCase().includes("progn");
      const seriesColor = isSecondary || isForecast ? palette[3] : palette[idx % palette.length];

      return {
        name: key,
        type: isLine ? "line" : "bar",
        yAxisIndex: isSecondary ? 1 : 0,
        stack: isStacked ? "total" : undefined,
        smooth: false,
        symbol: "circle",
        symbolSize: isLine ? (xCategories.length <= 16 ? 7 : 0) : 0,
        itemStyle: {
          color: seriesColor,
          borderRadius: !isLine
            ? isStacked
              ? idx === yKeys.length - 1
                ? [6, 6, 0, 0]
                : [0, 0, 0, 0]
              : isHistogram
                ? [6, 6, 0, 0]
                : isHorizontalBar
                  ? [0, 8, 8, 0]
                  : [8, 8, 2, 2]
            : undefined,
        },
        lineStyle: isLine
          ? {
              width: isForecast ? 2.2 : 2.6,
              color: seriesColor,
              type: isForecast ? "dashed" : "solid",
            }
          : undefined,
        areaStyle: isArea
          ? {
              color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
                { offset: 0, color: isDark ? "rgba(70,184,124,0.28)" : "rgba(29,115,71,0.22)" },
                { offset: 1, color: isDark ? "rgba(70,184,124,0.01)" : "rgba(29,115,71,0.01)" },
              ]),
            }
          : undefined,
        barMaxWidth: isHistogram ? 64 : isHorizontalBar ? 20 : 38,
        barCategoryGap: isHistogram ? "8%" : "38%",
        data: chart.data.map((d, i) => {
          if (isLine && isForecast && d[key] == null && d[yKeys[0]] != null && chart.data[i+1]?.[key] != null) {
            return { value: Number(d[yKeys[0]]), symbol: "none", tooltip: { show: false } };
          }
          return d[key] == null ? null : Number(d[key]);
        }),
      };
    });

    const catAxis = {
      type: "category" as const,
      data: xCategories,
      inverse: isHorizontalBar,
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: {
        color: textSecondary,
        fontSize: 11.5,
        margin: 12,
        fontFamily: "Plus Jakarta Sans, sans-serif",
        rotate: !isHorizontalBar && xCategories.length > 9 ? 24 : 0,
        width: isHorizontalBar ? (narrow ? 86 : 148) : undefined,
        overflow: "truncate",
      },
    };

    const valAxisPrimary = {
      type: "value" as const,
      splitNumber: 4,
      splitLine: { lineStyle: { color: borderCol, type: "dashed" as const } },
      axisLabel: {
        color: textSecondary,
        fontSize: 11,
        fontFamily: "JetBrains Mono, monospace",
        formatter: (v: number) => formatAxis(v, primaryUnit),
      },
    };

    const yAxis = isHorizontalBar
      ? catAxis
      : isCombo
        ? [
            valAxisPrimary,
            {
              type: "value" as const,
              splitNumber: 4,
              splitLine: { show: false },
              axisLabel: {
                color: textSecondary,
                fontSize: 11,
                fontFamily: "JetBrains Mono, monospace",
                formatter: (v: number) => formatAxis(v, secondaryUnit),
              },
            },
          ]
        : valAxisPrimary;

    return {
      color: palette,
      animationDuration: 420,
      tooltip: {
        ...baseTooltip,
        trigger: "axis",
        axisPointer: {
          type:
            activeType === "bar" || activeType === "stacked_bar" || activeType === "histogram"
              ? "shadow"
              : "line",
          shadowStyle: { color: isDark ? "rgba(255,255,255,0.03)" : "rgba(19,26,21,0.035)" },
          lineStyle: { color: borderCol, type: "dashed" },
        },
        formatter: (params: Array<{ axisValueLabel?: string; seriesName: string; value: unknown; color: string }>) => {
          if (!Array.isArray(params) || !params.length) return "";
          const head = `<div style="font-size:11.5px;color:${textSecondary};margin-bottom:6px;font-weight:500">${escapeTooltip(params[0].axisValueLabel ?? "")}</div>`;
          const rowsHtml = params
            .filter((p) => p.value !== null && p.value !== undefined)
            .map(
              (p) =>
                `<div style="display:flex;align-items:center;justify-content:space-between;gap:16px;margin:3px 0">
                  <span style="display:inline-flex;align-items:center;gap:7px;font-size:12px"><span style="width:8px;height:8px;border-radius:999px;background:${p.color};display:inline-block"></span>${escapeTooltip(p.seriesName)}</span>
                  <b style="font-family:JetBrains Mono,monospace;font-size:12.5px">${formatVal(p.value, units[p.seriesName])}</b>
                </div>`
            )
            .join("");
          return head + rowsHtml;
        },
      },
      legend:
        yKeys.length > 1
          ? {
              top: 0,
              left: 0,
              icon: "circle",
              formatter: capLabel,
              itemWidth: 8,
              itemHeight: 8,
              itemGap: 18,
              textStyle: { color: textSecondary, fontSize: 12 },
            }
          : undefined,
      grid: {
        left: isHorizontalBar ? (narrow ? 102 : 164) : narrow ? 50 : 64,
        right: isCombo ? 58 : 20,
        top: yKeys.length > 1 ? 40 : 18,
        bottom: showZoom ? 56 : !isHorizontalBar && xCategories.length > 9 ? 46 : 30,
      },
      xAxis: isHorizontalBar ? valAxisPrimary : catAxis,
      yAxis,
      dataZoom: showZoom
        ? [{ type: "slider", ...(isHorizontalBar
            ? { yAxisIndex: 0, width: 12, right: 0, startValue: 0, endValue: 11 }
            : { height: 18, bottom: 6 }), borderColor: borderCol }]
        : undefined,
      series,
    };
  }, [chart, activeType, isHorizontalBar, compact, bare, themeTick, narrow]);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    let inst = echarts.getInstanceByDom(el);
    if (!inst) {
      inst = echarts.init(el, undefined, { renderer: "canvas" });
    }
    instanceRef.current = inst;
    inst.setOption(el.closest(".report-body") ? { ...option, animation: false } : option, { notMerge: true });

    const ro = new ResizeObserver(() => {
      setNarrow(el.clientWidth < 460);
      inst?.resize();
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [option]);

  useEffect(() => {
    return () => {
      instanceRef.current?.dispose();
      instanceRef.current = null;
    };
  }, []);

  const handleDownloadPng = () => {
    const inst = instanceRef.current;
    if (!inst) return;
    const isDark = document.documentElement.dataset.theme === "dark";
    const url = inst.getDataURL({
      type: "png",
      pixelRatio: 2,
      backgroundColor: isDark ? "#161e18" : "#fdfdfc",
    });
    const a = document.createElement("a");
    a.href = url;
    a.download = `${(title || chart.y_keys[0] || "datachat_chart").replace(/[^a-z0-9_-]/gi, "_").slice(0, 48)}.png`;
    document.body.appendChild(a);
    a.click();
    a.remove();
  };

  if (bare) {
    return <div ref={containerRef} style={{ width: "100%", height: chartHeight }} />;
  }

  return (
    <div
      className={compact ? "rounded-[18px] border p-3.5" : "mt-4 rounded-[20px] border p-5"}
      style={{ background: "var(--bg-subtle)", borderColor: "var(--border)" }}
    >
      {!compact && (
        <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
          <div className="min-w-0">
            {title && (
              <p className="text-sm font-semibold truncate" style={{ color: "var(--text-primary)" }}>
                {title}
              </p>
            )}
            <span className="text-xs" style={{ color: "var(--text-tertiary)" }}>
              {chart.y_keys.slice(0, 3).map(capLabel).join(" · ")}
              {chart.y_keys.length > 3 ? ` (+${chart.y_keys.length - 3})` : ""}
              {chart.x_key ? ` nach ${capLabel(chart.x_key)}` : ""}
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {available.length > 1 && (
              <div
                className="inline-flex flex-wrap items-center gap-0.5 p-1 rounded-full border"
                style={{ background: "var(--surface)", borderColor: "var(--border)" }}
              >
                {available.map((t) => {
                  const meta = SWITCHER_META[t];
                  if (!meta) return null;
                  const Icon = meta.Icon;
                  const active = activeType === t;
                  return (
                    <button
                      key={t}
                      type="button"
                      onClick={() => setSelectedType(t)}
                      title={meta.label}
                      aria-label={meta.label}
                      aria-pressed={active}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11.5px] font-medium transition-colors"
                      style={{
                        background: active ? "var(--accent-soft)" : "transparent",
                        color: active ? "var(--accent)" : "var(--text-tertiary)",
                      }}
                    >
                      <Icon className="w-3 h-3" />
                      <span className="hidden xl:inline">{meta.label}</span>
                    </button>
                  );
                })}
              </div>
            )}

            <button
              type="button"
              onClick={handleDownloadPng}
              title="Diagramm als hochauflösendes PNG herunterladen"
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-full border text-[11.5px] font-mono hover:bg-[var(--bg-hover)]"
              style={{
                background: "var(--surface)",
                borderColor: "var(--border)",
                color: "var(--text-secondary)",
              }}
            >
              <Download className="w-3 h-3" />
              PNG
            </button>
          </div>
        </div>
      )}

      <div ref={containerRef} data-chart-view role="img" aria-label={title || chart.y_keys.map(capLabel).join(", ")} style={{ width: "100%", height: chartHeight }} />
    </div>
  );
}

export default ChartView;
