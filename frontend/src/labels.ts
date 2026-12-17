// Lesbare deutsche Namen für Ergebnisspalten (Tabellenkopf, Diagrammlegende).
const WORDS: Record<string, string> = {
  mean: "Durchschnitt", avg: "Durchschnitt", average: "Durchschnitt", durchschnitt: "Durchschnitt",
  median: "Median", count: "Anzahl", n: "Anzahl", anzahl: "Anzahl", std: "Standardabweichung",
  sd: "Standardabweichung", sem: "Standardfehler", var: "Varianz", min: "Minimum", max: "Maximum",
  sum: "Summe", total: "Summe", p_value: "p-Wert", pvalue: "p-Wert", f_stat: "F-Wert", r2: "R²",
  von_95: "95-%-Bereich von", bis_95: "95-%-Bereich bis", von_95_pct: "95-%-Bereich von (%)",
  bis_95_pct: "95-%-Bereich bis (%)", anteil_pct: "Anteil (%)", treffer: "Treffer",
  netto_umsatz_eur: "Netto-Umsatz (€)",
};

// Häufige Umschreibungen ohne Umlaut. Nur ganze Wortanfänge, damit „neue“ oder „Steuer“ unverändert bleiben.
const UMLAUTS: [RegExp, string][] = [
  [/\bbenoetig/gi, "benötig"], [/\bauftraege/gi, "aufträge"], [/\bumsaetze/gi, "umsätze"], [/\berloes/gi, "erlös"],
  [/\bgroess/gi, "größ"], [/\bfuer\b/gi, "für"], [/\bueber/gi, "über"], [/\bhoeh/gi, "höh"], [/\bjaehr/gi, "jähr"],
  [/\bgeschaeft/gi, "geschäft"], [/\bkaeufe/gi, "käufe"], [/\bstueck/gi, "stück"],
  [/\bverkaeufe/gi, "verkäufe"], [/\bertraeg/gi, "erträg"], [/\bwaehrung/gi, "währung"],
];

export function columnLabel(name: string): string {
  if (!name) return "";
  const key = name.toLowerCase();
  if (WORDS[key]) return WORDS[key];
  if (key.startsWith("prognose_")) return "Prognose";
  const text = name
    .replace(/_pct$/i, " (%)")
    .replace(/_eur$/i, " (€)")
    .replace(/_/g, " ")
    .replace(/\bmean\b/gi, "Durchschnitt")
    .replace(/\bcount\b/gi, "Anzahl")
    .replace(/\bstd\b/gi, "Standardabweichung")
    .trim();
  const readable = UMLAUTS.reduce((t, [re, to]) => t.replace(re, (m) => m[0] === m[0].toUpperCase() ? to[0].toUpperCase() + to.slice(1) : to), text);
  return readable.charAt(0).toUpperCase() + readable.slice(1);
}

// Kachelbeschriftung: Die Einheit steht schon am Wert, deshalb ohne „(€)“ oder „(%)“.
export function kpiLabel(name: string): string {
  return columnLabel(name).replace(/\s*\((€|%)\)$/, "");
}
