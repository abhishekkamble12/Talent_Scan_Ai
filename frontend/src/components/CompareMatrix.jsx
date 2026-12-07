import React, { useState, useEffect, useMemo } from "react";
import axios from "axios";
import { Check, X, Minus, AlertCircle, ArrowLeft, Award, ChevronDown, ChevronUp } from "lucide-react";
import { ScoreRing } from "./ScoreRing";
import { Badge } from "./ui";
import { BACKEND_URL } from "../api/client";

const VERDICT_META = {
  met: {
    label: "Met",
    icon: Check,
    pillClass: "bg-emerald-500/12 text-emerald-400 border-emerald-500/30",
    cellAccent: "border-l-emerald-500/40",
  },
  partial: {
    label: "Partial",
    icon: Minus,
    pillClass: "bg-amber-500/12 text-amber-400 border-amber-500/30",
    cellAccent: "border-l-amber-500/40",
  },
  missing: {
    label: "Missing",
    icon: X,
    pillClass: "bg-rose-500/10 text-rose-400 border-rose-500/25",
    cellAccent: "border-l-rose-500/30",
  },
};

function cleanQuote(raw) {
  if (!raw) return "";
  const trimmed = raw.trim();
  if (!trimmed || trimmed.toLowerCase() === "no evidence recorded") return "";
  return trimmed.replace(/^["“]+|["”]+$/g, "").trim();
}

