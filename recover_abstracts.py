#!/usr/bin/env python3

import argparse
import collections
import hashlib
import html
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import requests


def normalize_doi(value):
    return re.sub(
        r"^(https?://(dx\.)?doi\.org/|doi:\s*)",
        "",
        value or "",
        flags=re.I,
    ).strip().lower()


def clean_text(value):
    return " ".join(
        html.unescape(
            re.sub(r"<[^>]+>", " ", value)
        ).split()
    )


def write_jsonl(path, rows):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(
        "".join(
            json.dumps(row, ensure_ascii=False) + "\n"
            for row in rows
        ),
        encoding="utf-8",
    )
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()

    base = args.directory
    cache = base / "cache" / "europepmc"
    cache.mkdir(parents=True, exist_ok=True)

    records = [
        json.loads(line)
        for line in (base / "registry.jsonl")
        .read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    session = requests.Session()
    session.headers["User-Agent"] = (
        "BibliographicCorpus/2.0"
    )

    endpoint = (
        "https://www.ebi.ac.uk/europepmc/"
        "webservices/rest/search"
    )

    def retrieve(doi):
        digest = hashlib.sha256(
            doi.encode()
        ).hexdigest()

        path = cache / f"{digest}.json"

        if path.exists() and not args.refresh:
            return json.loads(path.read_text())

        for attempt in range(4):
            try:
                response = session.get(
                    endpoint,
                    params={
                        "query": f'DOI:"{doi}"',
                        "resultType": "core",
                        "format": "json",
                        "pageSize": 10,
                    },
                    timeout=60,
                )

                response.raise_for_status()
                data = response.json()

                path.write_text(
                    json.dumps(data, ensure_ascii=False),
                    encoding="utf-8",
                )

                time.sleep(0.5)
                return data

            except requests.RequestException:
                if attempt == 3:
                    raise
                time.sleep(2 ** attempt)

    recovered = 0
    audit = []

    for record in records:
        key = record["id"]
        event = {"id": key}

        if record["status"] != "resolved":
            event["status"] = "identity_unresolved"

        elif record.get("abstract"):
            event["status"] = "already_available"

        elif not record.get("doi"):
            event["status"] = "missing_doi"

        else:
            doi = normalize_doi(record["doi"])

            try:
                data = retrieve(doi)

                matches = [
                    result
                    for result in data.get(
                        "resultList", {}
                    ).get("result", [])
                    if normalize_doi(
                        result.get("doi")
                    ) == doi
                    and result.get("abstractText")
                ]

                texts = {
                    clean_text(m["abstractText"])
                    for m in matches
                } - {""}

                if len(texts) > 1:
                    event["status"] = (
                        "conflicting_abstracts"
                    )

                elif len(texts) == 1:
                    match = matches[0]
                    text = next(iter(texts))

                    record["abstract"] = text
                    record["abstract_source"] = "EuropePMC"

                    record["abstract_provenance"] = {
                        "doi": doi,
                        "pmid": match.get("pmid"),
                        "pmcid": match.get("pmcid"),
                        "retrieved_title": match.get("title"),
                        "processed_at": datetime.now(
                            timezone.utc
                        ).isoformat(),
                        "sha256": hashlib.sha256(
                            text.encode("utf-8")
                        ).hexdigest(),
                    }

                    recovered += 1
                    event["status"] = "recovered"

                else:
                    event["status"] = "not_available"

            except requests.RequestException as exc:
                event["status"] = "api_error"
                event["error"] = str(exc)
                event["http_status"] = (
                    exc.response.status_code
                    if exc.response is not None
                    else None
                )

        audit.append(event)
        print(key, event["status"], flush=True)

    abstracts = [
        {
            "id": r["id"],
            "lecture": r["lecture"],
            "text": r["abstract"],
            "source": r.get("abstract_source"),
            "doi": r.get("doi"),
            "provenance": r.get("abstract_provenance"),
        }
        for r in records
        if r["status"] == "resolved"
        and r.get("abstract")
    ]

    write_jsonl(
        base / "registry-augmented.jsonl",
        records,
    )

    write_jsonl(
        base / "abstracts-augmented.jsonl",
        abstracts,
    )

    write_jsonl(
        base / "abstract-recovery-audit.jsonl",
        audit,
    )

    report = {
        "entries": len(records),
        "new_abstracts": recovered,
        "total_abstracts": len(abstracts),
        "coverage": len(abstracts) / len(records),
        "retrieval_status": dict(
            collections.Counter(
                event["status"] for event in audit
            )
        ),
        "coverage_by_lecture": dict(
            sorted(
                collections.Counter(
                    row["lecture"] for row in abstracts
                ).items()
            )
        ),
    }

    (base / "abstract-recovery-report.json").write_text(
        json.dumps(report, indent=2),
        encoding="utf-8",
    )

    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

