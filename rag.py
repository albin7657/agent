"""Simple, transparent TF-IDF RAG over RULES.md so the agent stays grounded.

Every answer about restaurant policy or table rules retrieves verbatim chunks
from RULES.md with explicit rule IDs and relevance scores. If no chunk meets
the minimum relevance threshold, the agent reports that the information is not
in RULES.md rather than guessing or hallucinating.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

RULES_PATH = Path(__file__).with_name("RULES.md")

STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "been", "being", "by", "can",
    "could", "do", "does", "for", "from", "get", "had", "has", "have", "how",
    "i", "if", "in", "into", "is", "it", "its", "may", "me", "more", "most",
    "must", "my", "no", "not", "of", "on", "one", "only", "or", "other",
    "our", "out", "so", "some", "such", "than", "that", "the", "their",
    "them", "then", "there", "these", "they", "this", "to", "too", "up",
    "us", "was", "we", "were", "what", "when", "where", "which", "who",
    "why", "will", "with", "would", "you", "your",
})

# Light domain synonym expansion so natural user phrasing matches RULES.md terms.
SYNONYMS: dict[str, list[str]] = {
    "people": ["party", "guests", "group", "seats"],
    "person": ["party", "guest", "seats"],
    "guests": ["party", "guest"],
    "guest": ["guests", "party"],
    "couple": ["2", "empty", "seats", "r5"],
    "large": ["larger", "8", "r1", "call"],
    "big": ["larger", "8", "smallest", "r5"],
    "hours": ["opening", "closing", "seating", "17:00", "22:00", "20:30", "r2"],
    "open": ["opening", "17:00", "r2"],
    "close": ["closing", "22:00", "20:30", "r2"],
    "closing": ["close", "22:00", "20:30", "r2"],
    "late": ["last", "seating", "20:30", "closing", "r2"],
    "duration": ["90", "minutes", "holds"],
    "long": ["90", "minutes", "holds"],
    "slot": ["15", "grid", "15-minute", "r3"],
    "times": ["start", "grid", "alternatives", "other", "r3", "r7"],
    "alternative": ["alternatives", "other", "90", "nearest", "r7"],
    "alternatives": ["alternative", "other", "90", "nearest", "r7"],
    "broken": ["blocked", "block", "re-seated", "r8"],
    "break": ["blocked", "block", "re-seated", "r8"],
    "private": ["blocked", "event", "r8"],
    "cancel": ["dropped", "needs_rebooking", "r9"],
    "drop": ["dropped", "needs_rebooking", "r9"],
    "dropped": ["silently", "needs_rebooking", "r9"],
    "waste": ["empty", "seats", "r5"],
    "spare": ["empty", "seats", "r5"],
    "empty": ["seats", "r5"],
    "smallest": ["tie", "lowest", "r6"],
    "tie": ["smallest", "lowest", "earlier", "r6", "r7"],
    "explain": ["trace", "explanation", "r10"],
    "why": ["trace", "explanation", "r10"],
    "tables": ["t1", "t2", "t3", "t4", "t5", "t6", "seats"],
    "capacity": ["seats", "t1", "t6", "party"],
    "rebook": ["re-seated", "needs_rebooking", "r5-relaxed", "r8", "r9"],
    "reseat": ["re-seated", "r5-relaxed", "r8"],
    "move": ["re-seated", "r5-relaxed", "r8"],
    "combine": ["combined", "combination", "adjacent", "pushed", "together", "r11"],
    "combined": ["combination", "adjacent", "pushed", "together", "r11"],
    "join": ["combined", "adjacent", "pushed", "together", "r11"],
    "merge": ["combined", "adjacent", "pushed", "together", "r11"],
    "push": ["pushed", "together", "adjacent", "r11"],
    "together": ["pushed", "adjacent", "combined", "r11"],
    "group": ["party", "combined", "r1", "r11"],
    "unblock": ["removed", "block", "retried", "r12"],
    "reopen": ["removed", "block", "retried", "r12"],
    "fixed": ["removed", "block", "retried", "r12"],
    "change": ["changing", "original", "r12"],
    "modify": ["changing", "original", "r12"],
}


@dataclass(frozen=True)
class RuleChunk:
    id: str
    section: str
    title: str
    text: str


@dataclass(frozen=True)
class RetrievedChunk:
    chunk: RuleChunk
    score: float
    matched_terms: list[str]

    def to_dict(self) -> dict:
        return {
            "id": self.chunk.id,
            "section": self.chunk.section,
            "title": self.chunk.title,
            "text": self.chunk.text,
            "score": round(self.score, 4),
            "matched_terms": self.matched_terms,
        }


def _tokenize(text: str, expand: bool = False) -> list[str]:
    raw_tokens = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)?|:\d{2}", text.lower())
    tokens: list[str] = []
    for tok in raw_tokens:
        if tok in STOPWORDS or len(tok) <= 1 and not tok.isdigit():
            continue
        tokens.append(tok)
        if expand and tok in SYNONYMS:
            tokens.extend(SYNONYMS[tok])
    return tokens


def load_rule_chunks(path: Path = RULES_PATH) -> list[RuleChunk]:
    """Parse RULES.md into discrete, citable chunks."""
    content = path.read_text(encoding="utf-8")
    chunks: list[RuleChunk] = []
    current_section = "Overview"
    restaurant_lines: list[str] = []

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if line.startswith("## "):
            if current_section == "The restaurant" and restaurant_lines:
                chunks.append(RuleChunk(
                    id="RESTAURANT",
                    section="The restaurant",
                    title="Tables & Booking Duration",
                    text=" ".join(restaurant_lines),
                ))
                restaurant_lines = []
            current_section = line[3:].strip()
            continue

        if current_section == "The restaurant" and line.startswith("- "):
            restaurant_lines.append(line[2:].strip())
            continue

        # Parse markdown table rows: | R1 | Rule text |
        if line.startswith("|") and not line.startswith("| Id") and not line.startswith("|---"):
            parts = [p.strip() for p in line.strip("|").split("|")]
            if len(parts) >= 2 and parts[0]:
                rule_id = parts[0]
                rule_text = parts[1].replace("**", "")
                chunks.append(RuleChunk(
                    id=rule_id,
                    section=current_section,
                    title=f"{rule_id} ({current_section})",
                    text=rule_text,
                ))

    if restaurant_lines:
        chunks.append(RuleChunk(
            id="RESTAURANT",
            section="The restaurant",
            title="Tables & Booking Duration",
            text=" ".join(restaurant_lines),
        ))

    return chunks


class SimpleRulesRAG:
    """TF-IDF retriever over RULES.md chunks with explicit relevance scores."""

    def __init__(self, rules_path: Path = RULES_PATH):
        self.rules_path = rules_path
        self.chunks: list[RuleChunk] = load_rule_chunks(rules_path)
        self._doc_tokens: list[list[str]] = [
            _tokenize(f"{c.id} {c.section} {c.title} {c.text}", expand=False)
            for c in self.chunks
        ]
        self._idf: dict[str, float] = {}
        self._doc_vecs: list[dict[str, float]] = []
        self._build_index()

    def _build_index(self) -> None:
        n_docs = len(self.chunks)
        df: dict[str, int] = {}
        for tokens in self._doc_tokens:
            for term in set(tokens):
                df[term] = df.get(term, 0) + 1

        self._idf = {
            term: math.log((n_docs + 1) / (freq + 1)) + 1.0
            for term, freq in df.items()
        }

        self._doc_vecs = []
        for tokens in self._doc_tokens:
            tf: dict[str, float] = {}
            for tok in tokens:
                tf[tok] = tf.get(tok, 0.0) + 1.0
            total = max(len(tokens), 1)
            vec = {tok: (count / total) * self._idf.get(tok, 1.0) for tok, count in tf.items()}
            norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
            self._doc_vecs.append({k: v / norm for k, v in vec.items()})

    def retrieve(self, query: str, top_k: int = 3, min_score: float = 0.08) -> list[RetrievedChunk]:
        """Return up to top_k chunks from RULES.md matching query."""
        q_tokens = _tokenize(query, expand=True)
        if not q_tokens:
            return []

        q_tf: dict[str, float] = {}
        for tok in q_tokens:
            q_tf[tok] = q_tf.get(tok, 0.0) + 1.0
        total = len(q_tokens)
        q_vec = {tok: (count / total) * self._idf.get(tok, 1.0) for tok, count in q_tf.items()}
        q_norm = math.sqrt(sum(v * v for v in q_vec.values())) or 1.0
        q_vec = {k: v / q_norm for k, v in q_vec.items()}

        explicit_ids = set(re.findall(r"\br\d+(?:-relaxed)?\b", query.lower()))

        results: list[RetrievedChunk] = []
        for chunk, d_vec in zip(self.chunks, self._doc_vecs):
            matched = sorted(set(q_vec) & set(d_vec))
            score = sum(q_vec[t] * d_vec[t] for t in matched)
            if chunk.id.lower() in explicit_ids:
                score += 0.75
                if chunk.id.lower() not in matched:
                    matched.append(chunk.id.lower())
            if score >= min_score:
                results.append(RetrievedChunk(chunk=chunk, score=score, matched_terms=matched))

        results.sort(key=lambda r: r.score, reverse=True)
        return results[:top_k]

    def get_by_ids(self, rule_ids: list[str]) -> list[RetrievedChunk]:
        """Fetch exact chunks cited by a Decision.trace for transparent grounding."""
        wanted = {rid.upper() for rid in rule_ids}
        found: list[RetrievedChunk] = []
        for chunk in self.chunks:
            if chunk.id.upper() in wanted:
                found.append(RetrievedChunk(chunk=chunk, score=1.0, matched_terms=[chunk.id]))
        return found
