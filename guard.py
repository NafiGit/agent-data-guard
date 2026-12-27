#!/usr/bin/env python3
"""agent-data-guard: catch silent edits to a JSONL dataset before training.

Exit codes: 0 no checked differences, 1 differences found, 2 usage/file error.
"""
import argparse
import hashlib
import json
import sys


class GuardError(Exception):
    """Input that cannot be checked safely."""


class Number(str):
    """A JSON number kept as its source text, so no precision is ever lost."""


def q(text):
    """Quote an untrusted name so it cannot forge report lines."""
    return json.dumps(str(text))


def canon(value):
    """Type-strict canonical form: key order is ignored, 1 != 1.0 != true != "1"."""
    if isinstance(value, Number):
        return str(value)
    if isinstance(value, dict):
        return "{%s}" % ",".join("%s:%s" % (q(k), canon(value[k])) for k in sorted(value))
    if isinstance(value, list):
        return "[%s]" % ",".join(map(canon, value))
    return json.dumps(value)


def is_empty(value):
    if isinstance(value, Number):
        return False
    if isinstance(value, str):
        return not value.strip(" \t\r\n")
    return value is None or value == [] or value == {}


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise GuardError("duplicate key %s in one object" % q(key))
        obj[key] = value
    return obj


def _reject_constant(name):
    raise GuardError("%s is not valid JSON" % name)


def load(path, id_field):
    """Return (rows keyed by canonical id, sha256 hex of the raw bytes)."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except OSError as exc:
        raise GuardError("cannot read %s: %s" % (path, exc.strerror))
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise GuardError("%s: not valid UTF-8 (byte %d)" % (path, exc.start))

    rows, lines = {}, {}
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip(" \t\r"):
            continue
        where = "%s line %d" % (path, number)
        try:
            row = json.loads(line, parse_int=Number, parse_float=Number,
                             parse_constant=_reject_constant,
                             object_pairs_hook=_unique_object)
            if not isinstance(row, dict):
                raise GuardError("row is not a JSON object")
            if id_field not in row:
                raise GuardError("missing id field %s" % q(id_field))
            row_id = row[id_field]
            if not isinstance(row_id, str) or is_empty(row_id):
                raise GuardError("id must be a non-empty string or a number")
            key = canon(row_id)
            if key in rows:
                raise GuardError("duplicate id %s (first seen on line %d)" % (key, lines[key]))
            canon(row)  # surface excessive nesting here, with a line number
        except json.JSONDecodeError as exc:
            raise GuardError("%s: malformed JSON: %s (column %d)" % (where, exc.msg, exc.colno))
        except RecursionError:
            raise GuardError("%s: JSON is nested too deeply" % where)
        except GuardError as exc:
            raise GuardError("%s: %s" % (where, exc))
        rows[key], lines[key] = row, number
    return rows, hashlib.sha256(raw).hexdigest()


def compare(before, after):
    result = {
        "rows_added": [k for k in after if k not in before],
        "rows_removed": [k for k in before if k not in after],
        "removed": [], "emptied": [], "changed": [], "added": [],
    }
    for key, old in before.items():
        if key not in after:
            continue
        new = after[key]
        for field, value in old.items():
            if field not in new:
                result["removed"].append((key, field, value, None))
            elif canon(value) != canon(new[field]):
                kind = "emptied" if is_empty(new[field]) and not is_empty(value) else "changed"
                result[kind].append((key, field, value, new[field]))
        result["added"].extend((key, f, None, new[f]) for f in new if f not in old)
    return result


def short(value, limit=60):
    text = canon(value)
    return text if len(text) <= limit else "%s... (%d chars)" % (text[:limit], len(text))


def report(result, fail_on, color):
    out = []
    fail = "\033[1;31mFAIL\033[0m" if color else "FAIL"

    for title, name in (("Rows added", "rows_added"), ("Rows removed", "rows_removed")):
        out.append("\n%s: %d" % (title, len(result[name])))
        out.extend("       id=%s" % key for key in result[name])

    for title, kind in (("Fields removed", "removed"), ("Fields emptied", "emptied"),
                        ("Fields changed", "changed"), ("Fields added", "added")):
        out.append("\n%s: %d" % (title, len(result[kind])))
        for key, field, old, new in result[kind]:
            flagged = kind in ("removed", "emptied") and field in fail_on
            line = "  %s id=%s field=%s" % (fail if flagged else "    ", key, q(field))
            if kind == "removed":
                line += " was %s" % short(old)
            elif kind == "added":
                line += " now %s" % short(new)
            else:
                line += " %s -> %s" % (short(old), short(new))
            out.append(line)
    return "\n".join(out)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="guard.py", description="Catch silent dataset edits before training.",
        epilog="Exit codes: 0 no differences, 1 differences found, 2 usage/file error.")
    parser.add_argument("before", help="trusted JSONL file")
    parser.add_argument("after", help="JSONL file to check")
    parser.add_argument("--id-field", default="id", help="field that identifies a row (default: id)")
    parser.add_argument("--fail-on", action="append", default=[], metavar="FIELD",
                        help="highlight removal/emptying of FIELD as FAIL (repeatable)")
    args = parser.parse_args(argv)  # exits 2 on usage errors

    try:
        before, before_hash = load(args.before, args.id_field)
        after, after_hash = load(args.after, args.id_field)
        if not before:
            raise GuardError("%s has no rows; nothing to guard" % args.before)
        for field in args.fail_on:
            if not any(field in row for row in before.values()):
                raise GuardError("--fail-on %s: no BEFORE row has that field (typo?)" % q(field))
    except GuardError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2

    result = compare(before, after)
    print("agent-data-guard")
    print("BEFORE %d rows  sha256 %s  %s" % (len(before), before_hash, args.before))
    print("AFTER  %d rows  sha256 %s  %s" % (len(after), after_hash, args.after))
    print(report(result, set(args.fail_on), sys.stdout.isatty()))

    if any(result.values()):
        note = "differences found"
        if args.fail_on:
            flagged = sum(field in args.fail_on for kind in ("removed", "emptied")
                          for _, field, _, _ in result[kind])
            note += "; %d protected-field FAIL line(s)" % flagged
        print("\nVERDICT: FAIL (%s)" % note)
        return 1
    if before_hash != after_hash:
        print("\nNote: file bytes differ (row order, key order or formatting only).")
    print("\nVERDICT: PASS (no checked differences)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
