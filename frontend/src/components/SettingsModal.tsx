import { useEffect, useState } from "react";
import { Check, Cpu, Globe, KeyRound, Loader2, Server, X } from "lucide-react";
import { api } from "../api/client";
import type { LlmProvider, LlmSettings } from "../types";

interface Props {
  onClose: () => void;
  onSaved: (settings: LlmSettings) => void;
}

export function SettingsModal({ onClose, onSaved }: Props) {
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [provider, setProvider] = useState<LlmProvider>("gemini");
  const [fastModel, setFastModel] = useState("");
  const [deepModel, setDeepModel] = useState("");
  const [fallbackModel, setFallbackModel] = useState("");
  const [geminiKey, setGeminiKey] = useState("");
  const [openaiKey, setOpenaiKey] = useState("");
  const [ollamaUrl, setOllamaUrl] = useState("http://127.0.0.1:11434/v1");
  const [openaiUrl, setOpenaiUrl] = useState("https://api.openai.com/v1");
  const [current, setCurrent] = useState<LlmSettings | null>(null);

  useEffect(() => {
    api
      .getSettings()
      .then((s) => {
        setCurrent(s);
        setProvider(s.provider);
        setFastModel(s.fast_model);
        setDeepModel(s.deep_model);
        setFallbackModel(s.fallback_model ?? "");
        setOllamaUrl(s.ollama_base_url);
        setOpenaiUrl(s.openai_base_url);
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : "Einstellungen konnten nicht geladen werden."))
      .finally(() => setLoading(false));
  }, []);

  const switchProvider = (next: LlmProvider) => {
    setProvider(next);
    if (next === "gemini") {
      setFastModel("gemini-3.8-flash");
      setDeepModel("gemini-4-hydrogen");
      setFallbackModel("gemini-3.1-flash-lite");
    } else if (next === "ollama") {
      setFastModel("qwen2.5:14b");
      setDeepModel("qwen2.5:14b");
      setFallbackModel("");
    } else {
      setFastModel("gpt-4.1-mini");
      setDeepModel("gpt-4.1");
      setFallbackModel("");
    }
  };

  const handleSave = async () => {
    setSaving(true);
    setError(null);
    try {
      const payload: Parameters<typeof api.updateSettings>[0] = {
        provider,
        fast_model: fastModel,
        deep_model: deepModel,
        fallback_model: fallbackModel,
        ollama_base_url: ollamaUrl,
        openai_base_url: openaiUrl,
      };
      if (geminiKey.trim()) payload.gemini_api_key = geminiKey.trim();
      if (openaiKey.trim()) payload.openai_api_key = openaiKey.trim();

      const updated = await api.updateSettings(payload);
      setCurrent(updated);
      setGeminiKey("");
      setOpenaiKey("");
      setSaved(true);
      onSaved(updated);
      setTimeout(() => {
        setSaved(false);
        onClose();
      }, 700);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Speichern fehlgeschlagen.");
    } finally {
      setSaving(false);
    }
  };

  const providers: { id: LlmProvider; label: string; desc: string; Icon: typeof Cpu }[] = [
    { id: "gemini", label: "Google Gemini", desc: "Interactions API · 1M Kontext", Icon: Cpu },
    { id: "ollama", label: "Ollama (Lokal)", desc: "100 % offline & privat", Icon: Server },
    { id: "openai_compatible", label: "OpenAI / Router", desc: "OpenAI, OpenRouter, LM Studio", Icon: Globe },
  ];

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/50 anim-fade-in"
      onClick={onClose}
    >
      <div
        className="w-full max-w-lg max-h-[92dvh] rounded-2xl border overflow-y-auto"
        style={{
          background: "var(--surface)",
          borderColor: "var(--border-strong)",
          boxShadow: "var(--shadow-lg)",
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div
          className="px-5 py-3.5 border-b flex items-center justify-between"
          style={{ borderColor: "var(--border)", background: "var(--bg-subtle)" }}
        >
          <div className="flex items-center gap-2">
            <KeyRound className="w-4 h-4" style={{ color: "var(--accent)" }} />
            <h2 className="text-sm font-semibold" style={{ color: "var(--text-primary)" }}>
              KI verbinden
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Einstellungen schließen"
            className="p-1 rounded-lg hover:bg-[var(--bg-hover)]"
            style={{ color: "var(--text-secondary)" }}
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {loading ? (
          <div className="py-12 flex justify-center">
            <Loader2 className="w-5 h-5 animate-spin" style={{ color: "var(--accent)" }} />
          </div>
        ) : (
          <div className="p-5 space-y-4">
            <p className="text-sm text-[var(--text-secondary)]">
              Bei einer KI-Frage erhält der ausgewählte Dienst deine Frage, den jüngsten Verlauf,
              Tabellennamen, Spalten, Beispielwerte und Abfrageergebnisse. Die Datenübersicht und
              „Werte vergleichen“ funktionieren ohne KI.
            </p>
            <div className="grid grid-cols-3 gap-2">
              {providers.map(({ id, label, desc, Icon }) => {
                const active = provider === id;
                return (
                  <button
                    key={id}
                    type="button"
                    onClick={() => switchProvider(id)}
                    className="p-2 sm:p-3 break-words rounded-xl border text-left transition-all"
                    style={{
                      background: active ? "var(--accent-dim)" : "var(--bg-subtle)",
                      borderColor: active ? "var(--accent)" : "var(--border)",
                    }}
                  >
                    <Icon className="w-4 h-4 mb-1.5" style={{ color: active ? "var(--accent)" : "var(--text-secondary)" }} />
                    <p className="text-xs font-semibold" style={{ color: "var(--text-primary)" }}>
                      {label}
                    </p>
                    <p className="text-[10.5px] mt-0.5 leading-snug" style={{ color: "var(--text-tertiary)" }}>
                      {desc}
                    </p>
                  </button>
                );
              })}
            </div>

            {/* Provider-spezifische Felder */}
            {provider === "gemini" && (
              <div>
                <label className="block text-xs font-medium mb-1" style={{ color: "var(--text-secondary)" }}>
                  Gemini API Key{" "}
                  {current?.gemini_api_key_set && (
                    <span className="font-mono text-[11px]" style={{ color: "var(--green)" }}>
                      (gespeichert: {current.gemini_api_key_masked})
                    </span>
                  )}
                </label>
                <input
                  type="password"
                  value={geminiKey}
                  onChange={(e) => setGeminiKey(e.target.value)}
                  placeholder={current?.gemini_api_key_set ? "Leer lassen um bestehenden Key zu behalten" : "AIza..."}
                  className="w-full px-3 py-2 rounded-xl border font-mono text-xs outline-none"
                  style={{ background: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-primary)" }}
                />
              </div>
            )}

            {provider === "ollama" && (
              <div>
                <label className="block text-xs font-medium mb-1" style={{ color: "var(--text-secondary)" }}>
                  Ollama OpenAI-kompatible Base-URL
                </label>
                <input
                  type="url"
                  value={ollamaUrl}
                  onChange={(e) => setOllamaUrl(e.target.value)}
                  placeholder="http://127.0.0.1:11434/v1"
                  className="w-full px-3 py-2 rounded-xl border font-mono text-xs outline-none"
                  style={{ background: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-primary)" }}
                />
                <p className="text-[11px] mt-1" style={{ color: "var(--text-tertiary)" }}>
                  Läuft komplett lokal ohne Cloud-Übertragung. Empfohlen: Tool-fähige Modelle wie <code>qwen2.5:14b</code> oder <code>gemma4</code>.
                </p>
              </div>
            )}

            {provider === "openai_compatible" && (
              <div className="space-y-3">
                <div>
                  <label className="block text-xs font-medium mb-1" style={{ color: "var(--text-secondary)" }}>
                    Base-URL (OpenAI / OpenRouter / LM Studio)
                  </label>
                  <input
                    type="url"
                    value={openaiUrl}
                    onChange={(e) => setOpenaiUrl(e.target.value)}
                    placeholder="https://api.openai.com/v1"
                    className="w-full px-3 py-2 rounded-xl border font-mono text-xs outline-none"
                    style={{ background: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-primary)" }}
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium mb-1" style={{ color: "var(--text-secondary)" }}>
                    API Key{" "}
                    {current?.openai_api_key_set && (
                      <span className="font-mono text-[11px]" style={{ color: "var(--green)" }}>
                        (gespeichert: {current.openai_api_key_masked})
                      </span>
                    )}
                  </label>
                  <input
                    type="password"
                    value={openaiKey}
                    onChange={(e) => setOpenaiKey(e.target.value)}
                    placeholder={current?.openai_api_key_set ? "Leer lassen um bestehenden Key zu behalten" : "sk-..."}
                    className="w-full px-3 py-2 rounded-xl border font-mono text-xs outline-none"
                    style={{ background: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-primary)" }}
                  />
                </div>
              </div>
            )}

            {/* Modelle */}
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-medium mb-1" style={{ color: "var(--text-secondary)" }}>
                  Schnell-Modell
                </label>
                <input
                  type="text"
                  value={fastModel}
                  onChange={(e) => setFastModel(e.target.value)}
                  className="w-full px-3 py-2 rounded-xl border font-mono text-xs outline-none"
                  style={{ background: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-primary)" }}
                />
              </div>
              <div>
                <label className="block text-xs font-medium mb-1" style={{ color: "var(--text-secondary)" }}>
                  Tief-Modell
                </label>
                <input
                  type="text"
                  value={deepModel}
                  onChange={(e) => setDeepModel(e.target.value)}
                  className="w-full px-3 py-2 rounded-xl border font-mono text-xs outline-none"
                  style={{ background: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-primary)" }}
                />
              </div>
            </div>

            <div>
              <label className="block text-xs font-medium mb-1" style={{ color: "var(--text-secondary)" }}>
                Ersatzmodell (optional)
              </label>
              <input
                type="text"
                value={fallbackModel}
                onChange={(e) => setFallbackModel(e.target.value)}
                placeholder={provider === "openai_compatible" ? "z. B. deepseek/deepseek-v4.1-flash-1214" : ""}
                className="w-full px-3 py-2 rounded-xl border font-mono text-xs outline-none"
                style={{ background: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-primary)" }}
              />
              <p className="mt-1 text-xs leading-relaxed text-[var(--text-secondary)]">
                Ist das gewählte Modell überlastet oder am Limit, antwortet dieses Modell. Die Antwort nennt den Grund.
                {provider === "openai_compatible" && " Für OpenRouter lautet die Adresse https://openrouter.ai/api/v1."}
              </p>
            </div>
            {error && (
              <p className="px-3 py-2 rounded-lg text-xs" style={{ background: "var(--red-bg)", color: "var(--red)" }}>
                {error}
              </p>
            )}

            <div className="flex items-center justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={onClose}
                className="px-3.5 py-2 rounded-xl border text-xs font-medium"
                style={{ borderColor: "var(--border)", color: "var(--text-secondary)" }}
              >
                Abbrechen
              </button>
              <button
                type="button"
                disabled={saving}
                onClick={handleSave}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl text-xs font-semibold disabled:opacity-50"
                style={{
                  background: saved ? "var(--green)" : "var(--text-primary)",
                  color: "var(--bg)",
                }}
              >
                {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : saved ? <Check className="w-3.5 h-3.5" /> : null}
                {saved ? "Gespeichert" : "Einstellungen speichern"}
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
