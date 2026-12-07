import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  Bell,
  Briefcase,
  Building2,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  Globe,
  MapPin,
  RefreshCw,
  Search,
  Sparkles,
} from "lucide-react";
import apiClient from "../../api/client";

interface CriterionItem {
  text?: string;
  category?: string;
}

interface JobFeedItem {
  id: string;
  source?: string;
  external_id?: string;
  title: string;
  company: string;
  location?: string;
  is_remote?: boolean;
  apply_url?: string;
  jd_text?: string;
  criteria_json?: CriterionItem[];
  criteria?: CriterionItem[];
  posted_at?: string;
  ingested_at?: string;
  match_score?: number;
}

interface JobAlert {
  id: string;
  resume_id: string;
  keywords?: string[];
  locations?: string[];
  min_score_threshold?: number;
  is_active?: boolean;
}

interface JobMatch {
  job_feed_id: string;
  fit_score: number;
  summary?: string;
}

interface LiveJobFeedProps {
  initialResumeId?: string;
  onBackToHome?: () => void;
}

const PAGE_SIZE = 12;

function isSafeHttpUrl(url?: string): boolean {
  if (!url) return false;
  return /^https?:\/\//i.test(url.trim());
}

export const LiveJobFeed = ({ initialResumeId = "", onBackToHome }: LiveJobFeedProps) => {
  const [keywords, setKeywords] = useState("");
  const [location, setLocation] = useState("");
  const [remoteOnly, setRemoteOnly] = useState(false);
  const [appliedFilters, setAppliedFilters] = useState({
    keywords: "",
    location: "",
    is_remote: false,
  });

  const [jobs, setJobs] = useState<JobFeedItem[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const [resumeId, setResumeId] = useState(initialResumeId);
  const [alerts, setAlerts] = useState<JobAlert[]>([]);
  const [matchesByJobId, setMatchesByJobId] = useState<Record<string, JobMatch>>({});
  const [alertLoading, setAlertLoading] = useState(false);
  const [alertSuccess, setAlertSuccess] = useState("");
  const [alertError, setAlertError] = useState("");

  const fetchFeedJobs = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const params: Record<string, string | number | boolean> = {
        limit: PAGE_SIZE,
        offset,
      };
      if (appliedFilters.keywords.trim()) {
        params.keywords = appliedFilters.keywords.trim();
      }
      if (appliedFilters.location.trim()) {
        params.location = appliedFilters.location.trim();
      }
      if (appliedFilters.is_remote) {
        params.is_remote = true;
      }

      const res = await apiClient.get("/api/feed/jobs", { params });
      const data = res.data || {};
      setJobs(Array.isArray(data.items) ? data.items : []);
      setTotal(typeof data.total === "number" ? data.total : 0);
    } catch (err: unknown) {
      const msg =
        (err as { response?: { data?: { detail?: string; error?: string } } })?.response?.data?.detail ||
        (err as { response?: { data?: { detail?: string; error?: string } } })?.response?.data?.error ||
        "Failed to load live job feed.";
      setError(msg);
      setJobs([]);
    } finally {
      setLoading(false);
    }
  }, [offset, appliedFilters]);

  const fetchAlertsAndMatches = useCallback(async () => {
    try {
      const res = await apiClient.get("/api/feed/alerts");
      const fetchedAlerts: JobAlert[] = Array.isArray(res.data?.alerts) ? res.data.alerts : [];
      setAlerts(fetchedAlerts);

      if (!resumeId && fetchedAlerts.length > 0 && fetchedAlerts[0].resume_id) {
        setResumeId(fetchedAlerts[0].resume_id);
      }

      const matchMap: Record<string, JobMatch> = {};
      await Promise.all(
        fetchedAlerts.slice(0, 3).map(async (alert) => {
          try {
            const matchRes = await apiClient.get(`/api/feed/matches/${alert.id}`);
            const matchList: JobMatch[] = Array.isArray(matchRes.data?.matches)
              ? matchRes.data.matches
              : [];
            for (const m of matchList) {
              if (
                m.job_feed_id &&
                (!matchMap[m.job_feed_id] || m.fit_score > matchMap[m.job_feed_id].fit_score)
              ) {
                matchMap[m.job_feed_id] = m;
              }
            }
          } catch {
            // Ignore per-alert match fetch errors
          }
        })
      );
      setMatchesByJobId(matchMap);
    } catch {
      // Unauthenticated or alerts unavailable; keep feed browsing functional
    }
  }, [resumeId]);

  useEffect(() => {
    fetchFeedJobs();
  }, [fetchFeedJobs]);

  useEffect(() => {
    fetchAlertsAndMatches();
  }, [fetchAlertsAndMatches]);

  const handleApplyFilters = (e: React.FormEvent) => {
    e.preventDefault();
    setOffset(0);
    setAppliedFilters({
      keywords,
      location,
      is_remote: remoteOnly,
    });
  };

  const handleClearFilters = () => {
    setKeywords("");
    setLocation("");
    setRemoteOnly(false);
    setOffset(0);
    setAppliedFilters({ keywords: "", location: "", is_remote: false });
  };

  const handleSetAlert = async () => {
    setAlertError("");
    setAlertSuccess("");
    const trimmedResumeId = resumeId.trim();
    if (!trimmedResumeId) {
      setAlertError("Enter your Resume ID to save a job alert.");
      return;
    }

    const kwList = keywords
      .split(",")
      .map((k) => k.trim())
      .filter(Boolean);
    const locList = location
      .split(",")
      .map((l) => l.trim())
      .filter(Boolean);

    setAlertLoading(true);
    try {
      await apiClient.post("/api/feed/alerts", {
        resume_id: trimmedResumeId,
        keywords: kwList,
        locations: locList,
        min_score_threshold: 68,
        is_active: true,
      });
      setAlertSuccess("Job alert saved. You'll see match scores here as new roles are scored.");
      await fetchAlertsAndMatches();
    } catch (err: unknown) {
      const status = (err as { response?: { status?: number } })?.response?.status;
      if (status === 401) {
        setAlertError("Please sign in to save personalized job alerts.");
      } else {
        const msg =
          (err as { response?: { data?: { detail?: string; error?: string } } })?.response?.data?.detail ||
          "Failed to save job alert.";
        setAlertError(msg);
      }
    } finally {
      setAlertLoading(false);
    }
  };

  const pageStart = total === 0 ? 0 : offset + 1;
  const pageEnd = Math.min(offset + jobs.length, total);
  const hasPrev = offset > 0;
  const hasNext = offset + PAGE_SIZE < total;

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <span className="text-micro font-mono uppercase tracking-wider text-accent">
              Live Job Feed
            </span>
            {alerts.length > 0 && (
              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-sm bg-accent-tint border border-accent-border text-accent text-micro font-medium">
                <Bell className="w-3 h-3" />
                {alerts.length} Active Alert{alerts.length > 1 ? "s" : ""}
              </span>
            )}
          </div>
          <h1 className="text-xl font-bold text-primary tracking-tight mt-0.5">
            AI-Matched Live Roles
          </h1>
          <p className="text-xs text-secondary mt-0.5">
            Browse newly ingested roles, filter by skills or location, and configure automated resume match alerts.
          </p>
        </div>

        <div className="flex items-center gap-2">
          {onBackToHome && (
            <button
              type="button"
              onClick={onBackToHome}
              className="px-3 py-1.5 rounded-md border border-subtle bg-surface hover:bg-elevated text-xs text-secondary hover:text-primary transition focus-ring"
            >
              Back
            </button>
          )}
          <button
            type="button"
            onClick={fetchFeedJobs}
            disabled={loading}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-subtle bg-surface hover:bg-elevated text-xs font-medium text-primary transition focus-ring disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {/* Search & Alert Configuration Bar */}
      <div className="bg-surface border border-subtle rounded-lg p-4 space-y-4">
        <form onSubmit={handleApplyFilters} className="grid grid-cols-1 md:grid-cols-12 gap-3 items-end">
          <div className="md:col-span-4 space-y-1">
            <label htmlFor="feed-keywords" className="block text-[11px] font-mono uppercase tracking-wider text-tertiary">
              Keywords
            </label>
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-tertiary absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                id="feed-keywords"
                type="text"
                value={keywords}
                onChange={(e) => setKeywords(e.target.value)}
                placeholder="e.g. Python, React, Backend"
                className="w-full pl-8 pr-3 py-2 rounded-md bg-root border border-subtle text-xs text-primary placeholder:text-tertiary focus:outline-none focus:border-accent"
              />
            </div>
          </div>

          <div className="md:col-span-3 space-y-1">
            <label htmlFor="feed-location" className="block text-[11px] font-mono uppercase tracking-wider text-tertiary">
              Location
            </label>
            <div className="relative">
              <MapPin className="w-3.5 h-3.5 text-tertiary absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                id="feed-location"
                type="text"
                value={location}
                onChange={(e) => setLocation(e.target.value)}
                placeholder="e.g. India, Bangalore, Remote"
                className="w-full pl-8 pr-3 py-2 rounded-md bg-root border border-subtle text-xs text-primary placeholder:text-tertiary focus:outline-none focus:border-accent"
              />
            </div>
          </div>

          <div className="md:col-span-2 flex items-center h-[34px]">
            <label className="inline-flex items-center gap-2 text-xs text-secondary cursor-pointer select-none">
              <input
                type="checkbox"
                checked={remoteOnly}
                onChange={(e) => setRemoteOnly(e.target.checked)}
                className="rounded border-subtle bg-root text-accent focus:ring-accent"
              />
              <Globe className="w-3.5 h-3.5 text-tertiary" />
              <span>Remote only</span>
            </label>
          </div>

          <div className="md:col-span-3 flex items-center justify-end gap-2">
            {(appliedFilters.keywords || appliedFilters.location || appliedFilters.is_remote) && (
              <button
                type="button"
                onClick={handleClearFilters}
                className="px-3 py-2 rounded-md border border-subtle bg-root hover:bg-elevated text-xs text-secondary transition"
              >
                Clear
              </button>
            )}
            <button
              type="submit"
              className="px-4 py-2 rounded-md bg-accent hover:bg-accent-hover text-root font-semibold text-xs transition interactive-button focus-ring"
            >
              Filter Jobs
            </button>
          </div>
        </form>

        {/* Set Alert Row */}
        <div className="pt-3 border-t border-subtle flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2 flex-1 min-w-[240px]">
            <Sparkles className="w-3.5 h-3.5 text-accent flex-shrink-0" />
            <span className="text-xs text-secondary">Auto-match alert for Resume ID:</span>
            <input
              type="text"
              value={resumeId}
              onChange={(e) => setResumeId(e.target.value)}
              placeholder="Paste candidate/resume UUID"
              aria-label="Resume ID for job alert"
              className="flex-1 min-w-[180px] max-w-xs px-2.5 py-1.5 rounded-md bg-root border border-subtle text-xs font-mono text-primary placeholder:text-tertiary focus:outline-none focus:border-accent"
            />
          </div>

          <button
            type="button"
            onClick={handleSetAlert}
            disabled={alertLoading}
            className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-md bg-accent-tint hover:bg-accent-tint/80 border border-accent-border text-accent text-xs font-semibold transition focus-ring disabled:opacity-50"
          >
            <Bell className="w-3.5 h-3.5" />
            <span>{alertLoading ? "Saving Alert…" : "Set Alert"}</span>
          </button>
        </div>

        {alertSuccess && (
          <div className="flex items-center gap-2 text-xs text-status-success bg-status-success-bg border border-status-success-border rounded-md px-3 py-2">
            <CheckCircle2 className="w-4 h-4 flex-shrink-0" />
            <span>{alertSuccess}</span>
          </div>
        )}
        {alertError && (
          <div className="flex items-center gap-2 text-xs text-status-error bg-status-error-bg border border-status-error-border rounded-md px-3 py-2">
            <AlertCircle className="w-4 h-4 flex-shrink-0" />
            <span>{alertError}</span>
          </div>
        )}
      </div>

      {/* Error State */}
      {error && (
        <div className="flex items-center gap-2 text-xs text-status-error bg-status-error-bg border border-status-error-border rounded-lg px-4 py-3">
          <AlertCircle className="w-4 h-4 flex-shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Loading State */}
      {loading ? (
        <div className="py-16 flex flex-col items-center justify-center gap-3 bg-surface border border-subtle rounded-lg">
          <div className="w-7 h-7 rounded-full border-2 border-accent border-t-transparent animate-spin" />
          <p className="text-xs font-mono text-secondary">Loading live job feed…</p>
        </div>
      ) : jobs.length === 0 ? (
        <div className="py-12 px-6 text-center border border-dashed border-subtle rounded-lg bg-surface/50">
          <div className="w-10 h-10 rounded-md bg-elevated border border-subtle flex items-center justify-center mx-auto mb-3 text-tertiary">
            <Briefcase className="w-5 h-5" />
          </div>
          <h3 className="text-sm font-medium text-primary">No matching jobs found</h3>
          <p className="text-xs text-secondary max-w-md mx-auto mt-1 leading-relaxed">
            Try broadening your keywords or location filters, or check back after the next scheduled ingestion cycle.
          </p>
        </div>
      ) : (
        <>
          {/* Job Cards Grid */}
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {jobs.map((job) => {
              const match = matchesByJobId[job.id];
              const matchScore =
                typeof job.match_score === "number"
                  ? job.match_score
                  : typeof match?.fit_score === "number"
                  ? match.fit_score
                  : null;
              const criteriaList = Array.isArray(job.criteria_json)
                ? job.criteria_json
                : Array.isArray(job.criteria)
                ? job.criteria
                : [];

              return (
                <article
                  key={job.id}
                  className="p-5 rounded-lg bg-surface border border-subtle hover:border-accent/50 transition shadow-xs flex flex-col justify-between gap-4"
                >
                  <div className="space-y-3">
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <h3 className="text-sm font-semibold text-primary leading-snug line-clamp-2">
                          {job.title}
                        </h3>
                        <div className="flex items-center gap-1.5 text-xs text-secondary mt-1">
                          <Building2 className="w-3.5 h-3.5 text-tertiary flex-shrink-0" />
                          <span className="truncate">{job.company || "Company"}</span>
                        </div>
                      </div>

                      {matchScore !== null && (
                        <span className="inline-flex items-center px-2 py-0.5 rounded-sm bg-status-success-bg border border-status-success-border text-status-success text-micro font-mono font-semibold tabular-nums flex-shrink-0">
                          {matchScore}% Match
                        </span>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center gap-2 text-micro text-tertiary">
                      {job.location && (
                        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-sm bg-elevated border border-subtle">
                          <MapPin className="w-3 h-3" />
                          {job.location}
                        </span>
                      )}
                      {job.is_remote && (
                        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-sm bg-accent-tint border border-accent-border text-accent">
                          <Globe className="w-3 h-3" />
                          Remote
                        </span>
                      )}
                      {job.source && (
                        <span className="font-mono uppercase tracking-wider">{job.source}</span>
                      )}
                    </div>

                    {job.jd_text && (
                      <p className="text-xs text-secondary line-clamp-3 leading-relaxed">
                        {job.jd_text}
                      </p>
                    )}

                    {criteriaList.length > 0 && (
                      <div className="flex flex-wrap gap-1.5">
                        {criteriaList.slice(0, 3).map((c, idx) => (
                          <span
                            key={idx}
                            className="px-2 py-0.5 rounded-sm bg-root border border-subtle text-[11px] text-secondary truncate max-w-full"
                          >
                            {c.text}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>

                  <div className="pt-3 border-t border-subtle flex items-center justify-between gap-2 text-xs">
                    <span className="text-micro font-mono text-tertiary">
                      {job.posted_at
                        ? new Date(job.posted_at).toLocaleDateString()
                        : job.ingested_at
                        ? new Date(job.ingested_at).toLocaleDateString()
                        : "Recent"}
                    </span>

                    {isSafeHttpUrl(job.apply_url) ? (
                      <a
                        href={job.apply_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 px-3 py-1.5 rounded-md bg-accent hover:bg-accent-hover text-root font-semibold text-xs transition interactive-button focus-ring"
                      >
                        <span>Apply</span>
                        <ExternalLink className="w-3 h-3" />
                      </a>
                    ) : (
                      <span className="text-micro text-tertiary font-mono">No external link</span>
                    )}
                  </div>
                </article>
              );
            })}
          </div>

          {/* Pagination */}
          <div className="flex items-center justify-between pt-2 border-t border-subtle text-xs text-secondary">
            <span className="font-mono">
              Showing {pageStart}–{pageEnd} of {total}
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_SIZE))}
                disabled={!hasPrev}
                className="inline-flex items-center gap-1 px-3 py-1.5 rounded-md border border-subtle bg-surface hover:bg-elevated text-xs font-medium disabled:opacity-40 disabled:pointer-events-none transition"
              >
                <ChevronLeft className="w-3.5 h-3.5" />
                <span>Previous</span>
              </button>
              <button
                type="button"
                onClick={() => setOffset((prev) => prev + PAGE_SIZE)}
                disabled={!hasNext}
                className="inline-flex items-center gap-1 px-3 py-1.5 rounded-md border border-subtle bg-surface hover:bg-elevated text-xs font-medium disabled:opacity-40 disabled:pointer-events-none transition"
              >
                <span>Next</span>
                <ChevronRight className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        </>
      )}
    </div>
  );
};

export default LiveJobFeed;
