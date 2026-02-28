#!/usr/bin/env python3
import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
from pathlib import Path

import requests

UA = {"User-Agent": "Mozilla/5.0"}
GQL_URL = "https://api.printables.com/graphql/"
SEARCH_URL = "https://www.printables.com/search/models?q="

Q_PRINT_PROFILE = """
query PrintProfile($id: ID!) {
  print(id: $id) {
    id
    slug
    name
    datePublished
    firstPublish
    filesCount
    description
    license {
      id
      name
      disallowRemixing
    }
    stls {
      id
      name
      created
      fileSize
    }
  }
}
"""

Q_QUICK_SEARCH = """
query QuickSearchPrints($query: String!) {
  quickSearchPrints(query: $query) {
    totalCount
    items {
      id
      slug
      name
    }
  }
}
"""


def norm_name(s: str) -> str:
    s = s.lower().strip()
    s = re.sub(r"\.[a-z0-9]{1,5}$", "", s)
    s = s.replace("_", " ").replace("-", " ")
    s = re.sub(r"\s+", " ", s)
    return s


def token_set(s: str):
    return set(re.findall(r"[a-z0-9]+", norm_name(s)))


def jacc(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def parse_search_items(html: str):
    scripts = re.findall(r'<script[^>]+type="application/json"[^>]*>(.*?)</script>', html, flags=re.S)
    for s in scripts:
        try:
            o = json.loads(s)
            body = o.get("body")
            if not isinstance(body, str):
                continue
            j = json.loads(body)
        except Exception:
            continue
        result = (j.get("data") or {}).get("result") or {}
        if isinstance(result, dict) and isinstance(result.get("items"), list):
            return result.get("items", [])
    return []


def search_candidates(query: str, timeout=20):
    items = quick_search_candidates(query, timeout=timeout)
    if not items:
        url = SEARCH_URL + urllib.parse.quote(query)
        r = requests.get(url, headers=UA, timeout=timeout)
        r.raise_for_status()
        items = parse_search_items(r.text)
    out = []
    for it in items:
        mid = str(it.get("id") or "")
        slug = it.get("slug") or ""
        name = it.get("name") or ""
        if mid:
            out.append((mid, slug, name))
    return out


def quick_search_candidates(query: str, timeout=20):
    payload = {
        "operationName": "QuickSearchPrints",
        "query": Q_QUICK_SEARCH,
        "variables": {"query": query},
    }
    r = requests.post(GQL_URL, headers={**UA, "Content-Type": "application/json"}, json=payload, timeout=timeout)
    r.raise_for_status()
    j = r.json()
    if j.get("errors"):
        return []
    items = ((j.get("data") or {}).get("quickSearchPrints") or {}).get("items") or []
    return [it for it in items if isinstance(it, dict)]


def gql_print(mid: str, timeout=20):
    payload = {
        "operationName": "PrintProfile",
        "query": Q_PRINT_PROFILE,
        "variables": {"id": str(mid)},
    }
    r = requests.post(GQL_URL, headers={**UA, "Content-Type": "application/json"}, json=payload, timeout=timeout)
    r.raise_for_status()
    j = r.json()
    if j.get("errors"):
        return None
    return (j.get("data") or {}).get("print")


def extract_dependencies(description_html: str):
    if not description_html:
        return []
    urls = sorted(set(re.findall(r"https?://[^\s\"'<>]+", description_html)))
    keep = []
    for u in urls:
        if any(k in u.lower() for k in ["thingiverse.com", "makerworld.com", "printables.com", "cults3d.com", "thangs.com", "github.com"]):
            keep.append(u)
    return keep


def md5sum(path: Path):
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def classify(local_name, local_size, remote_name, remote_size, title):
    ln = norm_name(local_name)
    rn = norm_name(remote_name)
    exact_name = ln == rn
    exact_size = int(local_size) == int(remote_size or -1)

    t_local = token_set(local_name)
    t_remote = token_set(remote_name)
    t_title = token_set(title or "")
    sim_remote = jacc(t_local, t_remote)
    sim_title = jacc(t_local, t_title)

    if exact_name and exact_size:
        return "HIGH", sim_remote, sim_title
    if exact_name and not exact_size:
        return "MEDIUM", sim_remote, sim_title
    if exact_size and (sim_remote >= 0.8 or sim_title >= 0.8):
        return "MEDIUM", sim_remote, sim_title
    if sim_remote >= 0.7 or sim_title >= 0.7:
        return "LOW", sim_remote, sim_title
    return "NONE", sim_remote, sim_title


def candidate_queries(stem: str):
    q = []
    base = stem.strip()
    if base:
        q.append(base)
    q2 = re.sub(r"[_\-]+", " ", base).strip()
    if q2 and q2 not in q:
        q.append(q2)
    words = re.findall(r"[A-Za-z0-9]+", q2)
    if len(words) > 3:
        q3 = " ".join(words[:4])
        if q3 not in q:
            q.append(q3)
    if len(words) > 2:
        q4 = " ".join(words[:-1]).strip()
        if q4 and q4 not in q:
            q.append(q4)
    if len(words) > 3:
        q5 = " ".join(words[:-2]).strip()
        if q5 and q5 not in q:
            q.append(q5)
    return q[:5]


def find_best_for_file(path: Path):
    local_name = path.name
    local_size = path.stat().st_size
    stem = path.stem

    seen = set()
    all_candidates = []
    for q in candidate_queries(stem):
        try:
            items = search_candidates(q)
        except Exception:
            continue
        for mid, slug, name in items:
            if mid in seen:
                continue
            seen.add(mid)
            all_candidates.append((mid, slug, name, q))
        if len(all_candidates) >= 25:
            break

    best = None
    for mid, slug, name, q in all_candidates:
        p = gql_print(mid)
        if not p:
            continue
        stls = p.get("stls") or []

        # try every remote file row
        for rf in stls:
            rname = rf.get("name") or ""
            rsize = rf.get("fileSize") or 0
            conf, s_remote, s_title = classify(local_name, local_size, rname, rsize, p.get("name") or "")
            if conf == "NONE":
                continue

            score = {"HIGH": 300, "MEDIUM": 200, "LOW": 100}[conf]
            score += int(s_remote * 100)
            score += int(s_title * 80)
            if int(local_size) == int(rsize or -1):
                score += 50
            cand = {
                "confidence": conf,
                "score": score,
                "query": q,
                "model_id": str(p.get("id") or mid),
                "model_slug": p.get("slug") or slug,
                "model_name": p.get("name") or name,
                "date_published": p.get("datePublished") or p.get("firstPublish") or "",
                "license_id": str((p.get("license") or {}).get("id") or ""),
                "license_name": (p.get("license") or {}).get("name") or "",
                "license_disallow_remixing": (p.get("license") or {}).get("disallowRemixing"),
                "remote_file_name": rname,
                "remote_file_size": int(rsize or 0),
                "sim_remote": round(s_remote, 3),
                "sim_title": round(s_title, 3),
                "dependencies": extract_dependencies(p.get("description") or ""),
            }
            if best is None or cand["score"] > best["score"]:
                best = cand

    return best


def main():
    ap = argparse.ArgumentParser(description="Low-noise Printables matcher for local 3D files")
    ap.add_argument("paths", nargs="+", help="Files or directories")
    ap.add_argument("--ext", default="stl,3mf,obj,glb,zip", help="Comma-separated extensions")
    ap.add_argument("--high-only", action="store_true", help="Show only HIGH confidence")
    ap.add_argument("--quiet", action="store_true", help="No per-file progress, only summary/results")
    ap.add_argument("--csv", help="Write CSV output")
    ap.add_argument("--jsonl", help="Write JSONL output")
    args = ap.parse_args()

    exts = {e.strip().lower().lstrip(".") for e in args.ext.split(",") if e.strip()}

    files = []
    for p in args.paths:
        x = Path(p)
        if x.is_file():
            files.append(x)
        elif x.is_dir():
            for f in x.rglob("*"):
                if f.is_file() and f.suffix.lower().lstrip(".") in exts:
                    files.append(f)

    files = sorted(set(files))
    if not files:
        print("No files found", file=sys.stderr)
        return 2

    results = []
    for i, f in enumerate(files, 1):
        try:
            m = find_best_for_file(f)
            row = {
                "path": str(f),
                "file_name": f.name,
                "file_size": f.stat().st_size,
                "md5": md5sum(f),
                "matched": bool(m),
                "checked_at": dt.datetime.now().isoformat(timespec="seconds"),
            }
            if m:
                row.update(m)
            results.append(row)
            if not args.quiet:
                conf = row.get("confidence", "NONE")
                print(f"[{i}/{len(files)}] {f.name} -> {conf}{' model='+row.get('model_slug','') if m else ''}")
        except Exception as e:
            results.append({
                "path": str(f),
                "file_name": f.name,
                "file_size": f.stat().st_size,
                "matched": False,
                "error": str(e),
                "checked_at": dt.datetime.now().isoformat(timespec="seconds"),
            })
            if not args.quiet:
                print(f"[{i}/{len(files)}] {f.name} -> ERROR {e}")

    shown = results
    if args.high_only:
        shown = [r for r in results if r.get("confidence") == "HIGH"]

    print("\n=== SUMMARY ===")
    by = {"HIGH": 0, "MEDIUM": 0, "LOW": 0, "NONE": 0}
    for r in results:
        by[r.get("confidence", "NONE")] = by.get(r.get("confidence", "NONE"), 0) + 1
    print(by)

    print("\n=== RESULTS ===")
    for r in shown:
        if r.get("matched"):
            print(f"{r['confidence']:6} | {r['file_name']} -> {r.get('model_name')} (id={r.get('model_id')})")
        else:
            print(f"NONE   | {r['file_name']}")

    if args.csv:
        cols = sorted({k for r in results for k in r.keys()})
        with open(args.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            for r in results:
                rr = dict(r)
                if isinstance(rr.get("dependencies"), list):
                    rr["dependencies"] = " | ".join(rr["dependencies"])
                w.writerow(rr)
        print(f"CSV written: {args.csv}")

    if args.jsonl:
        with open(args.jsonl, "w", encoding="utf-8") as f:
            for r in results:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print(f"JSONL written: {args.jsonl}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
