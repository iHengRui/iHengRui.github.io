#!/usr/bin/env python3
"""Small synthetic release-contract tests; no paper, model, network, or deployment."""
import copy
import csv
import hashlib
import io
import json
from pathlib import Path
import statistics
import tempfile
import unittest

import build_public_data as builder

HERE = Path(__file__).resolve().parent


def fixture(folder, size):
    records = []
    rows = []
    for index in range(1, size + 1):
        key = f"2001.{index:05d}v1"
        unit = {"raw_tex": "Synthetic structural test only.", "start": 0, "end": 31}
        paper = {"title": f"Synthetic fixture {index}", "authors": ["Fixture"],
                 "arxiv_id": key[:-2], "version": "v1", "journal": "Fixture Journal",
                 "doi": f"10.0000/fixture{index}", "abstract_url": "https://example.org/abstract",
                 "pdf_url": "https://example.org/paper.pdf"}
        records.append({"record_id": key, "paper": paper,
                        **{name: {"raw_tex": unit["raw_tex"], "units": [copy.deepcopy(unit)]}
                           for name in ("context", "statement", "proof")},
                        "nodes": [{"id": name, "semantic_type": kind, "kind": kind,
                                   "title": kind, "source_units": [copy.deepcopy(unit)]}
                                  for name, kind in (("S001", "theorem"), ("S002", "proof"))],
                        "dependency_graph": {"direction_convention": "supporter_to_supported",
                                             "main_result_id": "S001", "edges": [
                                                 {"source_id": "S002", "target_id": "S001", "kind": "supports"}]}})
        rows.append(dict(zip(builder.CSV_FIELDS, ["Fixture Journal", "2020", paper["doi"],
                    paper["title"], paper["arxiv_id"], "True", "tex_verified", "parsed", "True", key])))
    folder.mkdir(parents=True, exist_ok=True)
    save_records(folder, records)
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=builder.CSV_FIELDS)
    writer.writeheader(); writer.writerows(rows)
    (folder / "source_status.csv").write_text(output.getvalue(), encoding="utf-8")
    return records


def save_records(folder, records):
    (folder / "dataset.json").write_text(json.dumps(records) + "\n", encoding="utf-8")
    (folder / "dataset.jsonl").write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
    lengths = [len(record["proof"]["raw_tex"]) for record in records]
    summary = {"records": len(records), "source_papers": len(records),
               "journals": {"Fixture Journal": len(records)}, "nodes": 2 * len(records),
               "support_edges": len(records), "proof_characters": {
                   "median": statistics.median(lengths), "minimum": min(lengths), "maximum": max(lengths),
                   "at_least_10000": 0}, "collection": {"target_articles": len(records),
                   "source_articles_collected": len(records), "target_proofs_complete": len(records)}}
    (folder / "dataset_summary.json").write_text(json.dumps(summary) + "\n", encoding="utf-8")


def freeze(source, path):
    records = json.loads((source / "dataset.json").read_text())
    with (source / "source_status.csv").open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    complete = sum(row["proof_complete"] == "True" for row in rows)
    manifest = {"schema_version": builder.RELEASE_SCHEMA,
                "record_ids": [record["record_id"] for record in records], "expected": {
                    "records": len(records), "source_catalog_rows": len(rows),
                    "source_articles_collected": sum(row["source_collected"] == "True" for row in rows),
                    "target_proofs_complete": complete, "earlier_sample_records": len(records) - complete},
                "source_sha256": {name: hashlib.sha256((source / name).read_bytes()).hexdigest()
                                  for name in builder.SOURCE_FILES}}
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return manifest


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="optproof_release_test_")
        self.root = Path(self.temp.name)
        self.source = self.root / "input"
        self.site = self.root / "site"
        self.manifest = self.root / "release.json"
        self.records = fixture(self.source, 2)
        freeze(self.source, self.manifest)

    def tearDown(self):
        self.temp.cleanup()

    def build(self):
        return builder.build(self.source, self.site, self.root / "report.json", self.manifest)

    def test_manifest_allows_increment_and_refreshes_only_shell_counts(self):
        self.site.mkdir()
        shell = (HERE.parent / "index.html").read_text(encoding="utf-8")
        (self.site / "index.html").write_text(shell, encoding="utf-8")
        baseline = self.root / "one_record"
        fixture(baseline, 1)
        baseline_manifest = self.root / "one_record_release.json"
        freeze(baseline, baseline_manifest)
        builder.build(baseline, self.site, None, baseline_manifest)
        original_inputs = {name: (self.source / name).read_bytes() for name in builder.SOURCE_FILES}
        report = self.build()
        self.assertEqual(report["records"], 2)
        self.assertEqual(report["release_contract"]["mode"], "frozen_manifest")
        self.assertEqual(report["site_index_count_status"], "updated")
        updated = (self.site / "index.html").read_text(encoding="utf-8")
        self.assertIn('<strong id="stat-records">2</strong>', updated)
        self.assertIn("2 complete records, one JSON object per line.", updated)
        self.assertIn("2 journal articles; source and record availability.", updated)
        self.assertIn("containing 2 proof records", (self.site / "downloads/README.md").read_text())
        self.assertEqual({name: (self.source / name).read_bytes() for name in builder.SOURCE_FILES}, original_inputs)
        self.assertEqual(json.loads((self.site / "data/catalog.json").read_text())["records"][1]["record_id"], self.records[1]["record_id"])

    def test_data_only_staging_is_explicit(self):
        self.assertEqual(self.build()["site_index_count_status"], "absent_data_only_build")

    def test_no_manifest_preserves_legacy_size_guard(self):
        with self.assertRaisesRegex(ValueError, "Record count differs"):
            builder.build(self.source, self.site, None)

    def test_bad_expected_count_rejected(self):
        manifest = freeze(self.source, self.manifest)
        manifest["expected"]["records"] = 3
        manifest["expected"]["earlier_sample_records"] = 1
        self.manifest.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, "Record count differs"):
            self.build()

    def test_changed_input_bytes_rejected(self):
        with (self.source / "dataset.json").open("a") as handle:
            handle.write(" ")
        with self.assertRaisesRegex(ValueError, "Frozen release source bytes differ"):
            self.build()

    def test_changed_record_order_rejected(self):
        manifest = freeze(self.source, self.manifest)
        manifest["record_ids"].reverse()
        self.manifest.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, "record IDs or order differ"):
            self.build()

    def test_bad_graph_is_not_waived_by_manifest(self):
        self.records[0]["dependency_graph"]["edges"][0]["source_id"] = "S999"
        save_records(self.source, self.records); freeze(self.source, self.manifest)
        with self.assertRaisesRegex(ValueError, "Unknown edge source"):
            self.build()

    def test_private_text_is_not_waived_by_manifest(self):
        self.records[0]["proof"]["raw_tex"] = "/Users/fixture/never-publish"
        save_records(self.source, self.records); freeze(self.source, self.manifest)
        with self.assertRaisesRegex(ValueError, "Local path value"):
            self.build()

    def test_stale_shell_rejected_before_public_files_written(self):
        self.site.mkdir(); (self.site / "index.html").write_text("Missing expected shell fields")
        with self.assertRaisesRegex(ValueError, "index count field"):
            self.build()
        self.assertFalse((self.site / "data").exists())

    def test_bool_count_is_not_an_integer_count(self):
        manifest = freeze(self.source, self.manifest)
        manifest["expected"]["earlier_sample_records"] = False
        self.manifest.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, "nonnegative integers"):
            self.build()


if __name__ == "__main__":
    unittest.main()
