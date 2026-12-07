import React, { useState, useEffect } from "react";
import {
  ArrowLeft,
  Award,
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  MessageSquareText,
  AlertCircle,
} from "lucide-react";
import apiClient from "../../api/client";

interface ScorecardDimensions {
  problem_solving?: number;
  code_quality?: number;
  edge_case_handling?: number;
  communication?: number;
  overall?: number;
  weak_topics?: string[];
  summary?: string;
}

interface TranscriptEntry {
  id?: string;
  speaker: string;
  text: string;
  timestamp?: string;
}

interface ScorecardProps {
  sessionId: string;
  onBackToApp: () => void;
}

const DIMENSION_LABELS: Array<{ key: keyof ScorecardDimensions; label: string }> = [
  { key: "problem_solving", label: "Problem Solving" },
  { key: "code_quality", label: "Code Quality" },
  { key: "edge_case_handling", label: "Edge Case Handling" },
  { key: "communication", label: "Communication" },
  { key: "overall", label: "Overall Score" },
];

export const Scorecard: React.FC<ScorecardProps> = ({ sessionId, onBackToApp }) => {
  const [scorecard, setScorecard] = useState<ScorecardDimensions | null>(null);
  const [transcript, setTranscript] = useState<TranscriptEntry[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [transcriptOpen, setTranscriptOpen] = useState<boolean>(false);

  useEffect(() => {
    let cancelled = false;
    async function loadScorecard() {
      setLoading(true);
      setError(null);
      try {
        const res = await apiClient.get(`/api/interviews/${sessionId}`);
        if (cancelled) return;
        const data = res.data || {};
        const parsed =
          typeof data.final_scorecard_json === "string"
            ? JSON.parse(data.final_scorecard_json)
            : data.final_scorecard_json || {};
        setScorecard(parsed);
        if (Array.isArray(data.transcript)) {
          setTranscript(data.transcript);
        }
      } catch (err: any) {
        if (!cancelled) {
          setError(err?.response?.data?.detail || err?.message || "Failed to load scorecard.");
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    loadScorecard();
    return () => {
      cancelled = true;
    };
  }, [sessionId]);

  const formatScore = (val?: number) => {
    if (typeof val !== "number") return "—";
    return val <= 10 ? `${val.toFixed(1)} / 10` : `${Math.round(val)}%`;
  };

  const scorePercent = (val?: number) => {
    if (typeof val !== "number") return 0;
    return val <= 10 ? Math.min(100, Math.max(0, val * 10)) : Math.min(100, Math.max(0, val));
  };

  return (
    <div className="min-h-screen bg-root text-primary py-8 px-4 sm:px-6 lg:px-8">
      <div className="max-w-4xl mx-auto space-y-6">
        <div className="flex items-center justify-between">
          <button
            type="button"
            onClick={onBackToApp}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-subtle bg-surface hover:border-accent/60 text-xs font-medium text-secondary hover:text-primary transition"
          >
            <ArrowLeft className="w-3.5 h-3.5" />
            <span>Back to Workspace</span>
          </button>
          <span className="text-xs font-mono text-tertiary">
            Session {sessionId.slice(0, 8)}
          </span>
        </div>

        <div className="p-6 rounded-xl bg-surface border border-subtle space-y-2">
          <div className="flex items-center gap-2.5">
            <Award className="w-5 h-5 text-accent" />
            <h1 className="text-xl font-bold tracking-tight">Interview Scorecard</h1>
          </div>
          <p className="text-xs text-secondary">
            Automated multi-dimension evaluation of your technical interview performance.
          </p>
        </div>

        {loading ? (
          <div className="p-8 rounded-xl bg-surface border border-subtle flex items-center justify-center gap-2 text-xs text-secondary font-mono">
            <div className="w-4 h-4 rounded-full border-2 border-accent border-t-transparent animate-spin" />
            <span>Loading scorecard…</span>
          </div>
        ) : error ? (
          <div className="p-4 rounded-xl border border-rose-500/30 bg-rose-500/10 text-rose-300 text-xs flex items-center gap-2">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
        ) : (
          <>
            {/* 5-Dimension Scores */}
            <div className="p-6 rounded-xl bg-surface border border-subtle space-y-4">
              <h2 className="text-sm font-semibold text-primary">Dimension Breakdown</h2>
              <div className="space-y-3">
                {DIMENSION_LABELS.map(({ key, label }) => {
                  const raw = scorecard?.[key] as number | undefined;
                  const pct = scorePercent(raw);
                  return (
                    <div key={key} className="space-y-1.5">
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-medium text-secondary">{label}</span>
                        <span className="font-mono font-semibold text-primary">
                          {formatScore(raw)}
                        </span>
                      </div>
                      <div className="h-2 rounded-full bg-root border border-subtle overflow-hidden">
                        <div
                          className="h-full bg-accent transition-all duration-500"
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                    </div>
                  );
                })}
              </div>

              {scorecard?.summary && (
                <p className="pt-3 border-t border-subtle text-xs text-secondary leading-relaxed">
                  {scorecard.summary}
                </p>
              )}
            </div>

            {/* Weak Topics Card */}
            <div className="p-6 rounded-xl bg-surface border border-subtle space-y-3">
              <div className="flex items-center gap-2">
                <AlertTriangle className="w-4 h-4 text-amber-400" />
                <h2 className="text-sm font-semibold text-primary">Weak Topics &amp; Focus Areas</h2>
              </div>
              {scorecard?.weak_topics && scorecard.weak_topics.length > 0 ? (
                <div className="flex flex-wrap gap-2">
                  {scorecard.weak_topics.map((topic, idx) => (
                    <span
                      key={idx}
                      className="px-2.5 py-1 rounded-full bg-amber-500/10 border border-amber-500/30 text-amber-300 text-xs font-medium"
                    >
                      {topic}
                    </span>
                  ))}
                </div>
              ) : (
                <p className="text-xs text-tertiary">
                  No specific weak topics flagged in this session.
                </p>
              )}
            </div>

            {/* Full Transcript Accordion */}
            <div className="rounded-xl bg-surface border border-subtle overflow-hidden">
              <button
                type="button"
                onClick={() => setTranscriptOpen((o) => !o)}
                className="w-full px-6 py-4 flex items-center justify-between text-left hover:bg-root/40 transition"
              >
                <div className="flex items-center gap-2">
                  <MessageSquareText className="w-4 h-4 text-accent" />
                  <span className="text-sm font-semibold text-primary">
                    Full Transcript ({transcript.length} messages)
                  </span>
                </div>
                {transcriptOpen ? (
                  <ChevronUp className="w-4 h-4 text-secondary" />
                ) : (
                  <ChevronDown className="w-4 h-4 text-secondary" />
                )}
              </button>

              {transcriptOpen && (
                <div className="px-6 pb-5 pt-2 border-t border-subtle space-y-2.5 max-h-96 overflow-y-auto">
                  {transcript.length === 0 ? (
                    <p className="text-xs text-tertiary">No transcript recorded.</p>
                  ) : (
                    transcript.map((entry, idx) => (
                      <div
                        key={entry.id || idx}
                        className="p-3 rounded-lg bg-root border border-subtle text-xs space-y-1"
                      >
                        <div className="flex items-center justify-between text-[11px] text-tertiary">
                          <span className="font-semibold capitalize text-secondary">
                            {entry.speaker}
                          </span>
                          {entry.timestamp && (
                            <span className="font-mono">{entry.timestamp}</span>
                          )}
                        </div>
                        <p className="text-secondary leading-relaxed">{entry.text}</p>
                      </div>
                    ))
                  )}
                </div>
              )}
            </div>
          </>
        )}
      </div>
    </div>
  );
};

export default Scorecard;
