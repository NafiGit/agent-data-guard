# agent-data-guard

## The problem

You ask an AI agent to clean, convert or relabel a training set. It reports success. It also
dropped a field from some rows, blanked a label, or lost a row, and said nothing. The file
still parses, training still starts, and you find out much later, if at all.

`agent-data-guard` compares the dataset **before** the agent touched it with the dataset
**after**, so you can stop the run before training. Keep the BEFORE copy somewhere the agent
cannot write to; a baseline the agent can edit proves nothing.

## What it checks

Rows are matched by an id field, so row order and key order do not matter.

| Check | Meaning |
|---|---|
| Rows added / removed | an id appears or disappears |
| Fields removed | a row lost a key |
| Fields emptied | non-empty became `null`, `""`, whitespace, `[]` or `{}` |
| Fields changed | any other value change, including type (`1` to `"1"`) and number text (`1` to `1.0`) |
| Fields added | a row gained a key |
| SHA-256 | fingerprint of each file's exact bytes |

Unsafe input is an error, not a pass: malformed JSON, duplicate ids, duplicate keys inside an
object, `NaN`/`Infinity`, missing ids, an empty BEFORE file, or a `--fail-on` name that no
BEFORE row has.

## CLI

Python 3 standard library only.

```sh
python3 guard.py BEFORE.jsonl AFTER.jsonl [--id-field id] [--fail-on FIELD]
python3 guard.py examples/before.jsonl examples/after.jsonl --fail-on sequence
```

`--fail-on` marks removal or emptying of that field with a `FAIL` line; repeat it for several
fields. It only highlights: **any** difference exits 1, protected or not. A wholly removed row is
listed under "Rows removed", not as a `FAIL` line.

| Exit code | Meaning |
|---|---|
| 0 | no checked differences |
| 1 | differences found |
| 2 | usage or file error, nothing was verified |

Gate a training run on it (`train.py` stands for your own script):

```sh
python3 guard.py baseline.jsonl data.jsonl && python3 train.py
```

## Browser

Open `index.html` in a browser, paste BEFORE and AFTER, and press **Run check**. It applies the
same comparison rules; the page makes no network requests. Its SHA-256 covers the text in the
box, which can differ from a file's hash if pasting changed line endings, a BOM or the final
newline. For files you care about, use the CLI.

## Tests

```sh
python3 -m unittest -v
```

If `node` is installed, the tests also check that the page's comparison logic gives the same
verdict and counts as the CLI on a set of cases. They do not test the page's layout or buttons.

## Demo data

`examples/before.jsonl` and `examples/after.jsonl` (also prefilled in the page) are **synthetic
demo data**: made-up protein-mutation-like rows with no biological meaning. The AFTER file has
`sequence` removed from two rows, one `label` emptied and one row missing.

## Limits

- JSONL only, and every row needs a unique id (string or number) in the id field.
- Field checks are top-level. A change inside a nested object or list is reported as that field
  changing.
- A renamed field shows as one removed plus one added.
- Both files are loaded into memory.
- It reports what differs, not whether the change was intended. Review the report.

## Screenshots

![agent-data-guard browser check failing on synthetic demo data, with sequence removed from two rows](docs/demo-check-fail.png)

The check above uses synthetic demo data only. It flags the removed `sequence` field, an emptied label, and a missing row.

![agent-data-guard loaded with synthetic demo data before running the check](docs/demo-loaded.png)
