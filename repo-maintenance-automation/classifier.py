#!/usr/bin/env python3
"""
File: classifier.py
Tool: LLMDataHub Harvester — Resource Classifier
Version: 1.3.0
System: Project Hierion / repo-maintenance-automation
Status: ACTIVE
License: AGPLv3 with Commons Clause

Purpose: Classifies harvested repos as Dataset, Model, Paper, or Tool.
         Also filters out rejected candidates and anything already
         listed in any archive page.

Version History:
  1.0.2  initial stricter dataset filtering
  1.1.0  2026-10-09 added persistent rejected_candidates.txt skip-list,
                     expanded dedup to scan all archive pages
  1.1.1  2026-10-09 anchored file paths to repo root so loads work
                     regardless of cwd
  1.1.2  2026-10-09 report output now writes to the automation logs
                     dir (repo-maintenance-automation/logs/)
  1.2.0  2026-11-22 dead-code purge: removed standalone main()
                     (duplicate pipeline); harvest.py is the single
                     entry point. No classification logic changed.
  1.1.3  2026-10-09 noise and corporate buckets no longer listed in
                     the report. They are counted but not shown. Drops
                     ~130 lines of clutter per harvest. The skip-list
                     is still the way to remember things that score
                     high but should never be added.
  1.3.0  2026-12-21 TOOL-bucket tuning (long-standing backlog):
                     - relevance gate: a tool must show at least one
                       LLM/ML-adjacent signal in name/description/topics
                       before the tool bucket can win. Ends the
                       junk-drawer era where any repo with "platform" +
                       "agent" scored 1.2+ regardless of relevance
                       (megalinter/linter, franken_node/JS runtime,
                       skill-of-skills/catalogue, dbx/DB client,
                       ehr-risk-framework/clinical stats).
                     - generic keyword de-weighting: broad words
                       (platform, framework, sdk, api, cli, dashboard,
                       pipeline, workflow, ...) score 0.1 each instead
                       of 0.3; task-specific LLM words (inference,
                       serving, quantization, fine-tuning, evaluation,
                       embedding, agent, prompt, llm, ...) score 0.3.
                     - model/tool tie-break: a serving/inference tool
                       describing LLMs ("serving framework for large
                       language models") no longer loses the model
                       bucket to a model-keyword pile-up; the tool
                       bucket gets a relevance boost when strong tool
                       signals are present.
                     - tool threshold: a gated tool only needs 0.3
                       (the general 0.75 bar is for datasets/models/
                       papers); one task-specific word after the
                       gate is enough evidence for the TOOLS archive.
                     Scoring for dataset/model/paper is unchanged
                     except that the tool bucket can no longer win
                     without the relevance gate.
"""

import re
from pathlib import Path
from typing import List, Dict, Tuple, Set

# Script dir = repo-maintenance-automation/
SCRIPT_DIR = Path(__file__).resolve().parent
# Repo root = parent of script dir
REPO_ROOT = SCRIPT_DIR.parent

# === CORPORATE BLOCKLIST ===
CORPORATE_BLOCKLIST = [
    "nvidia",
    "huggingface",
    "google",
    "microsoft",
    "meta",
    "amazon",
    "aws",
    "openai",
    "anthropic",
    "deepmind",
    "ibm",
    "intel",
    "amd",
    "apple",
    "salesforce",
    "oracle",
    "tencent",
    "alibaba",
    "baidu",
    "bytedance",
    "youtube",
    "twitch",
    "spotify",
    "netflix",
]

def is_corporate(repo: Dict) -> bool:
    full_name = repo.get("full_name", "").lower()
    owner = full_name.split("/")[0] if "/" in full_name else ""
    for corp in CORPORATE_BLOCKLIST:
        if corp in owner or corp in full_name:
            return True
    return False

# === STRONG DATASET INDICATORS (higher weight) ===
STRONG_DATASET = [
    "dataset",
    "corpus",
    "benchmark",
]

# === WEAK DATASET INDICATORS (lower weight, need multiple) ===
WEAK_DATASET = [
    "qa pairs", "question answering", "sft data", "instruction data",
    "pretraining data", "rlhf data", "dpo data", "conversational data",
    "dialogue data", "multimodal data", "vision-language data",
    "code data", "math data", "reasoning data",
    "labeled data", "annotated data", "crowdsourced data",
    "human-annotated data", "training data", "fine-tuning data",
    "collection", "examples", "samples"
]

# === MODEL INDICATORS ===
MODEL_KEYWORDS = [
    "model", "llm", "large language model", "foundation model",
    "checkpoint", "weights", "parameter", "finetuned", "fine-tuned",
    "lora", "adapter", "quantized", "gguf", "mlx", "onnx",
    "open weight", "pretrained", "pre-trained"
]

# === PAPER INDICATORS ===
PAPER_KEYWORDS = [
    "paper", "arxiv", "preprint", "publication", "research",
    "survey", "review", "benchmark", "evaluation", "analysis",
    "neurips", "icml", "iclr", "acl", "emnlp", "cvpr", "eccv", "iccv"
]

