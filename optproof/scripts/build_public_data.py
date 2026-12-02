#!/usr/bin/env python3
"""Build and validate the static OptProof data distribution using the standard library."""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import re
import statistics
from collections import Counter
from pathlib import Path

from proof_figures import validate_proof_figures
from author_supplements import validate_author_supplements

from download_support import (PUBLIC_FILE_LIMIT, omitted_downloads, write_downloads,
                              delivered_bytes, adapt_index, readme_suffix)


PRIVATE_KEY = re.compile(
    r"(?:^|_)(?:extraction|model|review|training|train|judge|writing|prompt|"
    r"rationale|notes|log|filesystem|local_path|file_path|internal|agent)(?:_|$)",
    re.IGNORECASE,
)
LOCAL_PATH = re.compile(
    "|".join(re.escape(chr(47) + root + chr(47)) for root in (
        "Users", "home", "Volumes", "private", "var", "tmp", "mnt", "workspace", "root", "opt"
    )) + r"|file:\x2f\x2f|~\x2f(?:Desktop|Documents|Downloads|Library)\x2f|"
    r"(?<![A-Za-z])[A-Za-z]:\\(?:Users|Documents and Settings|Windows|Temp|"
    r"Program Files|workspace|projects)\\",
    re.IGNORECASE,
)
PRIVATE_MARKER = re.compile(
    r"OPENAI_API_KEY|sk-proj-|"
    r"(?:extraction|model|judge)[_-](?:log|notes|report)|"
    r"(?:review|training)[_-](?:report|motivation)",
    re.IGNORECASE,
)
RECORD_KEYS = {
    "record_id", "paper", "context", "statement", "proof", "nodes", "dependency_graph"
}
PAPER_KEYS = {
    "title", "authors", "arxiv_id", "version", "journal", "doi", "abstract_url", "pdf_url"
}
UNIT_KEYS = {"raw_tex", "start", "end", "start_line", "end_line", "sha256_utf8"}
NODE_KEYS = {
    "id", "semantic_type", "kind", "title", "source_units", "labels",
    "declared_external", "declaration_text", "source_only", "member_ids"
}
CSV_FIELDS = [
    "journal", "year", "doi", "title", "arxiv_ids", "source_collected",
    "source_status", "parse_status", "proof_complete", "record_id"
]
SOURCE_FILES = ("dataset.json", "dataset.jsonl", "dataset_summary.json", "source_status.csv")
LEGACY_EXPECTED = {
    "records": 155, "source_catalog_rows": 1575, "source_articles_collected": 1573,
    "target_proofs_complete": 146, "earlier_sample_records": 9,
}
RELEASE_SCHEMA = "optproof-public-release-v1"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def release_contract(manifest_path: Path | None, source_bytes: dict, ids: list, site_root: Path) -> dict:
    """Bind an incremental build to explicitly frozen input bytes and record order.

    A manifest freezes a release; it does not establish mathematical qualification.
    Omitting it retains the historical 155-record snapshot checks.
    """
    if manifest_path is None:
        return {"mode": "legacy_snapshot", "expected": dict(LEGACY_EXPECTED)}
    require(not manifest_path.resolve().is_relative_to(site_root.resolve()),
            "The release manifest must remain outside the public site")
    payload = manifest_path.read_bytes()
    manifest = json.loads(payload)
    require(isinstance(manifest, dict), "Release manifest must be an object")
    require(set(manifest) == {"schema_version", "record_ids", "expected", "source_sha256"},
            "Unexpected release manifest fields")
    require(manifest["schema_version"] == RELEASE_SCHEMA, "Unsupported release manifest schema")
    require(manifest["record_ids"] == ids, "Frozen release record IDs or order differ")
    expected = manifest["expected"]
    require(isinstance(expected, dict) and set(expected) == set(LEGACY_EXPECTED),
            "Release manifest must declare all five expected counts")
    require(all(type(value) is int and value >= 0 for value in expected.values()),
            "Release counts must be nonnegative integers")
    require(expected["records"] > 0, "A release must contain at least one record")
    require(expected["source_articles_collected"] <= expected["source_catalog_rows"],
            "Collected source count exceeds catalog size")
    require(expected["target_proofs_complete"] <= expected["source_catalog_rows"],
            "Completed target count exceeds catalog size")
    require(expected["target_proofs_complete"] + expected["earlier_sample_records"] == expected["records"],
            "Target and earlier record counts do not sum to the release size")
    fingerprints = manifest["source_sha256"]
    require(isinstance(fingerprints, dict) and set(fingerprints) == set(SOURCE_FILES),
            "Release manifest must fingerprint all four source files")
    for name, content in source_bytes.items():
        require(isinstance(fingerprints[name], str)
                and re.fullmatch(r"[0-9a-f]{64}", fingerprints[name]) is not None,
                "Invalid release source fingerprint: " + name)
        require(fingerprints[name] == digest(content), "Frozen release source bytes differ: " + name)
    return {"mode": "frozen_manifest", "schema_version": RELEASE_SCHEMA,
            "manifest_sha256": digest(payload), "expected": expected}


