import { useState } from "react";
import { Check, Copy, Sparkles, X } from "lucide-react";

export const BulletRewritePanel = ({
  isOpen,
  onClose,
  criterion,
  rewrites = [],
  loading = false,
  error = "",
}) => {
  const [copiedIdx, setCopiedIdx] = useState(null);

  if (!isOpen) return null;

  const handleCopy = async (text, idx) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedIdx(idx);
      setTimeout(() => setCopiedIdx(null), 2000);
    } catch {
      // Clipboard API unavailable
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/50 backdrop-blur-xs">
      <div className="w-full max-w-lg bg-surface border-l border-subtle h-full flex flex-col shadow-2xl">
        <div className="p-4 border-b border-subtle flex items-center justify-between gap-3">
          <div className="flex items-center gap-2 min-w-0">
            <Sparkles className="w-4 h-4 text-accent shrink-0" />
            <div className="min-w-0">
              <h3 className="text-sm font-bold text-primary truncate">
                Grounded Bullet Rewriter
              </h3>
              {criterion && (
                <p className="text-[11px] text-secondary truncate">
                  Addressing: {criterion}
                </p>
              )}
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-md hover:bg-surface-hover text-secondary hover:text-primary transition"
            aria-label="Close rewrite panel"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-4 space-y-4">
          {loading ? (
            <div className="py-12 flex flex-col items-center gap-3 text-center">
              <div className="w-7 h-7 rounded-full border-2 border-accent border-t-transparent animate-spin" />
              <p className="text-xs font-mono text-secondary">
                Rewriting bullets from your resume text…
              </p>
            </div>
          ) : error ? (
            <div className="p-3 rounded-lg bg-danger-tint border border-danger-border text-xs text-danger">
              {error}
            </div>
          ) : rewrites.length === 0 ? (
            <p className="text-xs text-secondary">
              No grounded bullet rewrites available for this criterion.
            </p>
          ) : (
            rewrites.map((item, idx) => (
              <div
                key={idx}
                className="p-4 rounded-xl bg-root border border-subtle space-y-3"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-micro font-mono uppercase text-accent">
                    Option #{idx + 1}
                  </span>
                  <button
                    type="button"
                    onClick={() => handleCopy(item.rewritten, idx)}
                    className="inline-flex items-center gap-1 px-2 py-1 rounded bg-surface hover:bg-surface-hover border border-subtle text-[11px] text-primary transition"
                  >
                    {copiedIdx === idx ? (
                      <>
                        <Check className="w-3 h-3 text-success" />
                        Copied
                      </>
                    ) : (
                      <>
                        <Copy className="w-3 h-3 text-accent" />
                        Copy
                      </>
                    )}
                  </button>
                </div>

                {item.original && (
                  <div className="space-y-1">
                    <span className="text-[10px] font-mono uppercase text-tertiary">
                      Original
                    </span>
                    <p className="text-xs text-secondary line-through/60 bg-surface/60 p-2 rounded border border-subtle/60">
                      {item.original}
                    </p>
                  </div>
                )}

                <div className="space-y-1">
                  <span className="text-[10px] font-mono uppercase text-success">
                    Rewritten (Grounded)
                  </span>
                  <p className="text-xs text-primary leading-relaxed bg-surface p-2.5 rounded border border-subtle">
                    {item.rewritten}
                  </p>
                </div>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
};