# === TOOL INDICATORS ===
# Two tiers. Generic words describe *any* software project and get a
# small weight (0.1). Task-specific words only make sense in an
# LLM/ML-tooling context and get the full 0.3.
TOOL_KEYWORDS_GENERIC = [
    "framework", "toolkit", "library", "sdk", "api", "cli",
    "dashboard", "platform", "pipeline", "workflow", "orchestrator",
    "plugin", "extension", "harness", "studio", "lab", "server",
    "deployer", "compression",
]

TOOL_KEYWORDS_SPECIFIC = [
    "agent", "skills", "trainer", "evaluator", "inference", "serving",
    "quantization", "fine-tuning", "embedding", "embedding-model",
    "prompt", "prompt-engineering", "llm", "llm-evaluation", "tokenizer",
    "vector", "rag", "retrieval", "eval", "benchmark", "training",
    "deployment", "serving-framework", "inference-engine", "model-serving",
    "lora", "qlora", "sft", "rlhf", "dpo", "quantization-aware",
]

# Back-compat alias: the old flat list.
TOOL_KEYWORDS = TOOL_KEYWORDS_GENERIC + TOOL_KEYWORDS_SPECIFIC

# === LLM / ML RELEVANCE SIGNAL (the gate) ===
# A candidate for the tool bucket must mention at least one of these
# somewhere in name / full_name / description / topics. Without a
# gate the tool bucket is a junk drawer: any repo with "platform" +
# "agent" scores 1.2+ whether or not it has anything to do with LLMs.
RELEVANCE_SIGNALS = [
    "llm", "large language model", "language model", "transformer",
    "gpt", "claude", "gemini", "llama", "mistral", "qwen", "deepseek",
    "ai ", " ai", "artificial intelligence", "machine learning", "ml",
    "deep learning", "neural", "model", "inference", "fine-tune",
    "fine-tuning", "finetune", "training", "embedding", "vector",
    "prompt", "rag", "retrieval", "tokenizer", "quantization", "quantized",
    "dataset", "corpus", "agent", "copilot", "chatbot",
    "ai agent", "ai coding", "mcp", "model context protocol",
    "serving", "sft", "rlhf", "dpo", "lora", "qlora", "gguf", "onnx",
    "openai-compatible", "openai compatible", "vllm", "eval",
    "benchmark", "evaluation", "hallucinat", "instruct-tune",
    "instruction", "vision-language", "vlm", "multimodal",
]

# === STRONG NOISE INDICATORS ===
NOISE_KEYWORDS = [
    "personal website", "portfolio", "blog", "profile", "resume",
    "template", "boilerplate", "demo", "example", "tutorial", "guide",
    "awesome list", "paper list", "curated list", "directory",
    "profile readme", "profile page"
]

# === ARCHIVE PAGES TO SCAN FOR EXISTING ENTRIES ===
ARCHIVE_PAGES = [
    "DATASETS.md",
    "MODELS.md",
    "PAPERS.md",
    "TOOLS.md",
    "AWESOME-LISTS.md",
]

# Path is relative to SCRIPT_DIR (repo-maintenance-automation/)
REJECTED_LOG = "logs/rejected_candidates.txt"

# Buckets that get listed in the report. Everything else is counted
# but hidden — see generate_classification_report().
REPORTABLE_BUCKETS = ["dataset", "model", "paper", "tool"]


def _has_relevance_signal(combined: str) -> bool:
    """True if the candidate shows any LLM/ML-adjacent signal at all."""
    return any(sig in combined for sig in RELEVANCE_SIGNALS)


def classify_repo(repo: Dict) -> Tuple[str, float]:
    name = repo.get("name", "") or ""
    full_name = repo.get("full_name", "") or ""
    description = repo.get("description") or ""
    topics = [t.lower() for t in repo.get("topics", [])]

    combined = f"{name} {full_name} {description} {' '.join(topics)}".lower()

    # Corporate block first
    if is_corporate(repo):
        return "corporate", 0.0

    # Strong noise check
    for noise in NOISE_KEYWORDS:
        if noise in combined:
            return "noise", 0.0

    # === Calculate scores ===
    scores = {"dataset": 0, "model": 0, "paper": 0, "tool": 0}

    # Strong dataset indicators
    for kw in STRONG_DATASET:
        if kw in combined:
            scores["dataset"] += 0.5

    # Weak dataset indicators (need multiple)
    weak_count = 0
    for kw in WEAK_DATASET:
        if kw in combined:
            weak_count += 1
    scores["dataset"] += min(weak_count * 0.1, 0.3)

    # Model indicators
    for kw in MODEL_KEYWORDS:
        if kw in combined:
            scores["model"] += 0.3

    # Paper indicators
    for kw in PAPER_KEYWORDS:
        if kw in combined:
            scores["paper"] += 0.3

    # Tool indicators — generic words are worth less than task-specific ones
    for kw in TOOL_KEYWORDS_GENERIC:
        if kw in combined:
            scores["tool"] += 0.1
    for kw in TOOL_KEYWORDS_SPECIFIC:
        if kw in combined:
            scores["tool"] += 0.3

    # Relevance gate: the tool bucket may only win if the candidate is
    # at least LLM/ML-adjacent. Without this, generic software projects
    # ("a platform for X") flood the report as tools.
    if scores["tool"] > 0 and not _has_relevance_signal(combined):
        scores["tool"] = 0.0

    # Bonus for "dataset" in repo name
    if "dataset" in name.lower():
        scores["dataset"] += 0.3

    # Bonus for "dataset" in topics
    if "dataset" in topics:
        scores["dataset"] += 0.2

    # Find best category
    best_category = max(scores, key=scores.get)
    best_score = scores[best_category]

    # Minimum threshold. The general bar is 0.75 (a dataset/model/paper
    # needs several signals). A *gated* tool is different: once the
    # relevance gate has passed, a single task-specific word is enough
    # evidence for the TOOLS archive ("serving framework for LLMs",
    # "finetune LLMs", "framework for prompting"). So the tool bucket
    # gets its own lower bar of 0.3.
    tool_threshold = 0.3 if best_category == "tool" else 0.75
    if best_score < tool_threshold:
        return "noise", best_score

    return best_category, best_score