def index_with_counts(site_root: Path, summary: dict) -> tuple[str | None, str]:
    """Refresh count text in an existing shell without changing its presentation."""
    index = site_root / "index.html"
    if not index.exists():
        return None, "absent_data_only_build"
    original = index.read_text(encoding="utf-8")
    updated = original

    def replace(pattern: str, value: int, location: str) -> None:
        nonlocal updated
        updated, count = re.subn(pattern, lambda match: match[1] + f"{value:,}" + match[2], updated)
        require(count == 1, "Expected exactly one index count field: " + location)

    for name, value in (("records", summary["records"]), ("journals", len(summary["journals"])),
                        ("nodes", summary["nodes"]), ("edges", summary["support_edges"])):
        replace(r'(<strong id="stat-' + name + r'">)[0-9,]+(</strong>)', value, "stat-" + name)
    replace(r'(Explore )[0-9,]+( complete proof records)', summary["records"], "description")
    replace(r'(<meta property="og:description" content=")[0-9,]+( proof records)',
            summary["records"], "og:description")
    replace(r'(<span>)[0-9,]+( complete records, one JSON object per line\.</span>)',
            summary["records"], "dataset download")
    replace(r'(<span>)[0-9,]+( journal articles; source and record availability\.</span>)',
            summary["collection"]["target_articles"], "catalog download")
    return updated, "updated" if updated != original else "unchanged"


def audit(value: object, location: str, counts: Counter) -> None:
    """Inspect all keys and string values; ordinary paper vocabulary is preserved."""
    if isinstance(value, dict):
        for key, child in value.items():
            counts["keys"] += 1
            require(not PRIVATE_KEY.search(key), f"Private metadata key at {location}.{key}")
            require(not LOCAL_PATH.search(key), f"Local path key at {location}")
            audit(child, f"{location}.{key}", counts)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            audit(child, f"{location}[{index}]", counts)
    elif isinstance(value, str):
        counts["strings"] += 1
        require(not LOCAL_PATH.search(value), f"Local path value at {location}")
        require(not PRIVATE_MARKER.search(value), f"Private metadata value at {location}")


def validate_units(units: list, location: str) -> None:
    for unit in units:
        require(set(unit) <= UNIT_KEYS, f"Unexpected source-unit keys at {location}")
        require({"raw_tex", "start", "end"} <= set(unit), f"Incomplete source unit at {location}")
        if "sha256_utf8" in unit:
            require(
                digest(unit["raw_tex"].encode("utf-8")) == unit["sha256_utf8"],
                f"Source-unit hash mismatch at {location}",
            )


