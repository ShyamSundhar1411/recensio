"""Question words and list markers, removed from the query text channels score.

"can I fly a small drone at night" asks about "fly", "small", "drone" and
"night"; "can" and "I" only phrase it as a question, yet BM25 weights them
like any rare term, and "i" matches every "(i)" list marker in a regulation.

`QuestionWords()` is a query rewrite for `Pipeline(query_rewrite=...)` (the
rule optimizer and the presets use it). It drops question and pronoun words
and parenthesised list markers ("(a)", "(iv)", "(2)") from the query, keeps
everything else as written (codes such as "R7" or "8518.30" included), and
returns the query unchanged if nothing would be left. Channels that read
entities (exact, graph) still see the query as given. Note that it also
drops a standalone "I", so a query naming "Category I" loses the "I".
"""

import re
from dataclasses import dataclass

QUESTION_WORDS = frozenset(
    {
        *("can", "could", "may", "might", "must", "shall", "should", "will"),
        *("would", "do", "does", "did", "am", "have", "has", "had"),
        *("how", "what", "when", "where", "which", "who", "whom", "whose", "why"),
        *("i", "me", "my", "we", "us", "our", "you", "your"),
        *("there", "here", "so", "just", "about", "please", "tell"),
    }
)

LIST_MARKER = re.compile(r"\(\s*(?:[a-z]{1,2}|[ivxlcdm]{1,5}|\d{1,3})\s*\)", re.I)
_EDGE = "?!.,;:\"'()[]"


@dataclass(frozen=True)
class QuestionWords:
    words: frozenset[str] = QUESTION_WORDS
    list_markers: bool = True

    def __call__(self, query: str) -> str:
        text = LIST_MARKER.sub(" ", query) if self.list_markers else query
        kept = [w for w in text.split() if w.strip(_EDGE).casefold() not in self.words]
        out = " ".join(kept)
        return out if out.strip(_EDGE + " ") else query


__all__ = ["LIST_MARKER", "QUESTION_WORDS", "QuestionWords"]