def classify_candidates(candidates: List[Dict]) -> Dict[str, List[Dict]]:
    result = {"dataset": [], "model": [], "paper": [], "tool": [], "corporate": [], "noise": []}
    for repo in candidates:
        category, score = classify_repo(repo)
        repo["_category"] = category
        repo["_score"] = score
        result[category].append(repo)
    return result

def generate_classification_report(classified: Dict[str, List[Dict]]) -> str:
    lines = []
    for category, repos in classified.items():
        if not repos:
            continue
        # Count everything, but only list reportable buckets
        if category not in REPORTABLE_BUCKETS:
            lines.append(f"\n## {category.upper()} ({len(repos)}) — skipped")
            continue
        lines.append(f"\n## {category.upper()} ({len(repos)})")
        for repo in repos[:10]:
            stars = repo.get("stars", 0)
            desc = repo.get("description", "")[:80] if repo.get("description") else ""
            lines.append(f"  - {repo['full_name']} ({stars}★, score: {repo.get('_score', 0):.2f})")
            if desc:
                lines.append(f"    {desc}...")
        if len(repos) > 10:
            lines.append(f"  ... and {len(repos) - 10} more")
    return "\n".join(lines)


def load_rejected_candidates(log_path: Path = None) -> Set[str]:
    """Load the persistent rejected-candidates skip-list."""
    if log_path is None:
        log_path = SCRIPT_DIR / REJECTED_LOG
    rejected: Set[str] = set()
    if not log_path.exists():
        return rejected
    with open(log_path, "r") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            repo = line.split("#", 1)[0].strip()
            if repo:
                rejected.add(repo.lower())
    return rejected

def load_all_existing_entries(pages: List[str] = None) -> Set[str]:
    """Scan every archive page for existing entries."""
    if pages is None:
        pages = ARCHIVE_PAGES
    existing: Set[str] = set()
    for page in pages:
        path = REPO_ROOT / page
        if not path.exists():
            continue
        with open(path, "r") as f:
            content = f.read()
        for match in re.finditer(r'\[([^\]]+)\]\(https://github\.com/([^\)/]+/[^\)/]+)\)', content):
            display = match.group(1).strip()
            owner_repo = match.group(2).strip().rstrip("/")
            if display:
                existing.add(display.lower())
            if owner_repo:
                existing.add(owner_repo.lower())
        for match in re.finditer(r'^\*\*([^\*]+)\*\*', content, re.MULTILINE):
            name = match.group(1).strip()
            if name:
                existing.add(name.lower())
    return existing

def load_existing_datasets(datasets_path: Path) -> Set[str]:
    """Kept for backwards compatibility. Prefer load_all_existing_entries()."""
    if not datasets_path.exists():
        return set()
    with open(datasets_path, "r") as f:
        content = f.read()
    existing = set()
    github_links = re.findall(r'\[([^\]]+)\]\(https://github\.com/[^\)]+\)', content)
    existing.update(name.lower() for name in github_links)
    table_rows = re.findall(r'^\|\s*\[?([^\|\]]+)\]?.*?\|', content, re.MULTILINE)
    for row in table_rows:
        name = row.strip().lower()
        if name and name not in ["dataset name", "---"]:
            existing.add(name)
    return existing

def filter_candidates(
    candidates: List[Dict],
    existing: Set[str],
    rejected: Set[str] = None,
) -> List[Dict]:
    """Drop candidates that are already listed or previously rejected."""
    if rejected is None:
        rejected = set()
    filtered = []
    for repo in candidates:
        full_name = (repo.get("full_name", "") or "").lower()
        name = (repo.get("name", "") or "").lower()

        if full_name in existing or name in existing:
            continue

        if full_name in rejected or name in rejected:
            continue

        filtered.append(repo)
    return filtered