def validate_graph(graph: dict, nodes: list, location: str) -> int:
    node_ids = [node["id"] for node in nodes]
    require(len(node_ids) == len(set(node_ids)), f"Duplicate node IDs at {location}")
    node_ids = set(node_ids)
    require(graph["main_result_id"] in node_ids, f"Unknown main result at {location}")
    require(graph["direction_convention"] == "supporter_to_supported", f"Unknown direction at {location}")
    for node in nodes:
        require(set(node) <= NODE_KEYS, f"Unexpected node keys at {location}")
        validate_units(node["source_units"], location)
    for edge in graph["edges"]:
        require(set(edge) == {"source_id", "target_id", "kind"}, f"Unexpected edge keys at {location}")
        require(edge["source_id"] in node_ids, f"Unknown edge source at {location}")
        require(edge["target_id"] in node_ids, f"Unknown edge target at {location}")
    return len(graph["edges"])


def validate_record(record: dict) -> int:
    location = record["record_id"]
    require(set(record) == RECORD_KEYS, f"Unexpected record keys at {location}")
    require(set(record["paper"]) == PAPER_KEYS, f"Unexpected paper keys at {location}")
    require(re.fullmatch(r"[A-Za-z0-9._-]+", location) is not None, "Unsafe record ID")
    for section in ("context", "statement", "proof"):
        keys = {"raw_tex", "units", "unit_separator"}
        if section in ("context", "proof"):
            keys.add("figures")
        if section == "proof":
            keys.add("supplements")
        require(set(record[section]) <= keys, f"Unexpected section keys at {location}")
        validate_units(record[section]["units"], f"{location}.{section}")
    validate_proof_figures(record["context"], location)
    validate_proof_figures(record["proof"], location)
    validate_author_supplements(record["proof"], location)
    graph = record["dependency_graph"]
    require(set(graph) <= {"direction_convention", "main_result_id", "edges", "overview"}, f"Unexpected graph keys at {location}")
    validate_graph(graph, record["nodes"], location)
    overview_edges = 0
    if "overview" in graph:
        overview = graph["overview"]
        require(
            set(overview) == {"direction_convention", "main_result_id", "edges", "nodes", "collapse_map"},
            f"Unexpected overview keys at {location}",
        )
        overview_edges = validate_graph(overview, overview["nodes"], f"{location}.overview")
        full_ids = {node["id"] for node in record["nodes"]}
        overview_ids = {node["id"] for node in overview["nodes"]}
        require(set(overview["collapse_map"]) <= full_ids, f"Invalid overview collapse source at {location}")
        require(set(overview["collapse_map"].values()) <= overview_ids, f"Invalid overview collapse target at {location}")
        for node in overview["nodes"]:
            require(set(node["member_ids"]) <= full_ids, f"Invalid overview member at {location}")
    return overview_edges


def raw_texts(value: object, location: str = "") -> list:
    result = []
    if isinstance(value, dict):
        for key, child in value.items():
            child_location = f"{location}.{key}"
            if key == "raw_tex":
                result.append((child_location, child))
            else:
                result.extend(raw_texts(child, child_location))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            result.extend(raw_texts(child, f"{location}[{index}]"))
    return result


def write_gzip(path: Path, content: bytes) -> None:
    with path.open("wb") as handle:
        with gzip.GzipFile(filename="", mode="wb", fileobj=handle, mtime=0) as compressed:
            compressed.write(content)
    require(path.read_bytes()[4:8] == b"\0\0\0\0", "Gzip timestamp was not cleared")
    require(gzip.decompress(path.read_bytes()) == content, "Gzip round-trip mismatch")


