"""Prepare synthetic answers for grading without running the submitted Python."""

import ast
from dataclasses import dataclass
import io
import re
import tokenize


@dataclass(frozen=True)
class PreprocessedAnswer:
    original_code: str
    cleaned_code: str | None
    # Locations refer to the original submission, starting at line 1.
    forbidden_calls: tuple[tuple[str, int], ...]
    privacy_flags: tuple[str, ...]
    syntax_error_line: int | None


_PRIVACY_PATTERNS = {
    "email": re.compile(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}"),
    "mobile_phone": re.compile(r"(?<!\d)01[016789][ .-]?\d{3,4}[ .-]?\d{4}(?!\d)"),
    "student_id": re.compile(r"학번\s*[:：]?\s*\d{4,12}(?!\d)"),
    "labeled_name": re.compile(r"(?:성명|이름)\s*[:：]\s*[가-힣]{2,5}"),
}


def preprocess(task_id: str, code: str, explanation: str) -> PreprocessedAnswer:
    """Flag common identifying patterns for human review, without retaining matches."""
    flags = tuple(key for key, pattern in _PRIVACY_PATTERNS.items() if pattern.search(explanation))
    source = code.replace("\r\n", "\n").replace("\r", "\n")
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError) as error:
        return PreprocessedAnswer(code, None, (), flags, getattr(error, "lineno", None) or 1)

    calls = []
    if task_id == "T3":
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Name) and func.id in {"max", "index"}:
                    calls.append((func.id, node.lineno))
                elif isinstance(func, ast.Attribute) and func.attr == "index":
                    calls.append(("index", node.lineno))
                elif (isinstance(func, ast.Attribute) and func.attr == "max"
                      and isinstance(func.value, ast.Name) and func.value.id == "builtins"):
                    calls.append(("max", node.lineno))

    cleaned = _without_annotations(source, tree)
    return PreprocessedAnswer(code, cleaned, tuple(sorted(calls, key=lambda hit: hit[1])), flags, None)


def _without_annotations(source: str, tree: ast.Module) -> str:
    lines = source.split("\n")
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line) + 1)

    def ast_offset(line: int, byte_column: int) -> int:
        # tokenize counts characters, but AST columns are UTF-8 byte offsets.
        prefix = lines[line - 1].encode("utf-8")[:byte_column]
        return starts[line - 1] + len(prefix.decode("utf-8"))

    edits = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            line, col = token.start
            edits.append((starts[line - 1] + col, starts[line - 1] + token.end[1], ""))

    for scope in ast.walk(tree):
        if not isinstance(scope, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if ast.get_docstring(scope, clean=False) is None:
            continue
        doc = scope.body[0]
        start = ast_offset(doc.lineno, doc.col_offset)
        end = ast_offset(doc.end_lineno, doc.end_col_offset)
        if isinstance(scope, ast.Module):
            # Also remove the separator if the next module statement shares this line.
            separator = re.match(r"[ \t]*;[ \t]*", source[end:])
            if separator:
                end += separator.end()
            replacement = ""
        else:
            # Keep even a one-line suite containing only a docstring syntactically valid.
            replacement = "pass"
        edits.append((start, end, replacement))

    # A comment inside a parenthesized docstring belongs to the enclosing edit.
    chunks = []
    cursor = 0
    for start, end, replacement in sorted(edits):
        if start >= cursor:
            chunks.extend((source[cursor:start], replacement))
            cursor = end
    chunks.append(source[cursor:])
    return "".join(chunks)
