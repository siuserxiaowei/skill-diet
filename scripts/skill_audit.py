#!/usr/bin/env python3
"""Read-only multi-root Agent Skill auditor, semantic overlap & startup budget engine.

Zero third-party dependencies (Python 3.9+ stdlib).
Features:
- Multi-client global root discovery (Claude Code, Codex, Antigravity, Cursor,
  OpenClaw, Windsurf, Roo, OpenCode, Cline, ~/.agents/skills)
- Streaming structured log parser supporting .jsonl and .jsonl.zst (with graceful
  degradation and explicit coverage/blind-spot reporting)
- Weak-model smell detection & additive 0-100 health_score (via skill_smell.py)
- Bilingual EN/ZH TF-IDF + Jaccard semantic overlap & conflict detector
- Per-client startup token budget & shadowing/drift warnings
- Circular-symlink & secret-redaction hardening
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from skill_smell import analyze_skill, estimate_tokens

SCRIPT_EXTS = {".py", ".sh", ".bash", ".zsh", ".js", ".mjs", ".cjs", ".ts", ".rb", ".go", ".ps1"}
SKIP_DIR_NAMES = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache"}
STRAY_FILE_NAMES = {
    "LICENSE", "LICENSE.md", "LICENSE.txt", "LEGAL.md", "README.md",
    "CONTRIBUTING.md", "CHANGELOG.md", "meta.json", "package.json",
}
RUNTIME_PROTECTED_DIRS = {"codex-primary-runtime", ".system"}
PROTECTED_SELF = "skill-diet"

KEY_RE = re.compile(r"^([A-Za-z0-9_-]+):(?:[ \t]*(.*))?$")
SECRET_REDACT_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|Bearer\s+[A-Za-z0-9._-]{16,}|"
    r"AIza[0-9A-Za-z_-]{25,}|xox[baprs]-[0-9A-Za-z-]{16,})"
)
MAX_LOG_FILE_BYTES = 25 * 1024 * 1024  # 25 MB safety cap per log file

# Bilingual tokenization stopwords for semantic overlap
EN_STOPWORDS = {
    "use", "when", "user", "asks", "want", "wants", "need", "needs", "help", "helps",
    "skill", "skills", "tool", "tools", "agent", "agents", "task", "tasks", "work",
    "file", "files", "with", "from", "into", "this", "that", "for", "and", "the",
    "your", "their", "about", "using", "based", "local", "run", "create", "make",
    "build", "manage", "support", "supports", "guide", "workflow", "only", "also",
    "not", "should", "must", "can", "will", "via", "for", "all", "any", "new",
}
ZH_FRAME_PHRASES = (
    "当用户需要", "当用户要求", "当用户提到", "适用于用户", "适用于", "用于用户",
    "用于", "使用此技能", "本技能", "技能", "工具", "支持", "帮助用户", "提供", "以及",
)
NEGATION_CLAUSE_RE = re.compile(
    r"(?:do\s+not\s+use\b[^.;\n]*|not\s+for\b[^.;\n]*|excludes?\b[^.;\n]*|"
    r"不负责[^。；\n]*|不用于[^。；\n]*|（走[^）]*）|\(use\s+[^)]+instead\))",
    re.I,
)


def redact_secrets(text: str) -> str:
    return SECRET_REDACT_RE.sub("[REDACTED]", text)


def safe_resolve(path: pathlib.Path) -> Optional[pathlib.Path]:
    """Resolve symlinks safely without crashing on circular links (ELOOP)."""
    try:
        return path.resolve(strict=True)
    except (OSError, RuntimeError):
        return None


def default_roots(home: Optional[pathlib.Path] = None) -> List[Tuple[str, pathlib.Path]]:
    """Discover existing global skill roots. Explicit `home` isolates from process env vars."""
    use_env = home is None
    h = home or pathlib.Path.home()
    claude_dir = pathlib.Path(os.environ["CLAUDE_CONFIG_DIR"]) if (use_env and os.environ.get("CLAUDE_CONFIG_DIR")) else (h / ".claude")
    codex_dir = pathlib.Path(os.environ["CODEX_HOME"]) if (use_env and os.environ.get("CODEX_HOME")) else (h / ".codex")

    candidates: List[Tuple[str, pathlib.Path]] = [
        ("agents", h / ".agents" / "skills"),
        ("claude", claude_dir / "skills"),
        ("codex", codex_dir / "skills"),
        ("gemini-cli", h / ".gemini" / "skills"),
        ("gemini-cfg", h / ".gemini" / "config" / "skills"),
        ("antigravity-cli", h / ".gemini" / "antigravity-cli" / "skills"),
        ("cursor", h / ".cursor" / "skills"),
        ("openclaw", h / ".openclaw" / "skills"),
        ("windsurf", h / ".codeium" / "windsurf" / "skills"),
        ("roo", h / ".roo" / "skills"),
        ("opencode", h / ".config" / "opencode" / "skills"),
        ("cline", h / ".cline" / "skills"),
    ]
    default_codex = h / ".codex" / "skills"
    if str(default_codex) != str(codex_dir / "skills"):
        candidates.append(("codex-default", default_codex))

    seen: set[str] = set()
    result: List[Tuple[str, pathlib.Path]] = []
    for label, p in candidates:
        if p.exists() and p.is_dir():
            resolved = safe_resolve(p)
            key = str(resolved) if resolved else str(p)
            if key not in seen:
                seen.add(key)
                result.append((label, p))
    return result


def _parse_scalar(raw: str) -> Tuple[str, Optional[str]]:
    val = raw.strip()
    if not val:
        return "", None
    if val[0] in {"'", '"'}:
        quote = val[0]
        # Find matching unescaped closing quote (allows trailing `# comment`)
        end_idx: Optional[int] = None
        i = 1
        while i < len(val):
            ch = val[i]
            if quote == '"' and ch == "\\":
                i += 2
                continue
            if quote == "'" and ch == "'" and i + 1 < len(val) and val[i + 1] == "'":
                i += 2
                continue
            if ch == quote:
                end_idx = i
                break
            i += 1
        if end_idx is None:
            return val.strip(quote), "unterminated quoted scalar"
        trailing = val[end_idx + 1 :].strip()
        if trailing and not trailing.startswith("#"):
            return val[1:end_idx], "unexpected trailing characters after quoted scalar"
        quoted = val[: end_idx + 1]
        try:
            parsed = ast.literal_eval(quoted)
            return str(parsed), None
        except (SyntaxError, ValueError):
            return quoted[1:-1], "invalid quoted scalar"
    val = re.sub(r"\s+#.*$", "", val).strip()
    return val, None


def parse_frontmatter(text: str) -> Dict[str, Any]:
    """Strict zero-dependency YAML frontmatter scalar/block parser with diagnostics."""
    out: Dict[str, Any] = {
        "valid": False,
        "name": "",
        "description": "",
        "disable_model_invocation": False,
        "frontmatter_errors": [],
    }
    lines = text.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != "---":
        out["frontmatter_errors"].append("missing opening delimiter")
        return out
    end = next((i for i, ln in enumerate(lines[1:], 1) if ln.strip() == "---"), None)
    if end is None:
        out["frontmatter_errors"].append("missing closing delimiter")
        return out

    fields: Dict[str, str] = {}
    seen: set[str] = set()
    i = 1
    while i < end:
        line = lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue
        m = KEY_RE.match(line)
        if not m:
            out["frontmatter_errors"].append(f"unsupported frontmatter line {i + 1}")
            i += 1
            continue
        key, raw = m.group(1).strip(), (m.group(2) or "").strip()
        if key in seen:
            out["frontmatter_errors"].append(f"duplicate key '{key}'")
        seen.add(key)
        if raw in {">", ">-", "|", "|-", ">+", "|+"}:
            style = raw[0]
            i += 1
            block_lines: List[str] = []
            while i < end:
                child = lines[i]
                if child.strip() and not (child[0] in {" ", "\t"}):
                    break
                block_lines.append(child.strip())
                i += 1
            val = (" ".join(x for x in block_lines if x) if style == ">" else "\n".join(block_lines)).strip()
        else:
            val, err = _parse_scalar(raw)
            if err:
                out["frontmatter_errors"].append(f"key '{key}': {err}")
            i += 1
        fields[key] = val

    out["name"] = fields.get("name", "").strip()
    out["description"] = fields.get("description", "").strip()
    dmi = fields.get("disable-model-invocation", "").strip().lower()
    out["disable_model_invocation"] = dmi in {"true", "yes", "on"}
    if not out["name"]:
        out["frontmatter_errors"].append("missing required key 'name'")
    if not out["description"]:
        out["frontmatter_errors"].append("missing required key 'description'")
    out["valid"] = bool(out["name"] and out["description"] and not out["frontmatter_errors"])
    return out


def _read_openai_yaml_implicit(skill_dir: pathlib.Path) -> Optional[bool]:
    oy = skill_dir / "agents" / "openai.yaml"
    if not oy.exists():
        return None
    try:
        txt = oy.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    m = re.search(r"allow_implicit_invocation\s*:\s*(true|false)", txt, re.I)
    if m:
        return m.group(1).lower() == "true"
    return None


def _tree_fingerprint(skill_dir: pathlib.Path) -> str:
    """Fast content hash over non-ignored files to distinguish identical vs diverged copies."""
    h = hashlib.sha256()
    entries: List[Tuple[str, pathlib.Path]] = []
    for root, dirs, files in os.walk(skill_dir, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIR_NAMES and not d.startswith("temp_"))
        rp = pathlib.Path(root)
        for fn in sorted(files):
            if fn == ".DS_Store":
                continue
            fp = rp / fn
            if fp.is_symlink():
                continue
            entries.append((str(fp.relative_to(skill_dir)), fp))
    for rel, fp in entries[:200]:
        h.update(rel.encode("utf-8", errors="ignore"))
        try:
            if fp.stat().st_size <= 512 * 1024:
                h.update(fp.read_bytes())
            else:
                h.update(str(fp.stat().st_size).encode("ascii"))
        except OSError:
            pass
    return h.hexdigest()[:16]


def inspect_skill_dir(target: pathlib.Path, home: Optional[pathlib.Path] = None) -> Dict[str, Any]:
    skill_md = target / "SKILL.md"
    info: Dict[str, Any] = {
        "has_skill_md": skill_md.exists(),
        "skill_md_escapes_root": False,
        "lines": 0,
        "bytes": 0,
        "frontmatter_name": "",
        "description": "",
        "desc_chars": 0,
        "desc_tokens_est": 0,
        "frontmatter_valid": False,
        "frontmatter_errors": [],
        "disable_model_invocation": False,
        "allow_implicit_invocation": True,
        "has_scripts": False,
        "has_tests": False,
        "has_references": (target / "references").is_dir(),
        "file_count": 0,
        "mtime": 0.0,
        "mtime_str": "N/A",
        "content_hash": "",
        "health_score": 100,
        "grade": "A",
        "smells": [],
        "headings": [],
        "stale_refs": [],
    }
    if not target.is_dir():
        return info

    # Guard against symlinked SKILL.md escaping skill_dir
    if skill_md.is_symlink():
        sm_real = safe_resolve(skill_md)
        tgt_real = safe_resolve(target)
        if not sm_real or not tgt_real or os.path.commonpath((str(sm_real), str(tgt_real))) != str(tgt_real):
            info["skill_md_escapes_root"] = True
            info["frontmatter_errors"].append("SKILL.md symlink escapes skill directory")
            return info

    mtimes: List[float] = []
    file_count = 0
    for root, dirs, files in os.walk(target, followlinks=False):
        dirs[:] = [d for d in dirs if d not in SKIP_DIR_NAMES and not d.startswith("temp_")]
        rp = pathlib.Path(root)
        for fn in files:
            if fn == ".DS_Store":
                continue
            fp = rp / fn
            file_count += 1
            try:
                # Only use non-temp authored file mtimes for grace-window accuracy
                if not fp.is_symlink():
                    mtimes.append(fp.stat().st_mtime)
            except OSError:
                pass
            if fp.suffix.lower() in SCRIPT_EXTS:
                if "tests" in fp.parts or fn.startswith("test_") or fn.endswith((".test.js", ".test.mjs")):
                    info["has_tests"] = True
                else:
                    info["has_scripts"] = True
            if fn.startswith("test_") or "tests" in fp.parts:
                info["has_tests"] = True

    info["file_count"] = file_count
    if mtimes:
        mt = max(mtimes)
        info["mtime"] = mt
        info["mtime_str"] = datetime.fromtimestamp(mt).strftime("%Y-%m-%d")
    info["content_hash"] = _tree_fingerprint(target)

    oy_implicit = _read_openai_yaml_implicit(target)
    if oy_implicit is not None:
        info["allow_implicit_invocation"] = oy_implicit

    if skill_md.exists():
        raw = skill_md.read_text(encoding="utf-8", errors="ignore")
        info["lines"] = raw.count("\n") + 1
        info["bytes"] = len(raw.encode("utf-8"))
        fm = parse_frontmatter(raw)
        info["frontmatter_valid"] = fm["valid"]
        info["frontmatter_errors"] = fm["frontmatter_errors"]
        info["frontmatter_name"] = fm["name"]
        info["description"] = redact_secrets(fm["description"])
        info["desc_chars"] = len(fm["description"])
        info["disable_model_invocation"] = fm["disable_model_invocation"]

        smell_res = analyze_skill(
            target, raw, fm,
            has_scripts=info["has_scripts"],
            has_tests=info["has_tests"],
            home=home,
        )
        info["health_score"] = smell_res["health_score"]
        info["grade"] = smell_res["grade"]
        info["smells"] = smell_res["smells"]
        info["headings"] = smell_res["headings"]
        info["stale_refs"] = smell_res["stale_refs"]
        info["desc_tokens_est"] = smell_res["desc_tokens_est"]

    return info


def _iter_log_lines(fp: pathlib.Path, zstd_bin: Optional[str]) -> Tuple[Iterable[str], Optional[str]]:
    """Stream lines from .jsonl or .jsonl.zst (Python 3.14 zstd or system zstd CLI)."""
    if fp.suffix == ".zst":
        # Tier 1: Python 3.14+ stdlib compression.zstd
        try:
            from compression import zstd as std_zstd  # type: ignore

            def _gen_py() -> Iterable[str]:
                with std_zstd.open(fp, "rt", encoding="utf-8", errors="ignore") as f:
                    for line in f:
                        yield line

            return _gen_py(), None
        except Exception:
            pass
        # Tier 2: system zstd CLI via argv (no shell)
        if zstd_bin:
            def _gen_cli() -> Iterable[str]:
                proc = subprocess.Popen(
                    [zstd_bin, "-q", "-dc", "--", str(fp)],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="ignore",
                )
                try:
                    assert proc.stdout is not None
                    for line in proc.stdout:
                        yield line
                finally:
                    proc.wait()

            return _gen_cli(), None
        return [], "unsupported_compression"

    try:
        if fp.stat().st_size > MAX_LOG_FILE_BYTES:
            return [], "file_too_large"
    except OSError:
        return [], "stat_error"

    def _gen_plain() -> Iterable[str]:
        with fp.open("r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                yield line

    return _gen_plain(), None


SKILL_PATH_RE = re.compile(r"[/\\]skills[/\\]([A-Za-z0-9._-]+)[/\\](?:SKILL\.md\b|scripts[/\\])", re.I)


def _extract_skills_from_record(source: str, obj: Any) -> List[str]:
    """Structured tool-event skill extraction (avoids system-prompt index over-counting)."""
    hits: List[str] = []
    if not isinstance(obj, dict):
        return hits

    def _scan_args(val: Any) -> None:
        if isinstance(val, str):
            hits.extend(SKILL_PATH_RE.findall(val))
        elif isinstance(val, dict):
            for k, v in val.items():
                if k in {"file_path", "path", "Path", "cmd", "command", "CommandLine", "input", "arguments", "args"}:
                    _scan_args(v)
                elif isinstance(v, (dict, list)):
                    _scan_args(v)
        elif isinstance(val, list):
            for item in val:
                _scan_args(item)

    if source == "claude":
        if obj.get("type") == "assistant":
            msg = obj.get("message")
            if isinstance(msg, dict) and isinstance(msg.get("content"), list):
                for block in msg["content"]:
                    if isinstance(block, dict) and block.get("type") == "tool_use":
                        inp = block.get("input")
                        if block.get("name") == "Skill" and isinstance(inp, dict) and isinstance(inp.get("skill"), str):
                            hits.append(inp["skill"])
                        _scan_args(inp)
    elif source == "codex":
        payload = obj.get("payload")
        if isinstance(payload, dict) and payload.get("type") in {"function_call", "custom_tool_call"}:
            _scan_args(payload.get("arguments") or payload.get("input"))
        elif obj.get("type") in {"function_call", "custom_tool_call"}:
            _scan_args(obj.get("arguments") or obj.get("input"))
    elif source == "antigravity":
        tcs = obj.get("tool_calls") or (obj.get("plannerResponse") or {}).get("toolCalls") if isinstance(obj.get("plannerResponse"), dict) else obj.get("tool_calls")
        if isinstance(tcs, list):
            for tc in tcs:
                if isinstance(tc, dict):
                    _scan_args(tc.get("args") or tc.get("arguments"))
        # Direct tool-step record shape
        if obj.get("tool") in {"read_file", "run_command", "view_file"}:
            _scan_args(obj.get("args") or obj.get("input"))
        for top_key in ("CommandLine", "Path"):
            if isinstance(obj.get(top_key), str):
                _scan_args(obj[top_key])

    return hits


def scan_usage_logs(
    days: int,
    home: Optional[pathlib.Path] = None,
    max_files_per_source: int = 1000,
) -> Dict[str, Any]:
    """Stream-parse recent session logs for Claude Code, Codex (.jsonl/.zst), and Antigravity."""
    use_env = home is None
    h = home or pathlib.Path.home()
    cutoff = time.time() - days * 86400
    zstd_bin = shutil.which("zstd")

    claude_root = (
        pathlib.Path(os.environ["CLAUDE_CONFIG_DIR"]) if (use_env and os.environ.get("CLAUDE_CONFIG_DIR")) else (h / ".claude")
    ) / "projects"
    codex_root = (
        pathlib.Path(os.environ["CODEX_HOME"]) if (use_env and os.environ.get("CODEX_HOME")) else (h / ".codex")
    ) / "sessions"
    agy_root = h / ".gemini" / "antigravity-cli" / "brain"

    counts: Dict[str, Counter[str]] = defaultdict(Counter)
    last_used: Dict[str, float] = {}
    source_meta: Dict[str, Dict[str, Any]] = {}

    def _collect_walk(root: pathlib.Path, suffixes: Tuple[str, ...]) -> List[Tuple[float, pathlib.Path]]:
        found: List[Tuple[float, pathlib.Path]] = []
        if not root.exists():
            return found
        for dirpath, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            dp = pathlib.Path(dirpath)
            for fn in files:
                if fn.endswith(suffixes):
                    fp = dp / fn
                    try:
                        mt = fp.stat().st_mtime
                        if mt >= cutoff:
                            found.append((mt, fp))
                    except OSError:
                        continue
        return found

    def _collect_agy(root: pathlib.Path) -> List[Tuple[float, pathlib.Path]]:
        found: List[Tuple[float, pathlib.Path]] = []
        if not root.exists():
            return found
        for conv in root.iterdir():
            if not conv.is_dir() or conv.is_symlink():
                continue
            tf = conv / ".system_generated" / "logs" / "transcript.jsonl"
            if tf.exists() and not tf.is_symlink():
                try:
                    mt = tf.stat().st_mtime
                    if mt >= cutoff:
                        found.append((mt, tf))
                except OSError:
                    continue
        return found

    sources = [
        ("claude", _collect_walk(claude_root, (".jsonl",))),
        ("codex", _collect_walk(codex_root, (".jsonl", ".jsonl.zst"))),
        ("antigravity", _collect_agy(agy_root)),
    ]

    for label, candidates in sources:
        candidates.sort(key=lambda x: x[0], reverse=True)
        total_found = len(candidates)
        truncated = max_files_per_source > 0 and total_found > max_files_per_source
        selected = candidates[:max_files_per_source] if max_files_per_source > 0 else candidates

        unsupported = 0
        parse_errors = 0
        scanned = 0
        for mt, fp in selected:
            lines_iter, err = _iter_log_lines(fp, zstd_bin)
            if err == "unsupported_compression":
                unsupported += 1
                continue
            if err:
                parse_errors += 1
                continue
            scanned += 1
            for line in lines_iter:
                if "skill" not in line.lower() and "SKILL.md" not in line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    parse_errors += 1
                    continue
                for sk_name in _extract_skills_from_record(label, obj):
                    counts[sk_name][label] += 1
                    if mt > last_used.get(sk_name, 0.0):
                        last_used[sk_name] = mt

        source_meta[label] = {
            "files_considered": total_found,
            "files_scanned": scanned,
            "truncated": truncated,
            "unsupported_files": unsupported,
            "parse_errors": parse_errors,
            "complete": (not truncated) and (unsupported == 0),
        }

    usage_map = {k: dict(v) for k, v in counts.items()}
    last_used_str = {k: datetime.fromtimestamp(ts).strftime("%Y-%m-%d") for k, ts in last_used.items()}
    return {
        "days": days,
        "covered_clients": ["claude", "codex", "antigravity"],
        "uncovered_clients": ["cursor", "openclaw", "windsurf", "roo", "opencode", "cline"],
        "sources": source_meta,
        "usage": usage_map,
        "last_used": last_used_str,
    }


def _tokenize_bilingual(text: str) -> List[str]:
    """Zero-dependency EN + ZH tokenizer with negation stripping and CJK bigrams."""
    if not text:
        return []
    cleaned = unicodedata.normalize("NFKC", text)
    cleaned = NEGATION_CLAUSE_RE.sub(" ", cleaned)
    cleaned = re.sub(r"https?://\S+|~?/[\w./-]+", " ", cleaned)
    for phrase in ZH_FRAME_PHRASES:
        cleaned = cleaned.replace(phrase, " ")

    tokens: List[str] = []
    # English/ASCII words
    for w in re.findall(r"[a-zA-Z][a-zA-Z0-9]{1,}", cleaned.lower()):
        if w in EN_STOPWORDS:
            continue
        if len(w) > 4 and w.endswith("ing"):
            w = w[:-3]
        elif len(w) > 4 and w.endswith("ed"):
            w = w[:-2]
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        if w not in EN_STOPWORDS and len(w) >= 2:
            tokens.append(w)

    # CJK overlapping bigrams
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", cleaned):
        for i in range(len(seg) - 1):
            tokens.append(seg[i : i + 2])
    return tokens


def detect_semantic_overlaps(skills: Sequence[Dict[str, Any]], threshold: float = 0.24) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Bilingual TF-IDF cosine + IDF-Jaccard overlap detector with suite-sibling suppression."""
    if len(skills) < 2:
        return [], []

    n_docs = len(skills)
    field_tokens: Dict[str, Dict[str, Counter[str]]] = {}
    df: Counter[str] = Counter()

    # Count prefix families to suppress normal suite siblings (e.g. lark-* with >=3 members)
    prefix_counts: Counter[str] = Counter()
    for sk in skills:
        nm = sk["folder_name"]
        if "-" in nm:
            pref = nm.split("-", 1)[0]
            if len(pref) >= 3:
                prefix_counts[pref] += 1

    for sk in skills:
        nm = sk["folder_name"]
        t_name = Counter(_tokenize_bilingual(nm.replace("-", " ").replace("_", " ")))
        t_desc = Counter(_tokenize_bilingual(sk.get("description", "")))
        t_head = Counter(_tokenize_bilingual(" ".join(sk.get("headings", []))))
        field_tokens[nm] = {"name": t_name, "desc": t_desc, "head": t_head}
        for tok in set(t_name) | set(t_desc) | set(t_head):
            df[tok] += 1

    idf = {tok: math.log((n_docs + 1.0) / (cnt + 1.0)) + 1.0 for tok, cnt in df.items() if cnt / n_docs <= 0.50}

    def _vec(counter: Counter[str]) -> Tuple[Dict[str, float], float]:
        v = {t: (1.0 + math.log(c)) * idf[t] for t, c in counter.items() if t in idf}
        norm = math.sqrt(sum(x * x for x in v.values()))
        return v, norm

    vecs: Dict[str, Dict[str, Tuple[Dict[str, float], float]]] = {}
    for nm, ft in field_tokens.items():
        vecs[nm] = {k: _vec(c) for k, c in ft.items()}

    def _cos(a: Tuple[Dict[str, float], float], b: Tuple[Dict[str, float], float]) -> float:
        va, na = a
        vb, nb = b
        if na == 0.0 or nb == 0.0:
            return 0.0
        if len(va) > len(vb):
            va, vb = vb, va
        dot = sum(w * vb[t] for t, w in va.items() if t in vb)
        return dot / (na * nb)

    def _idf_jaccard_and_contain(va: Dict[str, float], vb: Dict[str, float]) -> Tuple[float, float, List[str]]:
        if not va or not vb:
            return 0.0, 0.0, []
        shared = sorted((set(va) & set(vb)), key=lambda t: -idf.get(t, 0.0))
        if not shared:
            return 0.0, 0.0, []
        inter = sum(idf.get(t, 1.0) for t in shared)
        wa = sum(idf.get(t, 1.0) for t in va)
        wb = sum(idf.get(t, 1.0) for t in vb)
        jacc = inter / max(1e-9, wa + wb - inter)
        contain = inter / max(1e-9, min(wa, wb))
        return jacc, contain, shared

    names = [sk["folder_name"] for sk in skills]
    pairs: List[Dict[str, Any]] = []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = names[i], names[j]
            s_desc = _cos(vecs[a]["desc"], vecs[b]["desc"])
            s_name = _cos(vecs[a]["name"], vecs[b]["name"])
            s_head = _cos(vecs[a]["head"], vecs[b]["head"])
            j_idf, contain, shared = _idf_jaccard_and_contain(vecs[a]["desc"][0], vecs[b]["desc"][0])

            same_suite = ("-" in a and "-" in b and a.split("-", 1)[0] == b.split("-", 1)[0] and prefix_counts[a.split("-", 1)[0]] >= 3)
            if same_suite and s_desc < 0.35:
                continue

            kind = None
            if (s_desc >= max(0.30, threshold) and len(shared) >= 2) or (s_desc >= threshold and s_name >= 0.40) or (j_idf >= 0.22 and len(shared) >= 3):
                kind = "duplicate-trigger"
            elif contain >= 0.45 and s_desc >= 0.18 and len(shared) >= 2:
                kind = "subset-overlap"
            elif s_desc >= max(0.22, threshold - 0.02) and len(shared) >= 2:
                kind = "neighbor-review"
            elif s_desc >= 0.18 and s_head >= 0.22 and len(shared) >= 2:
                kind = "neighbor-review"

            if kind:
                score = round(max(s_desc, 0.7 * s_desc + 0.3 * s_name), 3)
                pairs.append({
                    "a": a,
                    "b": b,
                    "kind": kind,
                    "score": score,
                    "s_desc": round(s_desc, 3),
                    "s_name": round(s_name, 3),
                    "contain": round(contain, 3),
                    "shared_terms": shared[:6],
                })

    pairs.sort(key=lambda x: (-x["score"], x["a"], x["b"]))

    # Build clusters (prefix suites + semantic collision groups without chaining)
    clusters: List[Dict[str, Any]] = []
    for pref, cnt in sorted(prefix_counts.items()):
        if cnt >= 5:
            members = sorted(nm for nm in names if nm.startswith(pref + "-"))
            clusters.append({"theme": f"suite:{pref}-*", "count": len(members), "members": members})

    used_in_cluster: set[str] = set()
    for pr in pairs:
        if pr["kind"] != "duplicate-trigger":
            continue
        if pr["a"] in used_in_cluster and pr["b"] in used_in_cluster:
            continue
        members = [pr["a"], pr["b"]]
        used_in_cluster.update(members)
        clusters.append({
            "theme": f"overlap:{'/'.join(pr['shared_terms'][:3]) or pr['a']}",
            "count": 2,
            "members": members,
            "score": pr["score"],
        })

    return pairs[:40], clusters


