import React, { useState, useEffect, useRef } from "react";
import {
  Play,
  Send,
  Mic,
  MicOff,
  PhoneOff,
  Lightbulb,
  MessageSquare,
  Clock,
  CheckCircle2,
  XCircle,
  Code2,
  Radio,
  ChevronRight,
  AlertCircle,
} from "lucide-react";
import apiClient from "../../api/client";

type Language = "python" | "javascript" | "java" | "cpp";

interface SampleTest {
  input: string;
  expected_output: string;
  explanation?: string;
}

interface ProblemData {
  id: string;
  title: string;
  difficulty: "easy" | "medium" | "hard" | string;
  description: string;
  constraints?: string[];
  samples?: SampleTest[];
  hints?: string[];
  starter_code?: Partial<Record<Language, string>>;
}

interface TranscriptEntry {
  id: string;
  speaker: "interviewer" | "candidate" | "system";
  text: string;
  timestamp: string;
}

interface RunResult {
  passed: boolean;
  stdout?: string;
  stderr?: string;
  runtime_ms?: number;
  test_results?: Array<{
    input: string;
    expected: string;
    actual: string;
    passed: boolean;
  }>;
}

interface InterviewRoomProps {
  sessionId: string;
  problemId?: string;
  onNavigateToScorecard: (sessionId: string) => void;
  onBackToApp: () => void;
}

const DEFAULT_STARTER_CODE: Record<Language, string> = {
  python: `def solution(nums):\n    # Write your solution here\n    pass\n`,
  javascript: `function solution(nums) {\n  // Write your solution here\n}\n`,
  java: `class Solution {\n    public int[] solution(int[] nums) {\n        // Write your solution here\n        return new int[]{};\n    }\n}\n`,
  cpp: `#include <vector>\nusing namespace std;\n\nclass Solution {\npublic:\n    vector<int> solution(vector<int>& nums) {\n        // Write your solution here\n        return {};\n    }\n};\n`,
};

const LANGUAGE_LABELS: Record<Language, string> = {
  python: "Python 3",
  javascript: "JavaScript",
  java: "Java",
  cpp: "C++17",
};

