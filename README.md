# printables_matcher

Simple Python script to compare local 3D model files with Printables and estimate the likely source model + license.

It helps when you have local files and want to quickly check what license may apply.

## What it does

- scans files or whole directories (`stl`, `3mf`, `obj`, `glb`, `zip` by default)
- searches candidate models on Printables
- compares local filename/size with remote files
- assigns confidence (`HIGH`, `MEDIUM`, `LOW`, `NONE`)
- prints summary and can export to CSV/JSONL

## Install

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Usage

Single file:

```bash
python3 printables_matcher.py /path/to/model.stl
```

Whole folder:

```bash
python3 printables_matcher.py /path/to/models
```

Only high confidence matches:

```bash
python3 printables_matcher.py /path/to/models --high-only
```

Export report:

```bash
python3 printables_matcher.py /path/to/models --csv report.csv --jsonl report.jsonl
```

## Notes

- This is a best-effort matcher, not legal advice.
- Always verify the final license manually on the original model page.
