import { useEffect, useState } from "react";
import { AlertCircle, ArrowLeft, CheckCircle2, FileText, HelpCircle, ShieldAlert } from "lucide-react";
import apiClient from "../../api/client";
import { ScoreRing } from "../../components/ScoreRing";

interface RequirementItem {
  criterion?: string;
  text?: string;
  verdict?: string;
  evidence_quote?: string;
  page_number?: number;
}

interface PacketCandidate {
  id: string;
  name: string;
  fit_score: number;
  summary?: string;
  gaps?: string;
  must_haves_met?: number;
  must_haves_total?: number;
  requirements?: RequirementItem[];
  interview_questions?: string[];
  risk_flags?: string[];
  skills?: string[];
  years_exp?: number;
  education?: string;
}

interface PacketData {
  share_token: string;
  packet_json?: {
    job_id?: string;
    job_title?: string;
    candidates?: PacketCandidate[];
  };
}

interface PacketViewProps {
  token: string;
  onBackToApp?: () => void;
}

export const PacketView = ({ token, onBackToApp }: PacketViewProps) => {
  const [packet, setPacket] = useState<PacketData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    const loadPacket = async () => {
      setLoading(true);
      setError("");
      try {
        const res = await apiClient.get(`/api/packets/${token}`);
        if (!cancelled) {
          setPacket(res.data);
        }
      } catch (err: unknown) {
        if (!cancelled) {
          const message =
            (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
            "This hiring manager packet was not found or has expired.";
          setError(message);
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    loadPacket();
    return () => {
      cancelled = true;
    };
  }, [token]);

  if (loading) {
    return (
      <div className="min-h-screen bg-root text-primary flex items-center justify-center p-6">
        <div className="flex flex-col items-center gap-3">
          <div className="w-8 h-8 rounded-full border-2 border-accent border-t-transparent animate-spin" />
          <p className="text-xs font-mono text-secondary">Loading Hiring Manager Packet…</p>
        </div>
      </div>
    );
  }

  if (error || !packet?.packet_json) {
    return (
      <div className="min-h-screen bg-root text-primary flex items-center justify-center p-6">
        <div className="max-w-md w-full bg-surface border border-subtle rounded-xl p-6 text-center space-y-4">
          <AlertCircle className="w-10 h-10 text-danger mx-auto" />
          <h1 className="text-base font-bold text-primary">Packet Unavailable</h1>
          <p className="text-xs text-secondary">{error || "Invalid packet link."}</p>
          {onBackToApp && (
            <button
              type="button"
              onClick={onBackToApp}
              className="px-4 py-2 rounded-lg bg-accent hover:bg-accent-hover text-white text-xs font-semibold transition"
            >
              Go to TalentScan
            </button>
          )}
        </div>
      </div>
    );
  }

  const { job_title = "Shortlisted Candidates", candidates = [] } = packet.packet_json;

  return (
    <div className="min-h-screen bg-root text-primary">
      <header className="border-b border-subtle bg-surface/80 backdrop-blur sticky top-0 z-10">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 py-4 flex items-center justify-between gap-4">
          <div>
            <span className="text-micro font-mono uppercase tracking-wider text-accent">
              Hiring Manager Packet • Read-Only
            </span>
            <h1 className="text-lg font-bold text-primary mt-0.5">{job_title}</h1>
          </div>
          {onBackToApp && (
            <button
              type="button"
              onClick={onBackToApp}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-subtle bg-surface hover:bg-surface-hover text-xs text-secondary hover:text-primary transition"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              TalentScan
            </button>
          )}
        </div>
      </header>

      <main className="max-w-6xl mx-auto px-4 sm:px-6 py-8">
        {candidates.length === 0 ? (
          <div className="p-8 bg-surface border border-subtle rounded-xl text-center text-xs text-secondary">
            No candidates included in this packet.
          </div>
        ) : (
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
            {candidates.slice(0, 3).map((cand, idx) => (
              <article
                key={cand.id || idx}
                className="bg-surface border border-subtle rounded-xl p-5 flex flex-col gap-4 shadow-sm"
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <span className="text-micro font-mono uppercase text-tertiary">
                      Candidate #{idx + 1}
                    </span>
                    <h2 className="text-base font-bold text-primary truncate">{cand.name}</h2>
                    <p className="text-[11px] text-secondary mt-0.5">
                      {cand.years_exp ? `${cand.years_exp} yrs exp` : "Experience"}
                      {cand.education ? ` • ${cand.education}` : ""}
                    </p>
                  </div>
                  <div className="shrink-0 flex flex-col items-center">
                    <ScoreRing score={cand.fit_score || 0} size={56} strokeWidth={5} />
                  </div>
                </div>

                {cand.summary && (
                  <p className="text-xs text-secondary leading-relaxed">{cand.summary}</p>
                )}

                {cand.skills && cand.skills.length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {cand.skills.slice(0, 8).map((skill) => (
                      <span
                        key={skill}
                        className="px-2 py-0.5 rounded bg-root border border-subtle text-[10px] font-mono text-secondary"
                      >
                        {skill}
                      </span>
                    ))}
                  </div>
                )}

                {cand.requirements && cand.requirements.length > 0 && (
                  <div className="space-y-2 pt-2 border-t border-subtle">
                    <h3 className="text-[11px] font-semibold uppercase tracking-wider text-tertiary flex items-center gap-1.5">
                      <FileText className="w-3.5 h-3.5 text-accent" />
                      Evidence Citations
                    </h3>
                    <div className="space-y-2 max-h-56 overflow-y-auto pr-1">
                      {cand.requirements.slice(0, 5).map((req, rIdx) => (
                        <div
                          key={rIdx}
                          className="p-2.5 rounded-lg bg-root border border-subtle/80 space-y-1"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-[11px] font-medium text-primary truncate">
                              {req.criterion || req.text}
                            </span>
                            <span
                              className={`text-[10px] font-mono uppercase px-1.5 py-0.5 rounded shrink-0 ${
                                req.verdict === "met"
                                  ? "bg-success-tint text-success"
                                  : req.verdict === "partial"
                                  ? "bg-warning-tint text-warning"
                                  : "bg-danger-tint text-danger"
                              }`}
                            >
                              {req.verdict || "reviewed"}
                            </span>
                          </div>
                          {req.evidence_quote && (
                            <p className="text-[11px] text-secondary italic leading-snug">
                              &ldquo;{req.evidence_quote}&rdquo;
                              {req.page_number ? ` (p.${req.page_number})` : ""}
                            </p>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {cand.risk_flags && cand.risk_flags.length > 0 && (
                  <div className="space-y-1.5 pt-2 border-t border-subtle">
                    <h3 className="text-[11px] font-semibold uppercase tracking-wider text-tertiary flex items-center gap-1.5">
                      <ShieldAlert className="w-3.5 h-3.5 text-amber-400" />
                      Review Notes
                    </h3>
                    <ul className="text-[11px] text-secondary space-y-1 list-disc list-inside">
                      {cand.risk_flags.slice(0, 3).map((flag, fIdx) => (
                        <li key={fIdx}>{flag}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {cand.interview_questions && cand.interview_questions.length > 0 && (
                  <div className="space-y-1.5 pt-2 border-t border-subtle mt-auto">
                    <h3 className="text-[11px] font-semibold uppercase tracking-wider text-tertiary flex items-center gap-1.5">
                      <HelpCircle className="w-3.5 h-3.5 text-accent" />
                      Suggested Interview Questions
                    </h3>
                    <ul className="text-[11px] text-secondary space-y-1.5">
                      {cand.interview_questions.slice(0, 3).map((q, qIdx) => (
                        <li key={qIdx} className="flex items-start gap-1.5">
                          <CheckCircle2 className="w-3 h-3 text-accent shrink-0 mt-0.5" />
                          <span>{q}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </article>
            ))}
          </div>
        )}
      </main>
    </div>
  );
};
