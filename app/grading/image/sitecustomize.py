"""Skip traceback formatting for simple failures when only the last line is retained."""

import sys


def _last_line(kind, error, trace):
    # CPython supplies hints, notes and special formatting for other errors.
    if (kind in (IndexError, ZeroDivisionError, ValueError, TypeError, KeyError)
            and not getattr(error, "__notes__", None)
            and len(error.args) == 1 and type(error.args[0]) is str and error.args[0]):
        print(f"{kind.__name__}: {error}", file=sys.stderr)
    else:
        sys.__excepthook__(kind, error, trace)


if sys.argv[0] == "-c":
    sys.excepthook = _last_line
