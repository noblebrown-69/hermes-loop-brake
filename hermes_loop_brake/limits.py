"""Pure per-turn limit logic (no Hermes imports): repeat stop + overall tool-call budget."""
from __future__ import annotations

import hashlib
import json
import re
import threading
from collections import Counter, OrderedDict
from typing import Any, Mapping

DEFAULTS: dict[str, Any] = {
    "max_calls_per_turn": 400,
    "repeat_limit": 5,
    "repeat_exempt": [],
    "use_core_halt": True,
    "log_retention_days": 30,
    "dashboard_all_profiles": False,
}
# The terminal-stop marker some Hermes builds honour: a tool result that carries it makes the core
# guardrail end the turn. Stock Hermes does not know it, so the plugin only appends it after
# capability.py has proven the running core halts on it (the literal is split so reading this
# file never trips a scanner for it). With no honouring core the plugin refuses calls instead.
STOP_MARKER = "[hermes:" "terminal-stop]"
TAG = "[loop-brake]"
# Pollers legitimately repeat identical calls (the same exemption Hermes' own stall guard uses).
_REPEATABLE = frozenset({"process_manage"})
_REPEATABLE_SUFFIXES = ("_get_result", "_poll")
# Volatile keys dropped before hashing (compared lowercased with _ and - removed).
_VOLATILE = frozenset({
    "timestamp", "ts", "time", "datetime", "now", "nonce", "requestid", "reqid", "traceid",
    "idempotencykey", "pagetoken", "nextpagetoken", "nexttoken", "continuationtoken", "cursor",
    "pagecursor", "nextcursor",
})
_VOLATILE_SUFFIXES = ("timestamp", "requestid", "pagetoken")
_ISO_TS = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?")
_WS = re.compile(r"\s+")
_INT_KEYS = ("max_calls_per_turn", "repeat_limit", "log_retention_days")
_BOOL_KEYS = ("use_core_halt", "dashboard_all_profiles")


def _volatile(key: Any) -> bool:
    k = re.sub(r"[_\-]", "", str(key).lower())
    return k in _VOLATILE or k.endswith(_VOLATILE_SUFFIXES)


def _epoch(v: Any) -> bool:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return False
    return 1.5e9 <= f <= 2.2e9 or 1.5e12 <= f <= 2.2e12



# Counter labels that do not change what a call does: "Batch 1", "batch_2", "attempt 3".
_COUNTER_LABEL = re.compile(
    r"(?i)\b(batch|attempt|attempts|iteration|iterations|iter|round|rounds|retry|retries)"
    r"(?:\s*[#:_-]\s*|\s+)\d+\b"
)
_COUNTER_JOINED = re.compile(
    r"(?i)\b(batch|attempt|iteration|iter|round|retry)[_-]\d+\b"
)
# Generated counter variables such as r1 / r13, and underscore counters such as result_2.
# Only outside quoted strings, so file paths and search queries keep their numbers.
_SHORT_SUFFIX = re.compile(r"(?<![/\\.~-])\b([A-Za-z_]{1,2})\d+\b(?!\\)(?!\\.[A-Za-z0-9]+(?!\\s*\\()))")
_UNDERSCORE_SUFFIX = re.compile(r"(?<![/\\.~-])\b([A-Za-z_][A-Za-z0-9_]*_)\d+\b(?!\\)(?!\\.[A-Za-z0-9]+(?!\\s*\\()))")
_WORD_SUFFIX = re.compile(
    r"(?i)(?<![/\\.~-])\b(batch|attempt|result|results|item|items|tmp|temp|counter|idx)\d+\b(?!\\)(?!\\.[A-Za-z0-9]+(?!\\s*\\()))"
)
# Comment-style counters ("#1" vs "#2"), outside quoted strings only.
_HASH_COUNTER = re.compile(r"(?m)^[ \t]*#\d+\b")
# Short names that end in a digit but are not counters.
_KEEP_SUFFIX = frozenset({"md4", "md5", "sha1", "utf8", "mp3", "mp4"})


def _blank_labels(s: str) -> str:
    s = _COUNTER_JOINED.sub(lambda m: m.group(1) + "_<n>", s)
    return _COUNTER_LABEL.sub(lambda m: m.group(1) + " <n>", s)


