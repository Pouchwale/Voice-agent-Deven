"""SUPER wave 3: session.py split into modules, behaviour identical.

session.py keeps CallSession's fields and its tuning constants; the understanding helpers live in session_words /
session_asks / session_plan / session_rules (step 1) and CallSession's methods in five mixins (step 2):
session_hearing, session_turns, session_reply, session_voice, session_life.

The trap this guards: a test replaces a name on the session module (monkeypatch.setattr(session_mod, "tts_rest", ...))
and the code under test must see the replacement. A method still in session.py reads session's globals, so it does.
A moved method sees it only if it reads the name through the session module (`_s.tts_rest`), and a helper module
can't (it is imported by session.py). So a mixin that reads such a name bare, or a helper that reads a replaced name
at all, would let a test pass against the real provider instead of its fake.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from app.services import session as session_mod

SERVICES = Path(session_mod.__file__).parent
TESTS = Path(__file__).parent
MIXINS = ("session_hearing", "session_turns", "session_reply", "session_voice", "session_life")
HELPERS = ("session_words", "session_asks", "session_plan", "session_rules")


def _replaced_in_tests() -> set[str]:
    names: set[str] = set()
    for f in TESTS.rglob("*.py"):
        text = f.read_text(encoding="utf-8", errors="ignore")
        names |= set(re.findall(r'setattr\(\s*session_mod\s*,\s*"([A-Za-z_]\w*)"', text))
        names |= set(re.findall(r'"app\.services\.session\.([A-Za-z_]\w*)"', text))
        if re.search(r'setattr\(\s*session_mod\s*,\s*[A-Za-z_]', text):  # a name from a variable, set in a loop
            names |= {n for n in re.findall(r'"([A-Za-z_]\w*)"', text) if hasattr(session_mod, n)}  # (test_dropped_line)
    return names - {"CallSession", "_Prefetch"}  # (patched on the class itself: seen through the MRO)


def _session_defines() -> set[str]:
    tree = ast.parse((SERVICES / "session.py").read_text(encoding="utf-8"))
    out: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            out |= {n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)}
    return out


def _heer_imports() -> set[str]:
    """Names session.py imports from Heer's own modules (`from .phone_line import GIVE_UP_SEC`); not module objects."""
    tree = ast.parse((SERVICES / "session.py").read_text(encoding="utf-8"))
    return {a.asname or a.name for n in tree.body if isinstance(n, ast.ImportFrom) and n.level and n.module
            for a in n.names}


def _bare_reads(module: str) -> set[str]:
    """Names the module's code reads bare. Annotations and the `if TYPE_CHECKING:` block are left out: they are never
    evaluated (`from __future__ import annotations`)."""
    tree = ast.parse((SERVICES / f"{module}.py").read_text(encoding="utf-8"))
    skip: set[int] = set()
    for n in ast.walk(tree):
        parts: list = []
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            a = n.args
            parts = [n.returns] + [x.annotation for x in [*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg] if x]
        elif isinstance(n, ast.AnnAssign):
            parts = [n.annotation]
        elif isinstance(n, ast.If) and isinstance(n.test, ast.Name) and n.test.id == "TYPE_CHECKING":
            parts = [n]
        for p in parts:
            if p is not None:
                skip |= {id(x) for x in ast.walk(p)}
    return {n.id for n in ast.walk(tree)
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and id(n) not in skip}


def test_the_replaced_names_are_found():
    replaced = _replaced_in_tests()
    assert {"tts_rest", "TTSStream", "RealtimeSTT", "stream_reply", "ANSWER_WAIT_SEC", "GIVE_UP_SEC"} <= replaced


def test_a_mixin_reads_session_names_through_the_session_module():
    must = _replaced_in_tests() | _session_defines() | _heer_imports()
    bare = {m: sorted(_bare_reads(m) & must) for m in MIXINS}
    assert not any(bare.values()), f"read these as _s.NAME (a test replaces them on the session module): {bare}"


def test_a_helper_module_reads_no_name_tests_replace_on_the_session_module():
    replaced = _replaced_in_tests()
    bare = {m: sorted(_bare_reads(m) & replaced) for m in HELPERS}
    assert not any(bare.values()), (f"{bare}: a test replaces these on the session module, which a helper module "
                                    "never sees; keep that code in session.py or a mixin, or patch where it is used")


def test_every_helper_name_is_still_on_the_session_module():
    """Other modules read helpers lazily as session.X under any alias (end_of_turn: `s._TRAILING_WORDS`)."""
    for m in HELPERS:
        tree = ast.parse((SERVICES / f"{m}.py").read_text(encoding="utf-8"))
        defined = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
        defined |= {x.id for n in tree.body if isinstance(n, (ast.Assign, ast.AnnAssign))
                    for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) for x in ast.walk(t)
                    if isinstance(x, ast.Name)}
        assert defined and not [n for n in defined if not hasattr(session_mod, n)], m


def test_every_mixin_name_through_the_session_module_exists():
    for m in MIXINS:
        tree = ast.parse((SERVICES / f"{m}.py").read_text(encoding="utf-8"))
        via = {n.attr for n in ast.walk(tree)
               if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "_s"}
        assert via and all(hasattr(session_mod, a) for a in via), (m, sorted(a for a in via if not hasattr(session_mod, a)))


def test_call_session_is_built_from_the_mixins_and_no_method_is_defined_twice():
    cs = session_mod.CallSession
    assert [c.__module__.rsplit(".", 1)[1] for c in cs.__mro__[1:-1]] == list(MIXINS)
    seen: dict[str, str] = {}
    for c in cs.__mro__[:-1]:
        for name, value in vars(c).items():
            if callable(value) or isinstance(value, (property, staticmethod, classmethod)):
                if name.startswith("__") and name != "__init__":
                    continue
                assert name not in seen, f"{name} is defined in both {seen[name]} and {c.__name__}"
                seen[name] = c.__name__
    assert seen["__init__"] == "CallSession" and seen["_respond"] == "ReplyMixin"
