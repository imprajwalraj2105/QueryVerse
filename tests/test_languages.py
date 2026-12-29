"""Every message must exist in Hindi and Kannada. These fail when a new one is added in English only."""
import ast
import json
import re
from html.parser import HTMLParser

import pytest

from app import generator, guard, importer, samples, sources
from app.config import ROOT
from tests.test_api import api, main  # noqa: F401  (api is a fixture)

STATIC = ROOT / "app" / "static"
TEXT = (STATIC / "words.js").read_text(encoding="utf-8")
WORDS = json.loads(TEXT[TEXT.index("{\n"):TEXT.rindex("}") + 1])
PATTERNS = [re.compile("(.+?)".join(re.escape(p) for p in re.split(r"\{\d\}", k)), re.S) for k in WORDS]


def known(message):
    return any(p.fullmatch(message) for p in PATTERNS)


def test_translations_are_complete():
    pairs = json.loads(TEXT[TEXT.index("{\n"):TEXT.rindex("}") + 1], object_pairs_hook=list)
    assert len(pairs) == len(WORDS), "a text is listed twice"
    for key, both in WORDS.items():
        assert len(both) == 2
        for text, script in zip(both, ("[\u0900-\u097f]", "[\u0c80-\u0cff]")):
            assert re.search(script, text), key
            assert sorted(re.findall(r"\{\d\}", key)) == sorted(re.findall(r"\{\d\}", text)), key


def test_page_text_is_translated():
    skip = {"QueryVerse", "English", "हिन्दी", "ಕನ್ನಡ"}

    class Page(HTMLParser):
        missing, person = [], 0

        def handle_starttag(self, tag, attrs):
            self.person += tag == "ol"
            for name, value in attrs:
                if name in ("placeholder", "aria-label") and value not in WORDS and value not in ("gsk_", "mongodb://localhost:27017"):
                    self.missing.append(value)

        def handle_endtag(self, tag):
            self.person -= tag == "ol"

        def handle_data(self, data):
            if data.strip() and not self.person and data.strip() not in WORDS and data.strip() not in skip:
                self.missing.append(data.strip())
    page = Page()
    page.feed((STATIC / "index.html").read_text(encoding="utf-8"))
    assert page.missing == []


def test_script_text_is_translated():
    script = (STATIC / "app.js").read_text(encoding="utf-8")
    keys = re.findall(r'\bT\("((?:[^"\\]|\\.)*)"', script)
    assert len(keys) > 60 and [k for k in keys if k not in WORDS] == []


def server_messages():
    """Each message the server can raise or warn with, with X1 where a value goes."""
    names = {"Blocked", "ConnectError", "ImportProblem", "HTTPException"}

    def texts(node):
        if isinstance(node, ast.IfExp):
            return texts(node.body) + texts(node.orelse)
        if isinstance(node, ast.JoinedStr):
            return ["".join(p.value if isinstance(p, ast.Constant) else "X1" for p in node.values)]
        return [node.value] if isinstance(node, ast.Constant) and isinstance(node.value, str) else []
    for file in (ROOT / "app").glob("*.py"):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call):
                called = getattr(node.func, "id", getattr(node.func, "attr", ""))
                warning = called == "append" and ast.unparse(node.func).endswith("warnings.append")
                if called in names or warning:
                    for arg in node.args:
                        yield from texts(arg)


def test_server_messages_are_translated():
    # Each of these holds a word chosen in code, so it's checked with the real words.
    messages = [m for m in server_messages() if m != "Linked rows in X1 will also be X1. They aren't in the count."]
    messages += [f"Linked rows in orders will also be {w}. They aren't in the count." for w in ("deleted", "unlinked")]
    messages += list(importer.WANTED.values())
    assert len(messages) > 70 and [m for m in messages if not known(m)] == []


def test_samples_are_translated():
    for id in ("demo_sql", "demo_mongo"):
        for question, _, explanation in samples.for_source(id):
            assert question in WORDS and explanation in WORDS


def test_ai_is_told_which_language(api, monkeypatch):
    seen = []

    def fake(source, question, key, failed=None, language="en"):
        seen.append(language)
        return {"query": None, "explanation": "", "clarification": "?"}
    monkeypatch.setattr(generator, "generate", fake)
    for language in ("hi", "kn"):
        api.post("/api/generate", json={"source": "s", "question": "ಎಷ್ಟು?", "language": language})
    assert seen == ["hi", "kn"]
    assert api.post("/api/generate", json={"source": "s", "question": "x", "language": "xx"}).status_code == 422
    prompt = generator.build_messages(main.CONN.sources["s"], "x", language="kn")[0]["content"]
    assert "clarification in Kannada" in prompt


@pytest.mark.parametrize("heading, name", [("पूरा नाम", "पूरा_नाम"), ("ಗ್ರಾಹಕರ ಹೆಸರು", "ಗ್ರಾಹಕರ_ಹೆಸರು"), ("Order Date", "order_date"), ("Pay (%)", "pay")])
def test_headings_keep_their_vowel_signs(heading, name):
    assert importer.clean(heading) == name


@pytest.mark.parametrize("dialect, q", [("sqlite", '"'), ("mysql", "`")])
def test_queries_work_with_hindi_and_kannada_names(dialect, q, tmp_path):
    query = f"SELECT {q}ಹೆಸರು{q} FROM {q}ग्राहक_सूची{q} WHERE {q}ಹೆಸರು{q} = 'ಆಶಾ'"
    v = guard.check_sql(query, dialect, ["ग्राहक_सूची"])
    if dialect == "sqlite":
        s = sources.SQLSource("t", "t", f"sqlite:///{(tmp_path / 't.sqlite').as_posix()}", "sqlite")
        sheet = {"name": "a", "columns": ["ಹೆಸರು"], "rows": [["ಆಶಾ"]], "numbers": [2]}
        importer.save(s, [(sheet, "ग्राहक_सूची", True)])
        assert s._read(v.query)[1] == [["ಆಶಾ"]]