def _load_agy_excludes(home: pathlib.Path) -> set[str]:
    p = home / ".gemini" / "config" / "skills.json"
    if not p.exists():
        return set()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return set(data.get("exclude") or [])
    except Exception:
        return set()


def compute_client_budgets_and_shadows(
    skills: Sequence[Dict[str, Any]],
    roots_present: set[str],
    home: pathlib.Path,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Compute per-client visible skill startup budgets and shadowing/drift warnings."""
    agy_excludes = _load_agy_excludes(home)

    client_chains: List[Tuple[str, List[str]]] = [
        ("claude", ["claude"]),
        ("codex", ["codex", "codex-default", "agents"]),
        ("antigravity", ["gemini-cli", "antigravity-cli", "gemini-cfg", "agents"]),
        ("cursor", ["cursor"]),
        ("openclaw", ["openclaw"]),
    ]

    budgets: List[Dict[str, Any]] = []
    shadows: List[Dict[str, Any]] = []

    for client, chain in client_chains:
        active_chain = [r for r in chain if r in roots_present]
        if not active_chain:
            continue
        visible_skills: List[Dict[str, Any]] = []
        seen_names: Dict[str, Tuple[str, str]] = {}  # name -> (root, content_hash)

        for sk in skills:
            nm = sk["folder_name"]
            occ_by_root = {o["root"]: o for o in sk["occurrences"]}
            matched_roots = [r for r in active_chain if r in occ_by_root]
            if not matched_roots:
                continue

            # Shadowing check across precedence chain
            if len(matched_roots) > 1:
                winner = matched_roots[0]
                losers = matched_roots[1:]
                winner_res = occ_by_root[winner]["resolved"]
                loser_res = [occ_by_root[lr]["resolved"] for lr in losers]
                if any(lr != winner_res for lr in loser_res):
                    shadows.append({
                        "code": "WARN_DIVERGENT_COPY_SHADOW",
                        "client": client,
                        "skill": nm,
                        "winner_root": winner,
                        "shadowed_roots": losers,
                        "detail": f"{winner}/{nm} shadows different physical copy in {', '.join(losers)}",
                    })
                if client == "antigravity" and winner in {"gemini-cli", "antigravity-cli"} and nm in agy_excludes:
                    shadows.append({
                        "code": "WARN_AGY_CLI_EXCLUDE_BYPASS",
                        "client": "antigravity",
                        "skill": nm,
                        "winner_root": winner,
                        "detail": f"{winner}/{nm} bypasses ~/.gemini/config/skills.json exclude list",
                    })

            # Visibility check
            if client == "claude" and sk["disable_model_invocation"]:
                continue
            if client == "codex" and not sk["allow_implicit_invocation"]:
                continue
            if client == "antigravity" and nm in agy_excludes and matched_roots[0] not in {"gemini-cli", "antigravity-cli"}:
                continue
            if nm not in seen_names:
                seen_names[nm] = (matched_roots[0], sk["content_hash"])
                visible_skills.append(sk)

        total_chars = sum(s["desc_chars"] + len(s["folder_name"]) + 20 for s in visible_skills)
        est_tokens = sum(s["desc_tokens_est"] + 12 for s in visible_skills)
        warning = ""
        if client == "claude" and est_tokens > 2000:
            warning = "approaching/exceeding 1% startup budget on 200K window"
        elif est_tokens > 5000:
            warning = "high startup skill tax (>5K est. tokens)"

        budgets.append({
            "client": client,
            "roots": active_chain,
            "visible_skills": len(visible_skills),
            "desc_chars": total_chars,
            "est_tokens": est_tokens,
            "warning": warning,
        })

    # Frontmatter name mismatch check
    for sk in skills:
        if sk["frontmatter_name"] and sk["frontmatter_name"] != sk["folder_name"]:
            shadows.append({
                "code": "WARN_FRONTMATTER_NAME_MISMATCH",
                "client": "all",
                "skill": sk["folder_name"],
                "detail": f"folder '{sk['folder_name']}' != frontmatter name '{sk['frontmatter_name']}'",
            })

    return budgets, shadows


def run_audit(
    roots: List[Tuple[str, pathlib.Path]],
    days: int = 30,
    grace_days: int = 7,
    line_threshold: int = 120,
    desc_threshold: int = 220,
    smell_threshold: int = 75,
    overlap_threshold: float = 0.24,
    scan_logs: bool = True,
    max_log_files: int = 1000,
    home: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    now = time.time()
    grace_cutoff = now - grace_days * 86400
    h = home or pathlib.Path.home()

    usage_info = scan_usage_logs(days=days, home=home, max_files_per_source=max_log_files) if scan_logs else {
        "days": days,
        "covered_clients": [],
        "uncovered_clients": ["claude", "codex", "antigravity", "cursor", "openclaw", "windsurf", "roo", "opencode", "cline"],
        "sources": {},
        "usage": {},
        "last_used": {},
    }
    usage_map: Dict[str, Dict[str, int]] = usage_info["usage"]
    last_used_map: Dict[str, str] = usage_info["last_used"]

    broken_links: List[Dict[str, str]] = []
    stray_entries: List[Dict[str, str]] = []
    root_stats: List[Dict[str, Any]] = []
    by_name: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    for label, rpath in roots:
        if not rpath.exists():
            continue
        entries = [p for p in sorted(rpath.iterdir()) if not p.name.startswith(".")]
        r_broken = 0
        r_stray = 0
        r_skills = 0
        for p in entries:
            if p.name in RUNTIME_PROTECTED_DIRS:
                continue
            is_link = p.is_symlink()
            resolved = safe_resolve(p)
            if is_link and resolved is None:
                r_broken += 1
                try:
                    raw_target = os.readlink(p)
                except OSError:
                    raw_target = "(unreadable)"
                broken_links.append({
                    "root": label,
                    "name": p.name,
                    "path": str(p),
                    "target": raw_target,
                })
                continue

            if resolved is None:
                r_stray += 1
                stray_entries.append({"root": label, "name": p.name, "path": str(p), "kind": "unresolvable"})
                continue

            if resolved.is_file() or p.name in STRAY_FILE_NAMES:
                r_stray += 1
                stray_entries.append({
                    "root": label,
                    "name": p.name,
                    "path": str(p),
                    "kind": "file" if resolved.is_file() else "dir",
                })
                continue

            if not (resolved / "SKILL.md").exists():
                r_stray += 1
                stray_entries.append({
                    "root": label,
                    "name": p.name,
                    "path": str(p),
                    "kind": "dir-no-skill-md",
                })
                continue

            r_skills += 1
            by_name[p.name].append({
                "root": label,
                "path": str(p),
                "is_symlink": is_link,
                "resolved": str(resolved),
            })

        root_stats.append({
            "label": label,
            "path": str(rpath),
            "entries": len(entries),
            "skills": r_skills,
            "broken": r_broken,
            "stray": r_stray,
        })

    skills: List[Dict[str, Any]] = []
    duplicates: List[Dict[str, Any]] = []
    quadrants: Dict[str, List[str]] = {"clean": [], "dedupe": [], "upgrade": [], "keep": []}
    uncovered_set = set(usage_info.get("uncovered_clients", []))

    for folder_name, occs in sorted(by_name.items()):
        distinct_real = sorted(set(o["resolved"] for o in occs))
        inspected = [(rp, inspect_skill_dir(pathlib.Path(rp), home=h)) for rp in distinct_real]
        inspected.sort(key=lambda x: x[1]["mtime"], reverse=True)
        rep_path, meta = inspected[0]

        occ_roots = [o["root"] for o in occs]
        # Determine whether telemetry actually covers at least one root where this skill lives
        covered_root_labels = {"agents", "claude", "codex", "codex-default", "gemini-cli", "gemini-cfg", "antigravity-cli"}
        usage_known = scan_logs and any(r in covered_root_labels for r in occ_roots)

        # Match usage by folder name or frontmatter name
        u_detail: Dict[str, int] = dict(usage_map.get(folder_name, {}))
        fm_name = meta["frontmatter_name"]
        if fm_name and fm_name != folder_name and fm_name in usage_map:
            for k, v in usage_map[fm_name].items():
                u_detail[k] = u_detail.get(k, 0) + v
        total_calls = sum(u_detail.values())
        last_used = last_used_map.get(folder_name) or (last_used_map.get(fm_name) if fm_name else None)
        is_recent = meta["mtime"] >= grace_cutoff if meta["mtime"] > 0 else False

        bloat_reasons: List[str] = []
        if meta["lines"] > line_threshold:
            bloat_reasons.append(f"long SKILL.md ({meta['lines']} lines > {line_threshold})")
        if meta["desc_chars"] > desc_threshold:
            bloat_reasons.append(f"verbose description ({meta['desc_chars']} chars > {desc_threshold})")
        if meta["health_score"] < smell_threshold:
            bloat_reasons.append(f"health {meta['health_score']}/100 ({meta['grade']})")
        if meta["stale_refs"]:
            bloat_reasons.append(f"stale paths ({len(meta['stale_refs'])})")
        if not meta["frontmatter_valid"]:
            bloat_reasons.append("invalid frontmatter")

        diverged = False
        if len(distinct_real) > 1:
            hashes = {m["content_hash"] for _, m in inspected}
            diverged = len(hashes) > 1
            duplicates.append({
                "name": folder_name,
                "physical_copies": len(distinct_real),
                "diverged": diverged,
                "paths": distinct_real,
                "roots": occ_roots,
            })

        secondary_findings: List[str] = []
        if len(distinct_real) > 1:
            secondary_findings.append("diverged-duplicates" if diverged else "identical-duplicates")
        if bloat_reasons:
            secondary_findings.append("needs-upgrade")
        if not usage_known:
            secondary_findings.append("telemetry-uncovered")

        # 4-Quadrant triage (never silently mark telemetry-uncovered skills as dead unless pure-prompt + explicit)
        if folder_name == PROTECTED_SELF:
            quadrant = "keep"
            reason = "protected self (skill-diet)"
        elif total_calls == 0 and usage_known and not meta["has_scripts"] and not is_recent:
            quadrant = "clean"
            reason = f"0 calls in {days}d, pure prompt" + (f", {len(distinct_real)} copies" if len(distinct_real) > 1 else "")
        elif len(distinct_real) > 1:
            quadrant = "dedupe"
            reason = f"{len(distinct_real)} {'diverged' if diverged else 'identical'} copies -> unify to SSOT"
        elif bloat_reasons and (total_calls > 0 or meta["has_scripts"] or not usage_known):
            quadrant = "upgrade"
            reason = "; ".join(bloat_reasons)
        elif not scan_logs and not meta["has_scripts"] and not is_recent:
            quadrant = "clean"
            reason = "pure prompt (logs skipped; verify before deleting)"
        else:
            quadrant = "keep"
            if not usage_known:
                reason = "client logs not scanned (verify manually)"
            elif is_recent and total_calls == 0:
                reason = f"recently modified (within {grace_days}d grace window)"
            elif meta["has_scripts"]:
                reason = f"lean script-backed tool (health {meta['health_score']}/100)"
            else:
                reason = f"active ({total_calls} calls in {days}d, health {meta['health_score']}/100)"

        quadrants[quadrant].append(folder_name)
        skills.append({
            "name": folder_name,
            "folder_name": folder_name,
            "quadrant": quadrant,
            "reason": reason,
            "secondary_findings": secondary_findings,
            "representative_path": rep_path,
            "occurrences": occs,
            "physical_copies": len(distinct_real),
            "diverged_copies": diverged,
            "usage_known": usage_known,
            "usage_calls": total_calls,
            "usage_by_agent": u_detail,
            "last_used_date": last_used,
            "bloat_reasons": bloat_reasons,
            **meta,
        })

    overlap_pairs, overlap_clusters = detect_semantic_overlaps(skills, threshold=overlap_threshold)
    roots_present = {r["label"] for r in root_stats}
    client_budgets, shadows = compute_client_budgets_and_shadows(skills, roots_present, h)

    total_desc_chars = sum(s["desc_chars"] for s in skills if not s["disable_model_invocation"])
    total_desc_tokens = sum(s["desc_tokens_est"] for s in skills if not s["disable_model_invocation"])
    total_lines = sum(s["lines"] for s in skills)
    total_physical_copies = sum(s["physical_copies"] for s in skills)
    avg_health = round(sum(s["health_score"] for s in skills) / len(skills), 1) if skills else 100.0

    return {
        "schema_version": "0.2.0",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "params": {
            "days": days,
            "grace_days": grace_days,
            "line_threshold": line_threshold,
            "desc_threshold": desc_threshold,
            "smell_threshold": smell_threshold,
        },
        "summary": {
            "roots_scanned": len(root_stats),
            "unique_skills": len(skills),
            "total_physical_copies": total_physical_copies,
            "duplicate_skill_names": len(duplicates),
            "broken_links": len(broken_links),
            "stray_entries": len(stray_entries),
            "shadow_warnings": len(shadows),
            "overlap_pairs": len(overlap_pairs),
            "avg_health_score": avg_health,
            "total_visible_desc_chars": total_desc_chars,
            "est_visible_desc_tokens": total_desc_tokens,
            "total_skill_md_lines": total_lines,
            "quadrant_counts": {k: len(v) for k, v in quadrants.items()},
        },
        "roots": root_stats,
        "client_budgets": client_budgets,
        "shadows": shadows,
        "usage_scan": {
            "days": usage_info["days"],
            "covered_clients": usage_info["covered_clients"],
            "uncovered_clients": usage_info["uncovered_clients"],
            "sources": usage_info["sources"],
        },
        "broken_links": broken_links,
        "stray_entries": stray_entries,
        "duplicates": duplicates,
        "overlap_pairs": overlap_pairs,
        "overlap_clusters": overlap_clusters,
        "quadrants": quadrants,
        "skills": skills,
    }


def render_markdown(report: Dict[str, Any]) -> str:
    s = report["summary"]
    qc = s["quadrant_counts"]
    lines: List[str] = [
        "# skill-diet Audit Report (Read-Only)",
        "",
        f"- Roots scanned: **{s['roots_scanned']}** | Unique skills: **{s['unique_skills']}** | Physical copies: **{s['total_physical_copies']}** (duplicates: **{s['duplicate_skill_names']}**)",
        f"- Avg Health Score: **{s['avg_health_score']}/100** | Broken symlinks: **{s['broken_links']}** | Stray entries: **{s['stray_entries']}** | Shadow warnings: **{s['shadow_warnings']}**",
        f"- Visible `description` budget: **{s['total_visible_desc_chars']:,} chars** (~**{s['est_visible_desc_tokens']:,} est. tokens**) | Total `SKILL.md` lines: **{s['total_skill_md_lines']:,}**",
        f"- 4-Quadrant triage: **Clean {qc['clean']}** · **Dedupe {qc['dedupe']}** · **Upgrade {qc['upgrade']}** · **Keep {qc['keep']}**",
        "",
        "## Roots",
        "| Root | Path | Skills | Broken | Stray |",
        "|---|---|---:|---:|---:|",
    ]
    for r in report["roots"]:
        lines.append(f"| `{r['label']}` | `{r['path']}` | {r['skills']} | {r['broken']} | {r['stray']} |")

    if report.get("client_budgets"):
        lines += [
            "",
            "## Startup Context Budget (Per Client)",
            "| Client | Visible Skills | Desc Chars | Est. Tokens | Note |",
            "|---|---:|---:|---:|---|",
        ]
        for b in report["client_budgets"]:
            lines.append(f"| `{b['client']}` | {b['visible_skills']} | {b['desc_chars']:,} | ~{b['est_tokens']:,} | {b['warning'] or 'ok'} |")

    # Telemetry coverage notice
    u_sources = report.get("usage_scan", {}).get("sources", {})
    if u_sources:
        notes = []
        for src, meta in u_sources.items():
            flags = []
            if meta.get("truncated"):
                flags.append("truncated")
            if meta.get("unsupported_files"):
                flags.append(f"{meta['unsupported_files']} .zst skipped (install zstd)")
            notes.append(f"{src}: {meta['files_scanned']}/{meta['files_considered']} files" + (f" [{', '.join(flags)}]" if flags else ""))
        lines += ["", f"> Usage log coverage ({report['usage_scan']['days']}d): " + " · ".join(notes) + " (Cursor/OpenClaw/Windsurf/Roo logs not scanned)."]

    if report["shadows"]:
        lines += ["", f"## Shadowing & Drift Warnings ({len(report['shadows'])})"]
        for sh in report["shadows"][:20]:
            lines.append(f"- `{sh['code']}` (`{sh['client']}` / `{sh['skill']}`): {sh['detail']}")

    if report["broken_links"]:
        lines += ["", f"## Broken Symlinks ({len(report['broken_links'])})"]
        for b in report["broken_links"][:30]:
            lines.append(f"- `{b['root']}/{b['name']}` -> `{b['target']}`")

    if report["duplicates"]:
        lines += ["", f"## Physical Duplicates Across Roots ({len(report['duplicates'])})"]
        for d in report["duplicates"][:25]:
            tag = "DIVERGED" if d.get("diverged") else "identical"
            lines.append(f"- `{d['name']}`: **{d['physical_copies']} copies** ({tag}) in {', '.join(d['roots'])}")

    if report.get("overlap_pairs"):
        lines += ["", f"## Semantic Overlap & Trigger Collisions ({len(report['overlap_pairs'])})"]
        for pr in report["overlap_pairs"][:15]:
            lines.append(f"- `{pr['a']}` ↔ `{pr['b']}` ({pr['kind']}, score {pr['score']}, shared: {', '.join(pr['shared_terms'][:4])})")

    by_quad = defaultdict(list)
    for sk in report["skills"]:
        by_quad[sk["quadrant"]].append(sk)

    for qkey, title in [
        ("clean", "Quadrant 1 — Clean Candidates"),
        ("dedupe", "Quadrant 2 — Dedupe Candidates (Unify to SSOT)"),
        ("upgrade", "Quadrant 3 — Upgrade Candidates (Frontier-Model Refactor)"),
    ]:
        items = by_quad[qkey]
        lines += ["", f"## {title} ({len(items)})"]
        if not items:
            lines.append("- None")
            continue
        lines.append("| Skill | Health | Calls | Lines | Desc | Scripts | Reason |")
        lines.append("|---|---|---:|---:|---:|---|---|")
        items_sorted = sorted(items, key=lambda x: (x["health_score"], -x["desc_chars"], x["name"]))
        for sk in items_sorted[:40]:
            lines.append(
                f"| `{sk['name']}` | {sk['health_score']}/{sk['grade']} | {sk['usage_calls']} | {sk['lines']} | "
                f"{sk['desc_chars']} | {'yes' if sk['has_scripts'] else 'no'} | {sk['reason']} |"
            )

    lines += [
        "",
        f"## Quadrant 4 — Keep ({len(by_quad['keep'])})",
        ", ".join(f"`{sk['name']}`" for sk in sorted(by_quad["keep"], key=lambda x: x["name"])) or "None",
    ]
    return "\n".join(lines) + "\n"


def _write_private_json(path: pathlib.Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(str(tmp), str(path))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only multi-root Agent Skill auditor.")
    parser.add_argument("--root", action="append", default=[], help="Explicit skill root directory (repeatable).")
    parser.add_argument("--days", type=int, default=30, help="Lookback window in days for usage logs (default: 30).")
    parser.add_argument("--grace-days", type=int, default=7, help="Grace window in days for newly installed skills.")
    parser.add_argument("--line-threshold", type=int, default=120, help="SKILL.md line threshold for upgrade flag.")
    parser.add_argument("--desc-threshold", type=int, default=220, help="Description char threshold for upgrade flag.")
    parser.add_argument("--smell-threshold", type=int, default=75, help="Health score below this flags upgrade.")
    parser.add_argument("--overlap-threshold", type=float, default=0.24, help="Semantic overlap cosine threshold.")
    parser.add_argument("--max-log-files", type=int, default=1000, help="Max session log files per client (0=unbounded).")
    parser.add_argument("--no-logs", action="store_true", help="Skip reading local session logs.")
    parser.add_argument("--json", dest="json_out", help="Write full JSON report to this path (0600).")
    args = parser.parse_args(argv)

    if args.root:
        roots = [(f"root-{i+1}", pathlib.Path(r).expanduser()) for i, r in enumerate(args.root)]
    else:
        roots = default_roots()

    report = run_audit(
        roots=roots,
        days=args.days,
        grace_days=args.grace_days,
        line_threshold=args.line_threshold,
        desc_threshold=args.desc_threshold,
        smell_threshold=args.smell_threshold,
        overlap_threshold=args.overlap_threshold,
        scan_logs=not args.no_logs,
        max_log_files=args.max_log_files,
    )

    if args.json_out:
        _write_private_json(pathlib.Path(args.json_out).expanduser(), report)

    md = render_markdown(report)
    try:
        sys.stdout.write(md)
    except UnicodeEncodeError:
        enc = sys.stdout.encoding or "ascii"
        sys.stdout.write(md.encode(enc, errors="replace").decode(enc, errors="replace"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