def _blank_unquoted_counters(s: str) -> str:
    def short(m: re.Match[str]) -> str:
        return m.group(0) if m.group(0).lower() in _KEEP_SUFFIX else m.group(1) + "<n>"

    s = _UNDERSCORE_SUFFIX.sub(lambda m: m.group(1) + "<n>", s)
    s = _WORD_SUFFIX.sub(lambda m: m.group(1) + "<n>", s)
    s = _SHORT_SUFFIX.sub(short, s)
    return _HASH_COUNTER.sub("#<n>", s)


def _split_quoted(s: str) -> list[tuple[bool, str]]:
    """Split source-like text into (quoted, chunk) pieces. Quotes stay with the quoted chunk."""
    parts: list[tuple[bool, str]] = []
    buf: list[str] = []
    i, n = 0, len(s)
    quote: str | None = None
    while i < n:
        ch = s[i]
        if quote is None:
            if ch == "'" or ch == '"':
                if buf:
                    parts.append((False, "".join(buf)))
                    buf = []
                if s.startswith(ch * 3, i):
                    quote = ch * 3
                    buf.append(s[i:i + 3])
                    i += 3
                else:
                    quote = ch
                    buf.append(ch)
                    i += 1
                continue
            buf.append(ch)
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            buf.append(ch)
            buf.append(s[i + 1])
            i += 2
            continue
        if s.startswith(quote, i):
            buf.append(quote)
            i += len(quote)
            parts.append((True, "".join(buf)))
            buf = []
            quote = None
            continue
        buf.append(ch)
        i += 1
    if buf:
        parts.append((quote is not None, "".join(buf)))
    return parts


def _normalize_counters(s: str) -> str:
    """Treat batch numbers and trivial counter suffixes as the same call.

    Labeled counters are blanked everywhere, including inside strings ("Batch 1").
    Variable suffixes (r1, batch_2) and comment counters (#1) are blanked only
    outside quotes, so different queries, paths, and read offsets stay distinct.
    Bare numbers (offsets, limits, years) are never blanked.
    """
    out: list[str] = []
    for quoted, chunk in _split_quoted(s):
        chunk = _blank_labels(chunk)
        if not quoted:
            chunk = _blank_unquoted_counters(chunk)
        out.append(chunk)
    return "".join(out)


def normalize(value: Any) -> Any:
    """Sorted-key friendly copy: strings trimmed + whitespace collapsed, timestamps blanked,
    request ids / page tokens / timestamp keys dropped, batch/counter suffixes blanked."""
    if isinstance(value, Mapping):
        return {str(k): normalize(v) for k, v in value.items() if not _volatile(k)}
    if isinstance(value, (list, tuple)):
        return [normalize(v) for v in value]
    if isinstance(value, str):
        s = _normalize_counters(value)
        s = _WS.sub(" ", s).strip()
        return "<ts>" if _epoch(s) and s.replace(".", "").isdigit() else _ISO_TS.sub("<ts>", s)
    if isinstance(value, (int, float)) and not isinstance(value, bool) and _epoch(value):
        return "<ts>"
    return value


def signature(tool: str, args: Any) -> str:
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            pass
    blob = json.dumps(normalize(args if args is not None else {}), sort_keys=True,
                      separators=(",", ":"), ensure_ascii=False, default=str)
    return f"{tool}:{hashlib.sha256(blob.encode()).hexdigest()[:16]}"


def merged(settings: Mapping[str, Any] | None) -> dict[str, Any]:
    out = dict(DEFAULTS)
    out["repeat_exempt"] = list(DEFAULTS["repeat_exempt"])
    for k, v in (settings or {}).items():
        if k in _INT_KEYS:
            try:
                out[k] = max(0, int(v))
            except (TypeError, ValueError):
                pass
        elif k == "repeat_exempt" and isinstance(v, (list, tuple)):
            out[k] = [str(x) for x in v]
        elif k in _BOOL_KEYS and isinstance(v, bool):
            out[k] = v
    return out


