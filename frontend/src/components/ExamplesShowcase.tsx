import { useEffect, useState } from "react";
import { AnimatePresence, MotionConfig, motion } from "motion/react";
import {
  ArrowUpRight,
  BarChart3,
  ChevronLeft,
  ChevronRight,
  Code2,
  Loader2,
} from "lucide-react";
import type { ChartConfig } from "../types";
import { ChartView } from "./ChartView";

export interface ExampleAnalysis {
  id: string;
  shortTitle: string;
  chartLabel: string;
  engine: "sql" | "python";
  question: string;
  insight: string;
  kpiLabel: string;
  kpiValue: string;
  kpiNote: string;
  chartTitle: string;
  code: string;
  chart: ChartConfig;
}

import examples from "./examples.json";

export const SHOWCASE_EXAMPLES = examples as unknown as ExampleAnalysis[];

const E_OUT: [number, number, number, number] = [0.22, 1, 0.36, 1];

interface Props {
  onTryExample: (example: ExampleAnalysis) => Promise<void>;
}

export function ExamplesShowcase({ onTryExample }: Props) {
  const [index, setIndex] = useState(0);
  const [direction, setDirection] = useState(1);
  const [panelView, setPanelView] = useState<"chart" | "code">("chart");
  const [error, setError] = useState("");
  const [running, setRunning] = useState(false);

  const total = SHOWCASE_EXAMPLES.length;
  const active = SHOWCASE_EXAMPLES[index];

  const goTo = (nextIdx: number) => {
    const normalized = (nextIdx + total) % total;
    setDirection(normalized >= index ? 1 : -1);
    setIndex(normalized);
    setPanelView("chart");
  };

  const step = (delta: number) => {
    setDirection(delta);
    setIndex((i) => (i + delta + total) % total);
    setPanelView("chart");
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
      if (e.key === "ArrowRight") step(1);
      if (e.key === "ArrowLeft") step(-1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const handleRun = async () => {
    if (running) return;
    setRunning(true);
    try {
      setError("");
      await onTryExample(active);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Das Beispiel konnte nicht geladen werden.");
    } finally {
      setRunning(false);
    }
  };

  return (
    <MotionConfig reducedMotion="user">
      <section id="beispiele" className="scroll-mt-20 w-full max-w-6xl mx-auto text-left">
        {error && <p role="alert" className="mb-4 text-[var(--red)]">{error}</p>}
        <div className="flex flex-wrap items-end justify-between gap-4 mb-7 px-1">
          <div>
            <p className="text-xs font-semibold uppercase tracking-[0.09em] mb-2" style={{ color: "var(--accent)" }}>
              Beispiele
            </p>
            <h2
              className="text-2xl sm:text-[34px] font-semibold leading-[1.12] tracking-[-0.03em]"
              style={{ color: "var(--text-primary)" }}
            >
              Was verraten die Verkaufsdaten?
            </h2>
          </div>

          <div className="flex items-center gap-3">
            <span className="text-xs font-mono" style={{ color: "var(--text-tertiary)" }}>
              {String(index + 1).padStart(2, "0")} / {String(total).padStart(2, "0")}
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => step(-1)}
                aria-label="Vorheriges Beispiel"
                className="w-10 h-10 rounded-full flex items-center justify-center border transition-colors hover:bg-[var(--bg-hover)]"
                style={{
                  background: "var(--surface)",
                  borderColor: "var(--border)",
                  color: "var(--text-primary)",
                  boxShadow: "var(--shadow-sm)",
                }}
              >
                <ChevronLeft className="w-4 h-4" />
              </button>
              <button
                type="button"
                onClick={() => step(1)}
                aria-label="Nächstes Beispiel"
                className="w-10 h-10 rounded-full flex items-center justify-center border transition-colors hover:bg-[var(--bg-hover)]"
                style={{
                  background: "var(--surface)",
                  borderColor: "var(--border)",
                  color: "var(--text-primary)",
                  boxShadow: "var(--shadow-sm)",
                }}
              >
                <ChevronRight className="w-4 h-4" />
              </button>
            </div>
          </div>
        </div>

        {/* Themen-Auswahl */}
        <div className="mb-6 overflow-x-auto pb-1">
          <div
            role="tablist"
            aria-label="Beispiele auswählen"
            className="inline-flex items-center gap-1 p-1.5 rounded-full border"
            style={{
              background: "var(--surface)",
              borderColor: "var(--border)",
              boxShadow: "var(--shadow-sm)",
            }}
          >
            {SHOWCASE_EXAMPLES.map((ex, i) => {
              const isSelected = i === index;
              return (
                <button
                  key={ex.id}
                  type="button"
                  role="tab"
                  aria-selected={isSelected}
                  onClick={() => goTo(i)}
                  className="relative px-4 py-2 rounded-full text-xs sm:text-[13px] font-medium whitespace-nowrap transition-colors"
                  style={{ color: isSelected ? "#f2f8f4" : "var(--text-secondary)" }}
                >
                  {isSelected && (
                    <motion.span
                      layoutId="examples-carousel-pill"
                      className="dc-primary-btn absolute inset-0 rounded-full"
                      transition={{ type: "spring", bounce: 0, duration: 0.42 }}
                    />
                  )}
                  <span className="relative">{ex.shortTitle}</span>
                </button>
              );
            })}
          </div>
        </div>

        {/* Große, ruhige Bühne */}
        <div
          className="rounded-[28px] p-4 sm:p-6 border overflow-hidden"
          style={{
            background: "var(--bg-subtle)",
            borderColor: "var(--border)",
          }}
        >
          <AnimatePresence mode="wait" initial={false} custom={direction}>
            <motion.div
              key={active.id}
              custom={direction}
              initial={{ opacity: 0, x: direction * 24 }}
              animate={{ opacity: 1, x: 0, transition: { duration: 0.36, ease: E_OUT } }}
              exit={{ opacity: 0, x: direction * -24, transition: { duration: 0.18 } }}
              className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-stretch"
            >
              {/* Linke Spalte: Klar getrennte Frage & Antwort + zentrale Kennzahl */}
              <div className="lg:col-span-5 min-w-0 flex flex-col gap-5">
                <div
                  className="rounded-[22px] p-6 sm:p-7 flex-1 flex flex-col justify-between gap-6"
                  style={{
                    background: "var(--surface)",
                    boxShadow: "var(--shadow-sm)",
                  }}
                >
                  {/* FRAGE */}
                  <div>
                    <div className="flex items-center justify-between gap-2 mb-3">
                      <span
                        className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.09em]"
                        style={{ color: "var(--accent)" }}
                      >
                        <span className="w-1.5 h-1.5 rounded-full" style={{ background: "var(--accent)" }} />
                        Frage
                      </span>
                      <span
                        className="text-[11px] font-medium px-2.5 py-0.5 rounded-full"
                        style={{ background: "var(--bg-subtle)", color: "var(--text-tertiary)" }}
                      >
                        {active.chartLabel}
                      </span>
                    </div>
                    <h3
                      className="text-xl sm:text-[23px] font-semibold leading-[1.25] tracking-[-0.025em]"
                      style={{ color: "var(--text-primary)" }}
                    >
                      {active.question}
                    </h3>
                  </div>

                  {/* ANTWORT */}
                  <div className="pt-5 border-t" style={{ borderColor: "var(--border)" }}>
                    <span
                      className="block text-[11px] font-semibold uppercase tracking-[0.09em] mb-2"
                      style={{ color: "var(--text-tertiary)" }}
                    >
                      Antwort
                    </span>
                    <p
                      className="text-[14.5px] leading-relaxed"
                      style={{ color: "var(--text-secondary)" }}
                    >
                      {active.insight}
                    </p>
                  </div>
                </div>

                {/* Zentrale Kennzahl mit direktem Start */}
                <div className="dc-hero-card rounded-[22px] p-6 flex flex-col justify-between min-h-[176px] relative overflow-hidden">
                  <div className="flex items-start justify-between gap-3">
                    <span className="text-[13.5px] font-medium text-[#d7ede0]">
                      {active.kpiLabel}
                    </span>
                    <button
                      type="button"
                      onClick={handleRun}
                      disabled={running}
                      aria-label={`Beispiel „${active.shortTitle}“ selbst ausprobieren`}
                      title="Im Beispiel testen"
                      className="w-10 h-10 rounded-full bg-[#f1f8f3] text-[#103823] flex items-center justify-center transition-transform duration-300 hover:rotate-45 disabled:opacity-60 shrink-0"
                    >
                      {running ? (
                        <Loader2 className="w-4 h-4 animate-spin" />
                      ) : (
                        <ArrowUpRight className="w-5 h-5" />
                      )}
                    </button>
                  </div>

                  <div className="mt-4">
                    <p className="text-4xl sm:text-[44px] font-semibold leading-none tracking-[-0.04em] text-[#f4faf6]">
                      {active.kpiValue}
                    </p>
                    <p className="mt-2.5 text-xs text-[#b9dec8]">{active.kpiNote}</p>
                  </div>
                </div>
              </div>

              {/* Rechte Spalte: Großes Diagramm ODER Abfrage */}
              <div
                className="lg:col-span-7 min-w-0 rounded-[22px] p-6 sm:p-8 flex flex-col justify-between min-h-[470px]"
                style={{
                  background: "var(--surface)",
                  boxShadow: "var(--shadow-sm)",
                }}
              >
                <div className="flex flex-wrap items-center justify-between gap-3 mb-5">
                  <h4
                    className="text-[16px] font-semibold tracking-[-0.015em]"
                    style={{ color: "var(--text-primary)" }}
                  >
                    {active.chartTitle}
                  </h4>

                  <div
                    className="inline-flex items-center p-1 rounded-full border"
                    style={{ background: "var(--bg-subtle)", borderColor: "var(--border)" }}
                  >
                    <button
                      type="button"
                      onClick={() => setPanelView("chart")}
                      className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-medium transition-colors"
                      style={{
                        background: panelView === "chart" ? "var(--surface)" : "transparent",
                        color: panelView === "chart" ? "var(--text-primary)" : "var(--text-tertiary)",
                        boxShadow: panelView === "chart" ? "var(--shadow-sm)" : "none",
                      }}
                    >
                      <BarChart3 className="w-3.5 h-3.5" />
                      Diagramm
                    </button>
                    <button
                      type="button"
                      onClick={() => setPanelView("code")}
                      className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-medium transition-colors"
                      style={{
                        background: panelView === "code" ? "var(--surface)" : "transparent",
                        color: panelView === "code" ? "var(--text-primary)" : "var(--text-tertiary)",
                        boxShadow: panelView === "code" ? "var(--shadow-sm)" : "none",
                      }}
                    >
                      <Code2 className="w-3.5 h-3.5" />
                      Abfrage
                    </button>
                  </div>
                </div>

                <div className="flex-1 min-w-0 flex items-center">
                  {panelView === "chart" ? (
                    <div className="w-full min-w-0">
                      <ChartView chart={active.chart} bare height={350} />
                    </div>
                  ) : (
                    <pre
                      className="w-full h-[350px] overflow-auto rounded-[16px] p-5 font-mono text-xs leading-relaxed border"
                      style={{
                        background: "var(--bg-subtle)",
                        borderColor: "var(--border)",
                        color: "var(--text-primary)",
                      }}
                    >
                      {active.code}
                    </pre>
                  )}
                </div>

                <div
                  className="mt-6 pt-4 border-t flex flex-wrap items-center justify-between gap-3"
                  style={{ borderColor: "var(--border)" }}
                >
                  <div className="flex items-center gap-1.5">
                    {SHOWCASE_EXAMPLES.map((ex, i) => (
                      <button
                        key={ex.id}
                        type="button"
                        onClick={() => goTo(i)}
                        aria-label={`Zu Beispiel ${i + 1}: ${ex.shortTitle}`}
                        className="h-2 rounded-full transition-all duration-300"
                        style={{
                          width: i === index ? 24 : 8,
                          background: i === index ? "var(--accent)" : "var(--border-strong)",
                        }}
                      />
                    ))}
                  </div>

                  <button
                    type="button"
                    disabled={running}
                    onClick={handleRun}
                    className="dc-primary-btn inline-flex items-center gap-2 px-5 py-2.5 rounded-full text-xs sm:text-[13px] font-medium transition-all disabled:opacity-50"
                  >
                    {running ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    ) : (
                      <ArrowUpRight className="w-4 h-4" />
                    )}
                    Im Beispiel testen
                  </button>
                </div>
              </div>
            </motion.div>
          </AnimatePresence>
        </div>
      </section>
    </MotionConfig>
  );
}

export default ExamplesShowcase;

