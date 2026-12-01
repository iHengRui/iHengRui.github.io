# OptProof static releases

`build_public_data.py` uses only the Python standard library. It publishes existing qualified records; it does not extract papers, run a model, or establish mathematical correctness.

The input directory contains four frozen files: `dataset.json`, `dataset.jsonl`, `dataset_summary.json`, and `source_status.csv`. Build in a staging copy of the current website shell and assets for a local preview. Without `index.html`, the builder produces data and downloads only and reports `absent_data_only_build`. An existing index has its statistics, count descriptions, and download counts refreshed; layout, wording, theme, and the personal homepage are retained.

```sh
python3 optproof/scripts/build_public_data.py \
  --source-review /path/to/frozen-review \
  --site-root /path/to/staged-site/optproof \
  --release-manifest /path/to/private-release.json \
  --validation-report /path/to/private-validation.json
```

Keep the release manifest and validation report outside the public `optproof/` directory. Omitting `--release-manifest` retains the original 155-record snapshot contract. Incremental releases require this complete manifest:

```json
{
  "schema_version": "optproof-public-release-v1",
  "record_ids": ["the complete ordered list of released record IDs"],
  "expected": {
    "records": 156,
    "source_catalog_rows": 1575,
    "source_articles_collected": 1573,
    "target_proofs_complete": 147,
    "earlier_sample_records": 9
  },
  "source_sha256": {
    "dataset.json": "the exact SHA-256 of this input file",
    "dataset.jsonl": "the exact SHA-256 of this input file",
    "dataset_summary.json": "the exact SHA-256 of this input file",
    "source_status.csv": "the exact SHA-256 of this input file"
  }
}
```

The example counts illustrate one additional target record; replace every field with the frozen batch's actual values and use 64-character lowercase hexadecimal hashes. The manifest binds file bytes, record order, catalog size, source availability, and the target/earlier record split. Changed bytes, unexpected counts, reordered IDs, schema violations, private metadata, invalid graph endpoints, and download inconsistencies still fail. Existing unexpected record files must be inspected rather than silently removed.

Use the latest publishing branch and preserve the current homepage visibility decision. Preview `/optproof/?paper=<record_id>&tab=graph`; confirm five tabs, original LaTeX text, graph interactions, light default/manual dark preference, and downloads before publishing. The existing viewer presents original LaTeX source rather than typeset formulas. Browser QA must use the current release count and `optproof-theme` preference keys; historical tests requiring a homepage project link are obsolete when that link is intentionally hidden.

Run the structural release-contract tests locally:

```sh
python3 optproof/scripts/test_build_public_data.py
```

They use small synthetic records in temporary directories, including an actual one-to-two-record append and negative tests for input changes, record order/counts, privacy, graph validity, and stale HTML fields. They never download, invoke a model, or deploy. A real release still requires its source review, full data validation, and browser checks.