export const CompareMatrix = ({
  jobId,
  candidateIds = [],
  onBack,
  onSelectCandidate,
  blindMode = false,
}) => {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [differencesOnly, setDifferencesOnly] = useState(false);
  const [categoryFilter, setCategoryFilter] = useState("all"); // all | must_have | nice_to_have
  const [expandedCells, setExpandedCells] = useState({});

  useEffect(() => {
    if (!jobId || !candidateIds.length) {
      setLoading(false);
      return;
    }

    const fetchMatrix = async () => {
      setLoading(true);
      setError("");
      try {
        const res = await axios.post(`${BACKEND_URL}/api/jobs/${jobId}/compare`, {
          candidate_ids: candidateIds,
        });
        setData(res.data);
      } catch (err) {
        setError(err.response?.data?.error || "Failed to load comparison matrix.");
      } finally {
        setLoading(false);
      }
    };

    fetchMatrix();
  }, [jobId, candidateIds]);

  const candidates = data?.candidates || [];
  const matrix = data?.matrix || [];

  // Compute per-candidate verdict totals & top score
  const candidateStats = useMemo(() => {
    const stats = {};
    let maxScore = -1;
    candidates.forEach((c) => {
      if ((c.fit_score || 0) > maxScore) maxScore = c.fit_score || 0;
      stats[c.id] = { met: 0, partial: 0, missing: 0 };
    });

    matrix.forEach((row) => {
      candidates.forEach((c) => {
        const v = row.candidates[c.id]?.verdict || "missing";
        if (stats[c.id][v] !== undefined) stats[c.id][v] += 1;
      });
    });

    return { stats, maxScore };
  }, [candidates, matrix]);

  const filteredRows = useMemo(() => {
    return matrix.filter((row) => {
      if (categoryFilter !== "all" && row.category !== categoryFilter) {
        return false;
      }
      if (differencesOnly) {
        const verdicts = candidates.map((c) => row.candidates[c.id]?.verdict || "missing");
        return new Set(verdicts).size > 1;
      }
      return true;
    });
  }, [matrix, candidates, differencesOnly, categoryFilter]);

  if (loading) {
    return (
      <div className="p-12 text-center space-y-3">
        <div className="w-8 h-8 border-2 border-accent border-t-transparent rounded-full animate-spin mx-auto" />
        <p className="text-xs text-secondary">Generating side-by-side evidence comparison matrix…</p>
      </div>
    );
  }

  if (error || !data || candidates.length === 0) {
    return (
      <div className="p-8 text-center space-y-3 bg-surface border border-subtle rounded-lg">
        <AlertCircle className="w-8 h-8 text-rose-400 mx-auto" />
        <h3 className="text-sm font-semibold text-primary">Comparison Unavailable</h3>
        <p className="text-xs text-secondary max-w-sm mx-auto">
          {error || "Select at least 2 candidates from the Candidates tab to compare their evidence matrix."}
        </p>
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-accent text-root font-semibold text-xs"
        >
          <ArrowLeft className="w-3.5 h-3.5" />
          <span>Return to Candidates</span>
        </button>
      </div>
    );
  }

  const toggleExpand = (key) => {
    setExpandedCells((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  // CSS variables for responsive stacked card labels
  const tableLabelVars = {};
  candidates.forEach((cand, idx) => {
    const displayName = blindMode ? `Candidate #${idx + 1}` : cand.name;
    tableLabelVars[`--label-${idx + 2}`] = `"${displayName.replace(/"/g, '\\"')}"`;
  });

  return (
    <div className="space-y-4">
      {/* Header Controls */}
      <div className="p-4 rounded-lg bg-surface border border-subtle flex flex-col lg:flex-row items-start lg:items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={onBack}
            className="p-1.5 rounded-md bg-elevated hover:bg-overlay border border-subtle text-secondary hover:text-primary transition"
            title="Back to Table"
            aria-label="Back to Candidates Table"
          >
            <ArrowLeft className="w-4 h-4" />
          </button>
          <div>
            <h3 id="compare-matrix-title" className="text-sm font-semibold text-primary">
              Candidate Comparison Matrix ({candidates.length} profiles)
            </h3>
            <p className="text-xs text-secondary mt-0.5">
              Side-by-side auditable evidence against {matrix.length} job requirements.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          {/* Category Filter Pills */}
          <div className="inline-flex items-center rounded-md bg-root p-0.5 border border-subtle text-[11px]">
            {[
              { id: "all", label: "All" },
              { id: "must_have", label: "Must-Have" },
              { id: "nice_to_have", label: "Nice-to-Have" },
            ].map((tab) => (
              <button
                key={tab.id}
                type="button"
                onClick={() => setCategoryFilter(tab.id)}
                className={`px-2.5 py-1 rounded font-medium transition ${
                  categoryFilter === tab.id
                    ? "bg-elevated text-primary shadow-sm"
                    : "text-tertiary hover:text-secondary"
                }`}
              >
                {tab.label}
              </button>
            ))}
          </div>

          {/* Differences Only */}
          <label className="inline-flex items-center gap-2 cursor-pointer text-xs text-secondary select-none px-2.5 py-1 rounded-md border border-subtle bg-root/50 hover:border-muted transition">
            <input
              type="checkbox"
              checked={differencesOnly}
              onChange={(e) => setDifferencesOnly(e.target.checked)}
              className="rounded border-subtle bg-root text-accent focus:ring-accent"
            />
            <span className={differencesOnly ? "text-primary font-medium" : ""}>Differences only</span>
          </label>
        </div>
      </div>

      {/* Matrix Table */}
      <div
        tabIndex={0}
        role="region"
        aria-labelledby="compare-matrix-title"
        className="compare-table-wrapper rounded-lg border border-subtle bg-surface focus-ring"
      >
        <table
          className="compare-table w-full text-left text-xs text-secondary"
          style={tableLabelVars}
        >
          <thead>
            <tr className="bg-elevated">
              <th
                scope="col"
                className="p-4 min-w-[240px] max-w-[300px] text-primary font-semibold font-mono text-micro uppercase tracking-wider border-b border-subtle bg-elevated"
              >
                Requirement ({filteredRows.length})
              </th>
              {candidates.map((cand, idx) => {
                const displayName = blindMode ? `Candidate #${idx + 1}` : cand.name;
                const isTop = cand.fit_score === candidateStats.maxScore && candidateStats.maxScore > 0;
                const s = candidateStats.stats[cand.id] || { met: 0, partial: 0, missing: 0 };

                return (
                  <th
                    key={cand.id}
                    scope="col"
                    onClick={() => onSelectCandidate?.(cand.id)}
                    className={`p-3.5 min-w-[200px] text-center border-l border-b border-subtle cursor-pointer hover:bg-overlay/50 transition group bg-elevated ${
                      isTop ? "border-t-2 border-t-accent" : ""
                    }`}
                  >
                    <div className="flex flex-col items-center gap-1.5">
                      <div className="flex items-center gap-1.5">
                        <ScoreRing score={cand.fit_score} size="sm" />
                        {isTop && (
                          <span className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-accent/15 text-accent border border-accent/30 text-[10px] font-semibold">
                            <Award className="w-2.5 h-2.5" />
                            Top
                          </span>
                        )}
                      </div>
                      <span className="font-semibold text-primary truncate max-w-[175px] group-hover:text-accent transition-colors">
                        {displayName}
                      </span>
                      <div className="flex items-center gap-1.5">
                        <Badge variant="neutral" className="text-[10px]">
                          {(cand.status || "new").toUpperCase()}
                        </Badge>
                      </div>
                      {/* Compact Verdict Summary */}
                      <div className="flex items-center gap-2 text-[10px] font-mono tabular-nums pt-0.5">
                        <span className="text-emerald-400" title="Met">
                          {s.met}✓
                        </span>
                        <span className="text-amber-400" title="Partial">
                          {s.partial}◐
                        </span>
                        <span className="text-rose-400" title="Missing">
                          {s.missing}✗
                        </span>
                      </div>
                    </div>
                  </th>
                );
              })}
            </tr>
          </thead>

          <tbody>
            {filteredRows.length === 0 ? (
              <tr>
                <td colSpan={candidates.length + 1} className="p-8 text-center text-xs text-tertiary">
                  No requirements match the current filter.
                </td>
              </tr>
            ) : (
              filteredRows.map((row) => (
                <tr key={row.requirement_id} className="hover:bg-elevated/35 transition-colors">
                  {/* Sticky Requirement Row Header */}
                  <th scope="row" className="p-4 align-top font-normal border-b border-subtle text-left min-w-[240px] max-w-[300px]">
                    <div className="space-y-1.5">
                      <span className="font-medium text-primary block leading-snug">
                        {row.requirement_text}
                      </span>
                      <span
                        className={`inline-block text-[10px] font-mono uppercase tracking-wider px-1.5 py-0.5 rounded border ${
                          row.category === "must_have"
                            ? "text-accent bg-accent/10 border-accent/25"
                            : "text-tertiary bg-elevated border-subtle"
                        }`}
                      >
                        {row.category === "must_have" ? "Must-Have" : "Nice-to-Have"}
                      </span>
                    </div>
                  </th>

                  {/* Candidate Evidence Cells */}
                  {candidates.map((cand) => {
                    const score = row.candidates[cand.id] || { verdict: "missing", evidence_quote: "", unscored: true };
                    const meta = VERDICT_META[score.verdict] || VERDICT_META.missing;
                    const StatusIcon = meta.icon;
                    const quote = cleanQuote(score.evidence_quote);
                    const cellKey = `${row.requirement_id}-${cand.id}`;
                    const isExpanded = !!expandedCells[cellKey];
                    const isLongQuote = quote.length > 115;

                    return (
                      <td
                        key={cand.id}
                        className="p-3.5 border-l border-b border-subtle align-top"
                      >
                        <div className="flex flex-col items-start gap-2">
                          {/* Status Pill */}
                          <div className="flex items-center justify-between w-full gap-2">
                            <span
                              className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full border text-[11px] font-medium ${meta.pillClass}`}
                            >
                              <StatusIcon className="w-3 h-3" />
                              <span>{meta.label}</span>
                            </span>
                            {quote && score.page_number && (
                              <span className="text-[10px] font-mono text-tertiary tabular-nums">
                                p.{score.page_number}
                              </span>
                            )}
                          </div>

                          {/* Evidence Quote or Quiet Missing State */}
                          {quote ? (
                            <div
                              className={`w-full text-micro text-secondary text-left bg-root/50 px-2.5 py-2 rounded border-l-2 border border-subtle/50 ${meta.cellAccent}`}
                            >
                              <p className={`leading-relaxed ${!isExpanded && isLongQuote ? "line-clamp-3" : ""}`}>
                                &ldquo;{quote}&rdquo;
                              </p>
                              {isLongQuote && (
                                <button
                                  type="button"
                                  onClick={() => toggleExpand(cellKey)}
                                  className="mt-1 inline-flex items-center gap-0.5 text-[10px] font-medium text-accent hover:underline"
                                >
                                  {isExpanded ? (
                                    <>
                                      <span>Show less</span>
                                      <ChevronUp className="w-3 h-3" />
                                    </>
                                  ) : (
                                    <>
                                      <span>Show more</span>
                                      <ChevronDown className="w-3 h-3" />
                                    </>
                                  )}
                                </button>
                              )}
                            </div>
                          ) : (
                            <span className="text-[11px] text-tertiary/80 italic">
                              {score.unscored ? "— Not evaluated yet" : "— Not found in resume"}
                            </span>
                          )}
                        </div>
                      </td>
                    );
                  })}
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};

export default CompareMatrix;