export const InterviewRoom: React.FC<InterviewRoomProps> = ({
  sessionId,
  problemId: initialProblemId,
  onNavigateToScorecard,
  onBackToApp,
}) => {
  const [problem, setProblem] = useState<ProblemData | null>(null);
  const [loadingProblem, setLoadingProblem] = useState<boolean>(true);
  const [problemError, setProblemError] = useState<string | null>(null);

  const [language, setLanguage] = useState<Language>("python");
  const [code, setCode] = useState<string>(DEFAULT_STARTER_CODE.python);
  const [revealedHints, setRevealedHints] = useState<number>(0);

  const [running, setRunning] = useState<boolean>(false);
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [ending, setEnding] = useState<boolean>(false);
  const [runResult, setRunResult] = useState<RunResult | null>(null);

  // LiveKit / WebRTC stub state
  const [rtcConnected, setRtcConnected] = useState<boolean>(false);
  const [micMuted, setMicMuted] = useState<boolean>(false);
  const [transcript, setTranscript] = useState<TranscriptEntry[]>([
    {
      id: "sys-1",
      speaker: "system",
      text: "Connected to AI Technical Interviewer room.",
      timestamp: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
    },
    {
      id: "int-1",
      speaker: "interviewer",
      text: "Welcome! Take a moment to read the problem statement. Whenever you're ready, walk me through your approach before coding.",
      timestamp: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
    },
  ]);

  // Stopwatch
  const [elapsedSeconds, setElapsedSeconds] = useState<number>(0);
  const transcriptEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const timer = setInterval(() => {
      setElapsedSeconds((prev) => prev + 1);
    }, 1000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    // Simulate WebRTC/LiveKit room connection handshake
    const t = setTimeout(() => setRtcConnected(true), 600);
    return () => clearTimeout(t);
  }, []);

  useEffect(() => {
    transcriptEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [transcript]);

  useEffect(() => {
    let cancelled = false;
    async function loadProblem() {
      setLoadingProblem(true);
      setProblemError(null);
      try {
        let targetProblemId = initialProblemId;
        if (!targetProblemId) {
          const sessionRes = await apiClient.get(`/api/interviews/${sessionId}`);
          targetProblemId = sessionRes.data?.problem_id || sessionRes.data?.problem?.id;
          if (sessionRes.data?.transcript && Array.isArray(sessionRes.data.transcript)) {
            setTranscript(sessionRes.data.transcript);
          }
        }
        if (targetProblemId) {
          const probRes = await apiClient.get(`/api/problems/${targetProblemId}`);
          if (!cancelled && probRes.data) {
            setProblem(probRes.data);
            const starter = probRes.data.starter_code?.[language];
            if (starter) setCode(starter);
          }
        } else if (!cancelled) {
          setProblemError("No problem associated with this interview session.");
        }
      } catch (err: any) {
        if (!cancelled) {
          setProblemError(err?.response?.data?.detail || err?.message || "Failed to load problem.");
        }
      } finally {
        if (!cancelled) setLoadingProblem(false);
      }
    }
    loadProblem();
    return () => {
      cancelled = true;
    };
  }, [sessionId, initialProblemId]);

  const handleLanguageChange = (newLang: Language) => {
    setLanguage(newLang);
    const starter = problem?.starter_code?.[newLang] || DEFAULT_STARTER_CODE[newLang];
    setCode(starter);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Tab") {
      e.preventDefault();
      const target = e.currentTarget;
      const start = target.selectionStart;
      const end = target.selectionEnd;
      const updated = code.substring(0, start) + "    " + code.substring(end);
      setCode(updated);
      requestAnimationFrame(() => {
        target.selectionStart = target.selectionEnd = start + 4;
      });
    }
  };

  const appendTranscript = (speaker: TranscriptEntry["speaker"], text: string) => {
    setTranscript((prev) => [
      ...prev,
      {
        id: `${speaker}-${Date.now()}`,
        speaker,
        text,
        timestamp: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
      },
    ]);
  };

  const handleRunTests = async () => {
    setRunning(true);
    setRunResult(null);
    try {
      const res = await apiClient.post("/api/code/run", {
        session_id: sessionId,
        problem_id: problem?.id,
        language,
        code,
      });
      setRunResult(res.data);
    } catch (err: any) {
      setRunResult({
        passed: false,
        stderr: err?.response?.data?.detail || err?.message || "Execution failed.",
      });
    } finally {
      setRunning(false);
    }
  };

  const handleSubmitCode = async () => {
    setSubmitting(true);
    setRunResult(null);
    try {
      const res = await apiClient.post("/api/code/submit", {
        session_id: sessionId,
        problem_id: problem?.id,
        language,
        code,
      });
      setRunResult(res.data);
      appendTranscript(
        "system",
        res.data?.passed
          ? "Code submitted: All test cases passed."
          : "Code submitted: Some test cases failed."
      );
    } catch (err: any) {
      setRunResult({
        passed: false,
        stderr: err?.response?.data?.detail || err?.message || "Submission failed.",
      });
    } finally {
      setSubmitting(false);
    }
  };

  const handleAskInterviewer = () => {
    appendTranscript("candidate", "Could you give me a hint or review my current approach?");
    setTimeout(() => {
      appendTranscript(
        "interviewer",
        "Think about the time complexity of your inner loop. Can you use a hash map or two-pointer technique to optimize it?"
      );
    }, 500);
  };

  const handleEndInterview = async () => {
    setEnding(true);
    try {
      await apiClient.post(`/api/interviews/${sessionId}/end`, {
        elapsed_seconds: elapsedSeconds,
      });
    } catch {
      // Navigate to scorecard even if end endpoint returns non-2xx in stubbed environments
    } finally {
      setEnding(false);
      onNavigateToScorecard(sessionId);
    }
  };

  const formatTime = (secs: number) => {
    const mins = Math.floor(secs / 60)
      .toString()
      .padStart(2, "0");
    const rem = (secs % 60).toString().padStart(2, "0");
    return `${mins}:${rem}`;
  };

  const difficultyBadgeClass = (diff?: string) => {
    const d = (diff || "").toLowerCase();
    if (d === "easy") return "bg-emerald-500/15 text-emerald-400 border-emerald-500/30";
    if (d === "hard") return "bg-rose-500/15 text-rose-400 border-rose-500/30";
    return "bg-amber-500/15 text-amber-400 border-amber-500/30";
  };

  const lineCount = code.split("\n").length;

  return (
    <div className="min-h-screen bg-root text-primary flex flex-col">
      {/* Top Bar */}
      <header className="h-14 border-b border-subtle bg-surface/90 backdrop-blur px-4 flex items-center justify-between shrink-0">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={onBackToApp}
            className="text-xs text-secondary hover:text-primary transition px-2 py-1 rounded border border-subtle"
          >
            ← Exit
          </button>
          <div className="flex items-center gap-2">
            <Code2 className="w-4 h-4 text-accent" />
            <span className="text-sm font-semibold tracking-tight">
              Technical Interview Room
            </span>
            <span className="text-xs font-mono text-tertiary hidden sm:inline">
              · Session {sessionId.slice(0, 8)}
            </span>
          </div>
        </div>

        <div className="flex items-center gap-3">
          <div className="flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-root border border-subtle text-xs font-mono">
            <Clock className="w-3.5 h-3.5 text-accent" />
            <span>{formatTime(elapsedSeconds)}</span>
          </div>
          <button
            type="button"
            onClick={handleEndInterview}
            disabled={ending}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-rose-600 hover:bg-rose-500 disabled:opacity-60 text-white text-xs font-semibold transition"
          >
            <PhoneOff className="w-3.5 h-3.5" />
            <span>{ending ? "Ending…" : "End Interview"}</span>
          </button>
        </div>
      </header>

      {/* 3-Pane Workspace */}
      <div className="flex-1 grid grid-cols-1 lg:grid-cols-12 min-h-0 overflow-hidden">
        {/* Left Pane: Problem Statement */}
        <section className="lg:col-span-4 border-b lg:border-b-0 lg:border-r border-subtle bg-surface/40 overflow-y-auto p-5 space-y-5">
          {loadingProblem ? (
            <div className="flex items-center gap-2 text-xs text-secondary font-mono">
              <div className="w-4 h-4 rounded-full border-2 border-accent border-t-transparent animate-spin" />
              <span>Loading problem…</span>
            </div>
          ) : problemError ? (
            <div className="p-4 rounded-lg border border-rose-500/30 bg-rose-500/10 text-rose-300 text-xs flex items-start gap-2">
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{problemError}</span>
            </div>
          ) : problem ? (
            <>
              <div className="space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <h1 className="text-lg font-bold text-primary tracking-tight">
                    {problem.title}
                  </h1>
                  <span
                    className={`px-2 py-0.5 rounded-full text-xs font-medium border capitalize ${difficultyBadgeClass(
                      problem.difficulty
                    )}`}
                  >
                    {problem.difficulty}
                  </span>
                </div>
                <p className="text-sm text-secondary leading-relaxed whitespace-pre-wrap">
                  {problem.description}
                </p>
              </div>

              {problem.samples && problem.samples.length > 0 && (
                <div className="space-y-3">
                  <h2 className="text-xs font-semibold uppercase tracking-wider text-tertiary">
                    Sample I/O
                  </h2>
                  {problem.samples.map((s, idx) => (
                    <div
                      key={idx}
                      className="p-3 rounded-lg bg-root border border-subtle space-y-1.5 text-xs font-mono"
                    >
                      <div>
                        <span className="text-tertiary">Input: </span>
                        <span className="text-primary">{s.input}</span>
                      </div>
                      <div>
                        <span className="text-tertiary">Output: </span>
                        <span className="text-emerald-400">{s.expected_output}</span>
                      </div>
                      {s.explanation && (
                        <div className="text-secondary font-sans pt-1">
                          {s.explanation}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}

              {problem.constraints && problem.constraints.length > 0 && (
                <div className="space-y-2">
                  <h2 className="text-xs font-semibold uppercase tracking-wider text-tertiary">
                    Constraints
                  </h2>
                  <ul className="list-disc list-inside text-xs text-secondary space-y-1 font-mono">
                    {problem.constraints.map((c, idx) => (
                      <li key={idx}>{c}</li>
                    ))}
                  </ul>
                </div>
              )}

              {problem.hints && problem.hints.length > 0 && (
                <div className="space-y-2 pt-2 border-t border-subtle">
                  <div className="flex items-center justify-between">
                    <h2 className="text-xs font-semibold uppercase tracking-wider text-tertiary flex items-center gap-1.5">
                      <Lightbulb className="w-3.5 h-3.5 text-amber-400" />
                      <span>Progressive Hints ({revealedHints}/{problem.hints.length})</span>
                    </h2>
                    {revealedHints < problem.hints.length && (
                      <button
                        type="button"
                        onClick={() => setRevealedHints((h) => h + 1)}
                        className="text-xs text-accent hover:underline flex items-center gap-0.5"
                      >
                        <span>Reveal Hint</span>
                        <ChevronRight className="w-3.5 h-3.5" />
                      </button>
                    )}
                  </div>
                  <div className="space-y-2">
                    {problem.hints.slice(0, revealedHints).map((hint, idx) => (
                      <div
                        key={idx}
                        className="p-2.5 rounded-md bg-amber-500/10 border border-amber-500/20 text-xs text-amber-200"
                      >
                        <span className="font-semibold">Hint {idx + 1}: </span>
                        {hint}
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </>
          ) : null}
        </section>

        {/* Center Pane: Code Editor & Execution */}
        <section className="lg:col-span-5 border-b lg:border-b-0 lg:border-r border-subtle flex flex-col min-h-[420px]">
          <div className="h-11 px-3 border-b border-subtle bg-surface/60 flex items-center justify-between gap-2 shrink-0">
            <select
              value={language}
              onChange={(e) => handleLanguageChange(e.target.value as Language)}
              aria-label="Programming Language"
              className="bg-root border border-subtle rounded px-2.5 py-1 text-xs font-mono text-primary focus:outline-none focus:border-accent"
            >
              {(Object.keys(LANGUAGE_LABELS) as Language[]).map((lang) => (
                <option key={lang} value={lang}>
                  {LANGUAGE_LABELS[lang]}
                </option>
              ))}
            </select>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={handleAskInterviewer}
                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded border border-subtle hover:border-accent/60 text-xs text-secondary hover:text-primary transition"
              >
                <MessageSquare className="w-3.5 h-3.5" />
                <span>Ask Interviewer</span>
              </button>
              <button
                type="button"
                onClick={handleRunTests}
                disabled={running || submitting}
                className="inline-flex items-center gap-1.5 px-3 py-1 rounded bg-surface border border-subtle hover:border-accent text-xs font-medium text-primary disabled:opacity-50 transition"
              >
                <Play className="w-3.5 h-3.5 text-emerald-400" />
                <span>{running ? "Running…" : "Run Sample Tests"}</span>
              </button>
              <button
                type="button"
                onClick={handleSubmitCode}
                disabled={running || submitting}
                className="inline-flex items-center gap-1.5 px-3 py-1 rounded bg-accent hover:bg-accent-hover text-root text-xs font-semibold disabled:opacity-50 transition"
              >
                <Send className="w-3.5 h-3.5" />
                <span>{submitting ? "Submitting…" : "Submit"}</span>
              </button>
            </div>
          </div>

          {/* Code Editor Area */}
          <div className="flex-1 flex bg-root overflow-hidden relative font-mono text-xs">
            <div
              aria-hidden="true"
              className="py-3 px-2.5 text-right text-tertiary select-none bg-surface/30 border-r border-subtle leading-6"
            >
              {Array.from({ length: lineCount }, (_, i) => (
                <div key={i}>{i + 1}</div>
              ))}
            </div>
            <textarea
              value={code}
              onChange={(e) => setCode(e.target.value)}
              onKeyDown={handleKeyDown}
              spellCheck={false}
              aria-label="Code Editor"
              className="flex-1 bg-transparent text-primary p-3 leading-6 resize-none focus:outline-none overflow-auto"
            />
          </div>

          {/* Output Panel */}
          {runResult && (
            <div className="h-44 border-t border-subtle bg-surface/70 p-3 overflow-y-auto space-y-2 text-xs font-mono shrink-0">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-1.5 font-semibold">
                  {runResult.passed ? (
                    <>
                      <CheckCircle2 className="w-4 h-4 text-emerald-400" />
                      <span className="text-emerald-400">Tests Passed</span>
                    </>
                  ) : (
                    <>
                      <XCircle className="w-4 h-4 text-rose-400" />
                      <span className="text-rose-400">Tests Failed</span>
                    </>
                  )}
                </div>
                {typeof runResult.runtime_ms === "number" && (
                  <span className="text-tertiary">{runResult.runtime_ms} ms</span>
                )}
              </div>

              {runResult.stdout && (
                <pre className="p-2 rounded bg-root border border-subtle text-secondary whitespace-pre-wrap">
                  {runResult.stdout}
                </pre>
              )}
              {runResult.stderr && (
                <pre className="p-2 rounded bg-rose-500/10 border border-rose-500/30 text-rose-300 whitespace-pre-wrap">
                  {runResult.stderr}
                </pre>
              )}
            </div>
          )}
        </section>

        {/* Right Pane: LiveKit Audio Status & Transcript */}
        <section className="lg:col-span-3 bg-surface/40 flex flex-col min-h-[300px]">
          <div className="p-3 border-b border-subtle flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Radio
                className={`w-4 h-4 ${
                  rtcConnected ? "text-emerald-400 animate-pulse" : "text-amber-400"
                }`}
              />
              <span className="text-xs font-semibold">
                {rtcConnected ? "LiveKit Audio Connected" : "Connecting Audio…"}
              </span>
            </div>
            <button
              type="button"
              onClick={() => setMicMuted((m) => !m)}
              aria-label={micMuted ? "Unmute microphone" : "Mute microphone"}
              className={`p-1.5 rounded-md border transition ${
                micMuted
                  ? "bg-rose-500/15 border-rose-500/30 text-rose-400"
                  : "bg-root border-subtle text-secondary hover:text-primary"
              }`}
            >
              {micMuted ? <MicOff className="w-3.5 h-3.5" /> : <Mic className="w-3.5 h-3.5" />}
            </button>
          </div>

          <div className="flex-1 overflow-y-auto p-3 space-y-3">
            {transcript.map((entry) => (
              <div
                key={entry.id}
                className={`p-2.5 rounded-lg text-xs space-y-1 ${
                  entry.speaker === "interviewer"
                    ? "bg-surface border border-subtle"
                    : entry.speaker === "candidate"
                    ? "bg-accent/10 border border-accent/30 ml-4"
                    : "bg-root/60 border border-subtle text-tertiary italic"
                }`}
              >
                <div className="flex items-center justify-between text-[11px] text-tertiary">
                  <span className="font-semibold capitalize">{entry.speaker}</span>
                  <span className="font-mono">{entry.timestamp}</span>
                </div>
                <p className="text-secondary leading-relaxed">{entry.text}</p>
              </div>
            ))}
            <div ref={transcriptEndRef} />
          </div>
        </section>
      </div>
    </div>
  );
};

export default InterviewRoom;
