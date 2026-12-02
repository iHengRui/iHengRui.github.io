# OptProof

An optimization-journal proof dataset containing 1,308 proof records from Mathematical Programming, SIAM Journal on Optimization, and Journal of Optimization Theory and Applications.

The release contains 1,299 completed records from a target catalog of 1,575 articles published in 2020–2026, plus 9 earlier sample records. TeX sources are available for 1,571 target articles. The 1,308 records contain 74,828 nodes and 154,482 directed support edges.

- `optproof.json`: an array of all records.
- `optproof.jsonl`: one record per line, in the same order.
- `optproof.json.gz` and `optproof.jsonl.gz`: lossless gzip versions.
- `source_catalog.csv`: bibliographic information and source availability for the target catalog. A nonempty `record_id` identifies a released record.
- `summary.json`: aggregate dataset and collection counts.

Each record contains `record_id`, `paper`, `context`, `statement`, `proof`, `nodes`, and `dependency_graph`. Text is preserved as `raw_tex` with source units. Optional `context.figures` and `proof.figures` arrays store author tables and diagrams as inline base64 PNGs with source-line anchors, archive paths, and SHA-256 digests. Optional `proof.supplements` stores required author files as base64-encoded original bytes. Edges use `source_id`, `target_id`, and `kind`; their direction runs from supporter to supported. Some records also include an overview graph. Node order, edge order, and the original record fields are preserved. Paper metadata includes links to the original publications and arXiv versions.

Browse the dataset at [OptProof](https://zhr.xyz/optproof/).

Large-download delivery: `optproof.json`, `optproof.jsonl` exceed this release's raw-file threshold. Their complete, lossless `.gz` files are provided instead. The website's uncompressed download prepares the exact original bytes in a supported browser; without browser decompression, download the gzip file and decompress it locally. `download_manifest.json` records filenames, byte counts and SHA-256 checksums. For example: `gzip -dc optproof.jsonl.gz > optproof.jsonl`. No records are omitted.
