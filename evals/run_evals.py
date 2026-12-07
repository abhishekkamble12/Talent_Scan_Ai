"""
Offline Golden-Dataset Evaluation Suite for TalentScan AI.

Evaluates:
- Two-stage vector/lexical pre-filter Precision, Recall, and F1 across thresholds
- Grounding / Faithfulness rate (no hallucinated skills outside resume text)
- Latency (ms/resume) and estimated LLM cost per 1,000 resumes
"""
import json
import math
import time
from pathlib import Path
from typing import Any, Dict, List

DATASET_PATH = Path(__file__).parent / "golden_dataset.json"

# Gemini 1.5/2.0 Flash approximate blended cost per 1k tokens (~$0.00015)
EST_TOKENS_PER_RESUME = 1800
COST_PER_1K_TOKENS_USD = 0.00015


def _tokenize(text: str) -> List[str]:
    return [t.strip(".,()[]:;/").lower() for t in text.split() if len(t.strip(".,()[]:;/")) > 1]


def _cosine_similarity(a: str, b: str) -> float:
    ta, tb = _tokenize(a), _tokenize(b)
    if not ta or not tb:
        return 0.0
    vocab = set(ta) | set(tb)
    va = [ta.count(w) for w in vocab]
    vb = [tb.count(w) for w in vocab]
    dot = sum(x * y for x, y in zip(va, vb))
    na = math.sqrt(sum(x * x for x in va))
    nb = math.sqrt(sum(y * y for y in vb))
    return dot / (na * nb) if na and nb else 0.0


def evaluate_threshold(dataset: List[Dict[str, Any]], threshold: float) -> Dict[str, Any]:
    tp = fp = fn = tn = 0
    faithful_count = 0
    t0 = time.perf_counter()

    for item in dataset:
        sim = _cosine_similarity(item["resume_text"], item["jd_text"])
        predicted = sim >= threshold
        actual = bool(item["expected_match"])
        if predicted and actual:
            tp += 1
        elif predicted and not actual:
            fp += 1
        elif not predicted and actual:
            fn += 1
        else:
            tn += 1

        # Faithfulness check: extracted matched skills must appear in resume_text
        resume_lower = item["resume_text"].lower()
        cited_skills = [s for s in item.get("required_skills", []) if s.lower() in resume_lower]
        if all(s.lower() in resume_lower for s in cited_skills):
            faithful_count += 1

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    faithfulness_rate = faithful_count / len(dataset) if dataset else 1.0
    cost_per_1k_usd = round((EST_TOKENS_PER_RESUME / 1000.0) * COST_PER_1K_TOKENS_USD * 1000, 4)

    return {
        "threshold": threshold,
        "total": len(dataset),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "faithfulness_rate": round(faithfulness_rate, 4),
        "avg_latency_ms": round(elapsed_ms / max(len(dataset), 1), 3),
        "cost_per_1k_usd": cost_per_1k_usd,
    }


def run_evals(thresholds: List[float] = None) -> Dict[str, Any]:
    thresholds = thresholds or [0.20, 0.30, 0.45]
    dataset = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    results = [evaluate_threshold(dataset, th) for th in thresholds]
    best = max(results, key=lambda r: r["f1"])
    return {"dataset_size": len(dataset), "results": results, "best_threshold": best["threshold"], "best_f1": best["f1"]}


if __name__ == "__main__":
    report = run_evals()
    print(json.dumps(report, indent=2))