class _Turn:
    __slots__ = ("total", "counts", "tools", "tripped", "kind", "marks", "warns", "refused")

    def __init__(self) -> None:
        self.total = 0
        self.counts: dict[str, int] = {}   # signature -> identical calls since a DIFFERENT call succeeded
        self.tools: Counter = Counter()     # tool -> calls this turn ("what it tried")
        self.tripped: str | None = None
        self.kind: str | None = None        # "repeat" | "budget"
        self.marks: dict[str, str] = {}     # call key -> stop reason (appended to that call's result)
        self.warns: dict[str, str] = {}
        self.refused = 0                    # calls refused after the trip


class Limiter:
    """Per-turn state keyed by Hermes' turn_id; thread-safe (concurrent tool batches)."""

    def __init__(self, keep_turns: int = 256) -> None:
        self._turns: OrderedDict[str, _Turn] = OrderedDict()
        self._keep = keep_turns
        self._lock = threading.Lock()

    def _turn(self, key: str) -> _Turn:
        t = self._turns.get(key)
        if t is None:
            t = self._turns[key] = _Turn()
            while len(self._turns) > self._keep:
                self._turns.popitem(last=False)
        else:
            self._turns.move_to_end(key)
        return t

    @staticmethod
    def _tried(t: _Turn) -> str:
        return ", ".join(f"{n} x{c}" for n, c in t.tools.most_common(4)) or "no tools"

    def before(self, turn: str, call: str, tool: str, args: Any, cfg: Mapping[str, Any]) -> str | None:
        """Return a refusal message (the call does not run) or None (run it)."""
        sig = signature(tool, args)
        with self._lock:
            t = self._turn(turn)
            if t.tripped:
                t.refused += 1
                return self._refuse(t)
            t.total += 1
            t.tools[tool] += 1
            budget, limit = cfg["max_calls_per_turn"], cfg["repeat_limit"]
            if budget and t.total >= budget:
                t.tripped, t.kind = f"the per-turn tool budget ({budget} calls) is used up.", "budget"
                t.marks[call or sig] = t.tripped
                return None if t.total == budget else self._refuse(t)
            exempt = tool in _REPEATABLE or tool.endswith(_REPEATABLE_SUFFIXES) or tool in cfg["repeat_exempt"]
            if limit and not exempt:
                n = t.counts[sig] = t.counts.get(sig, 0) + 1
                if n >= limit:
                    t.tripped, t.kind = f"{tool} was called {n} times in a row with the same arguments.", "repeat"
                    t.marks[call or sig] = t.tripped
                elif n == limit - 1:
                    t.warns[call or sig] = (f"{TAG} This is identical call {n} to {tool}. One more identical call "
                                            "ends this turn: change approach, or answer from what you have.")
            return None

    def _refuse(self, t: _Turn) -> str:
        return (f"{TAG} Not run: {t.tripped} Tools are off for the rest of this turn. Do not call any tool. "
                f"End the turn with a short report: what broke, what you tried ({self._tried(t)}).")

    def after(self, turn: str, call: str, tool: str, args: Any, failed: bool,
              marker: str | None = None) -> str | None:
        """Record the outcome; return text to append to the result (stop report request / warning) or None.

        ``marker`` is the core's terminal-stop marker when the running Hermes honours one (see
        capability.py); with None the stop note is plain text and the refusals do the stopping.
        """
        sig = signature(tool, args)
        with self._lock:
            t = self._turn(turn)
            if not failed:  # a successful call resets every OTHER signature's streak
                t.counts = {sig: t.counts[sig]} if sig in t.counts else {}
            reason = t.marks.pop(call or sig, None)
            if reason:
                lead = f"{marker} " if marker else ""
                return (f"\n\n{lead}{TAG} STOP: {reason} Tools are off for the rest of this turn. "
                        f"Do not call any tool. End the turn now with a short report for the user: what broke "
                        f"({reason}), what you tried ({self._tried(t)}), and what you need next.")
            warn = t.warns.pop(call or sig, None)
            return f"\n\n{warn}" if warn else None

    def tripped(self, turn: str) -> str | None:
        with self._lock:
            t = self._turns.get(turn)
            return t.tripped if t else None

    def kind(self, turn: str) -> str | None:
        with self._lock:
            t = self._turns.get(turn)
            return t.kind if t else None

    def refused(self, turn: str) -> int:
        with self._lock:
            t = self._turns.get(turn)
            return t.refused if t else 0