def build(source: Path, site_root: Path, validation_report: Path | None,
          release_manifest: Path | None = None,
          raw_download_limit_bytes: int = PUBLIC_FILE_LIMIT) -> dict:
    if validation_report:
        require(not validation_report.resolve().is_relative_to(site_root.resolve()), "The validation report must remain outside the public site")
    source_bytes = {name: (source / name).read_bytes() for name in SOURCE_FILES}
    omitted = omitted_downloads(source_bytes, raw_download_limit_bytes)
    records = json.loads(source_bytes["dataset.json"])
    record_lines = source_bytes["dataset.jsonl"].splitlines(keepends=True)
    jsonl_records = [json.loads(line) for line in record_lines]
    require(records == jsonl_records, "Source JSON and JSONL differ")
    ids = [record["record_id"] for record in records]
    require(len(set(ids)) == len(ids), "Duplicate record IDs")
    contract = release_contract(release_manifest, source_bytes, ids, site_root)
    expected = contract["expected"]
    require(len(records) == expected["records"], "Record count differs from the release contract")
    source_summary = json.loads(source_bytes["dataset_summary.json"])
    reader = csv.DictReader(io.StringIO(source_bytes["source_status.csv"].decode("utf-8-sig"), newline=""))
    require(reader.fieldnames == CSV_FIELDS, "Unexpected source catalog columns")
    source_rows = list(reader)
    collected = sum(row["source_collected"] == "True" for row in source_rows)
    complete = sum(row["proof_complete"] == "True" for row in source_rows)
    target_ids = [row["record_id"] for row in source_rows if row["record_id"]]
    require(len(source_rows) == expected["source_catalog_rows"], "Source catalog size differs from the release contract")
    require(collected == expected["source_articles_collected"], "Collected source count differs from the release contract")
    require(len(target_ids) == complete == len(set(target_ids)) == expected["target_proofs_complete"],
            "Completed target records differ from the release contract")
    require(set(target_ids) <= set(ids), "Catalog contains unknown record IDs")
    earlier_ids = set(ids) - set(target_ids)
    require(len(earlier_ids) == expected["earlier_sample_records"], "Earlier sample records differ from the release contract")
    require(
        all(bool(row["record_id"]) == (row["proof_complete"] == "True") for row in source_rows),
        "Catalog record IDs and completion flags differ",
    )

    audit_counts = Counter()
    audit(records, "records", audit_counts)
    audit(source_rows, "source_catalog", audit_counts)
    overview_edges = sum(validate_record(record) for record in records)
    node_count = sum(len(record["nodes"]) for record in records)
    edge_count = sum(len(record["dependency_graph"]["edges"]) for record in records)
    journal_counts = dict(sorted(Counter(record["paper"]["journal"] for record in records).items()))
    proof_lengths = [len(record["proof"]["raw_tex"]) for record in records]
    proof_characters = {
        "median": statistics.median(proof_lengths),
        "minimum": min(proof_lengths),
        "maximum": max(proof_lengths),
        "at_least_10000": sum(length >= 10000 for length in proof_lengths),
    }
    source_papers = len({record["paper"]["arxiv_id"] for record in records})
    for key, actual in {
        "records": len(records), "source_papers": source_papers, "journals": journal_counts,
        "nodes": node_count, "support_edges": edge_count, "proof_characters": proof_characters,
    }.items():
        require(source_summary[key] == actual, f"Source summary mismatch for {key}")
    for key, actual in {
        "target_articles": len(source_rows), "source_articles_collected": collected,
        "target_proofs_complete": complete,
    }.items():
        require(source_summary["collection"][key] == actual, f"Source collection summary mismatch for {key}")

    collection = {
        "name": "OptProof", "homepage": "https://zhr.xyz/optproof/",
        "target_articles": len(source_rows), "source_articles_collected": collected,
        "target_proofs_complete": complete, "earlier_sample_records": len(earlier_ids),
        "target_publication_years": {"minimum": min(int(row["year"]) for row in source_rows), "maximum": max(int(row["year"]) for row in source_rows)},
        "source_catalog": "downloads/source_catalog.csv" + (".gz" if "source_catalog.csv" in omitted else ""),
    }
    summary = {
        "schema_version": "optproof-summary-v1", "records": len(records),
        "source_papers": source_papers, "journals": journal_counts,
        "sections": ["context", "statement", "proof", "nodes", "dependency_graph"],
        "nodes": node_count, "support_edges": edge_count,
        "proof_characters": proof_characters, "collection": collection,
    }
    index_payload, index_status = index_with_counts(site_root, summary)
    catalog = {
        "schema_version": "optproof-catalog-v1", "collection": collection,
        "records": [{
            "record_id": record["record_id"], "paper": record["paper"],
            "counts": {"nodes": len(record["nodes"]), "edges": len(record["dependency_graph"]["edges"])},
            "url": f"data/records/{record['record_id']}.json",
        } for record in records],
    }
    audit(summary, "summary", Counter())
    audit(catalog, "catalog", Counter())
    data_dir = site_root / "data"
    record_dir = data_dir / "records"
    download_dir = site_root / "downloads"
    record_dir.mkdir(parents=True, exist_ok=True)
    download_dir.mkdir(parents=True, exist_ok=True)
    require(
        {path.stem for path in record_dir.glob("*.json")} <= set(ids),
        "Unexpected stale record files; inspect them before rebuilding",
    )
    for record, line in zip(records, record_lines):
        (record_dir / f"{record['record_id']}.json").write_bytes(line)
    (data_dir / "catalog.json").write_bytes(json_bytes(catalog))
    (data_dir / "summary.json").write_bytes(json_bytes(summary))
    delivery = write_downloads(download_dir, source_bytes, raw_download_limit_bytes, write_gzip)
    index_payload = adapt_index(index_payload, delivery)
    (download_dir / "summary.json").write_bytes(json_bytes(summary))
    sample_clause = f", plus {len(earlier_ids):,} earlier sample records" if earlier_ids else ""
    (download_dir / "README.md").write_text(
        "# OptProof\n\n"
        f"An optimization-journal proof dataset containing {len(records):,} proof records from "
        "Mathematical Programming, SIAM Journal on Optimization, and Journal of "
        "Optimization Theory and Applications.\n\n"
        f"The release contains {complete:,} completed records from a target catalog of "
        f"{len(source_rows):,} articles published in {collection['target_publication_years']['minimum']}–{collection['target_publication_years']['maximum']}"
        f"{sample_clause}. "
        f"TeX sources are available for {collected:,} target articles. The {len(records):,} records "
        f"contain {node_count:,} nodes and {edge_count:,} directed support edges.\n\n"
        "- `optproof.json`: an array of all records.\n"
        "- `optproof.jsonl`: one record per line, in the same order.\n"
        "- `optproof.json.gz` and `optproof.jsonl.gz`: lossless gzip versions.\n"
        "- `source_catalog.csv`: bibliographic information and source availability "
        "for the target catalog. A nonempty `record_id` identifies a released record.\n"
        "- `summary.json`: aggregate dataset and collection counts.\n\n"
        "Each record contains `record_id`, `paper`, `context`, `statement`, "
        "`proof`, `nodes`, and `dependency_graph`. Text is preserved as `raw_tex` "
        "with source units. Optional `context.figures` and `proof.figures` arrays store author tables and diagrams as "
        "inline base64 PNGs with source-line anchors, archive paths, and SHA-256 digests. "
        "Optional `proof.supplements` stores required author files as base64-encoded original bytes. "
        "Edges use `source_id`, `target_id`, and `kind`; "
        "their direction runs from supporter to supported. Some records also "
        "include an overview graph. Node order, edge order, and the original "
        "record fields are preserved. Paper metadata includes links to the "
        "original publications and arXiv versions.\n\n"
        "Browse the dataset at [OptProof](https://zhr.xyz/optproof/).\n" + readme_suffix(delivery),
        encoding="utf-8",
    )
    if index_payload is not None:
        (site_root / "index.html").write_text(index_payload, encoding="utf-8")

    text_fields_checked = 0
    for original in records:
        published = json.loads((record_dir / f"{original['record_id']}.json").read_bytes())
        require(published == original, f"Published record differs: {original['record_id']}")
        require(raw_texts(published) == raw_texts(original), f"Raw text or source-unit order differs: {original['record_id']}")
        require(published["nodes"] == original["nodes"], "Node data or order differs")
        require(published["dependency_graph"] == original["dependency_graph"], "Graph data or edge order differs")
        text_fields_checked += len(raw_texts(original))
    require([entry["record_id"] for entry in catalog["records"]] == ids, "Catalog record order differs")
    for entry in catalog["records"]:
        require((site_root / entry["url"]).is_file(), "Catalog URL does not resolve locally")
    for source_name, download_name in (
        ("dataset.json", "optproof.json"), ("dataset.jsonl", "optproof.jsonl"),
        ("source_status.csv", "source_catalog.csv"),
    ):
        require(delivered_bytes(download_dir, download_name) == source_bytes[source_name], f"Download bytes differ: {download_name}")
    require((data_dir / "summary.json").read_bytes() == (download_dir / "summary.json").read_bytes(), "Public summaries differ")
    public_files = sorted(path for folder in (data_dir, download_dir) for path in folder.rglob("*") if path.is_file())
    for path in public_files:
        require(path.stat().st_size < PUBLIC_FILE_LIMIT, f"Public file exceeds safe Git size: {path.name}")
        content = path.read_bytes()
        if path.suffix == ".gz":
            content = gzip.decompress(content)
        if path.suffix != ".csv":
            require(not LOCAL_PATH.search(content.decode("utf-8")), f"Published local path in {path.name}")
            require(not PRIVATE_MARKER.search(content.decode("utf-8")), f"Published private metadata in {path.name}")
    report = {
        "status": "passed", "records": len(records), "source_papers": source_papers,
        "release_contract": contract,
        "site_index_count_status": index_status,
        "nodes": node_count, "support_edges": edge_count, "overview_edges": overview_edges,
        "source_catalog_rows": len(source_rows), "source_articles_collected": collected,
        "target_proofs_complete": complete, "earlier_sample_records": len(earlier_ids),
        "earlier_sample_record_ids": sorted(earlier_ids),
        "raw_text_fields_checked": text_fields_checked,
        "privacy_audit": {"keys_scanned": audit_counts["keys"], "string_values_scanned": audit_counts["strings"], "findings": []},
        "checks": {
            "source_json_equals_jsonl": True, "all_record_ids_and_order_preserved": True,
            "all_record_fields_and_ordered_lists_preserved": True,
            "all_raw_tex_and_source_units_preserved": True,
            "all_graphs_and_ordered_edges_preserved": True,
            "all_full_and_overview_edge_endpoints_exist": True,
            "source_unit_hashes_valid": True, "catalog_urls_resolve": True,
            "download_json_jsonl_csv_byte_identical": True,
            "gzip_round_trip_and_zero_mtime": True, "public_summary_counts_match_source": True,
        },
        "source_sha256": {name: digest(content) for name, content in source_bytes.items()},
        "public_file_count": len(public_files),
        "public_total_bytes": sum(path.stat().st_size for path in public_files),
        "public_files": [{"path": path.relative_to(site_root).as_posix(), "bytes": path.stat().st_size, "sha256": digest(path.read_bytes())} for path in public_files],
    }
    if delivery is not None:
        report["download_delivery"] = delivery
    if validation_report:
        validation_report.parent.mkdir(parents=True, exist_ok=True)
        validation_report.write_bytes(json_bytes(report))
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-review", "--source", dest="source", type=Path, required=True, help="Directory containing the four source data files")
    parser.add_argument("--site-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--validation-report", type=Path, help="Optional internal report, outside the public site")
    parser.add_argument("--release-manifest", type=Path,
                        help="Frozen optproof-public-release-v1 JSON outside the public site; omit only to reproduce the historical 155-record snapshot")
    parser.add_argument("--raw-download-limit-bytes", type=int, default=PUBLIC_FILE_LIMIT,
                        help="Deliver larger raw aggregates losslessly as gzip; default 100000000 bytes")
    args = parser.parse_args()
    report = build(args.source, args.site_root, args.validation_report, args.release_manifest,
                   args.raw_download_limit_bytes)
    print(json.dumps({key: report[key] for key in (
        "status", "records", "nodes", "support_edges", "source_catalog_rows",
        "source_articles_collected", "public_file_count", "public_total_bytes"
    )}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
