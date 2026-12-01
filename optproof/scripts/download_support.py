"""Lossless aggregate-download delivery when a raw file exceeds the Git limit.

No record, source text, or record order is changed. Under the threshold the
historical files and HTML remain byte-for-byte unchanged.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
from pathlib import Path

PUBLIC_FILE_LIMIT = 100_000_000  # Deliberately below GitHub's 100 MiB hard limit.
DOWNLOADS = {
    "dataset.json": "optproof.json",
    "dataset.jsonl": "optproof.jsonl",
    "source_status.csv": "source_catalog.csv",
}
START = "<!-- OPTPROOF_LARGE_DOWNLOADS_BEGIN -->"
END = "<!-- OPTPROOF_LARGE_DOWNLOADS_END -->"


def omitted_downloads(source_bytes: dict, threshold: int) -> set[str]:
    if not 0 < threshold <= PUBLIC_FILE_LIMIT:
        raise ValueError("Raw-download threshold must be in [1, 100000000]")
    return {name for source, name in DOWNLOADS.items() if len(source_bytes[source]) >= threshold}


def write_downloads(folder: Path, source_bytes: dict, threshold: int, write_gzip) -> dict | None:
    omitted = omitted_downloads(source_bytes, threshold)
    entries = {}
    for source, name in DOWNLOADS.items():
        content = source_bytes[source]
        target = folder / name
        if name in omitted:
            target.unlink(missing_ok=True)
        else:
            target.write_bytes(content)
        compressed = folder / (name + ".gz")
        if name.endswith((".json", ".jsonl")) or name in omitted:
            write_gzip(compressed, content)
        else:
            compressed.unlink(missing_ok=True)
        entries[name] = {
            "uncompressed_bytes": len(content),
            "uncompressed_sha256": hashlib.sha256(content).hexdigest(),
            "direct_url": name if name not in omitted else None,
            "gzip": ({"url": compressed.name, "bytes": compressed.stat().st_size,
                      "sha256": hashlib.sha256(compressed.read_bytes()).hexdigest()}
                     if compressed.exists() else None),
        }
    manifest_path = folder / "download_manifest.json"
    if not omitted:
        manifest_path.unlink(missing_ok=True)
        return None
    manifest = {
        "schema_version": "optproof-download-delivery-v1",
        "raw_download_threshold_bytes": threshold,
        "files": entries,
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def delivered_bytes(folder: Path, name: str) -> bytes:
    direct = folder / name
    if direct.exists():
        return direct.read_bytes()
    return gzip.decompress((folder / (name + ".gz")).read_bytes())


def adapt_index(payload: str | None, manifest: dict | None) -> str | None:
    if payload is None:
        return None
    # Rebuilding a formerly large release must not accumulate scripts or links.
    payload = re.sub(re.escape(START) + r".*?" + re.escape(END) + r"\n?", "", payload, flags=re.S)

    def restore(match):
        anchor = match[0]
        logical = re.search(r' data-optproof-decompress="([^"]+)"', anchor)
        if not logical:
            return anchor
        name = logical[1]
        anchor = anchor.replace('href="downloads/' + name + '.gz"', 'href="downloads/' + name + '"')
        anchor = re.sub(r' data-optproof-(?:decompress|bytes|sha256)="[^"]*"', '', anchor)
        return anchor.replace(' (in browser)', '')

    payload = re.sub(r'<a\b[^>]*>.*?</a>', restore, payload, flags=re.S)
    if manifest is None:
        return payload
    omitted = {name: item for name, item in manifest["files"].items() if item["direct_url"] is None}
    for name, item in omitted.items():
        pattern = r'<a\b[^>]*href="downloads/' + re.escape(name) + r'"[^>]*>.*?</a>'

        def replace(match):
            anchor = match[0].replace('href="downloads/' + name + '"',
                                      'href="downloads/' + name + '.gz"')
            marker = (' data-optproof-decompress="' + name + '"'
                      ' data-optproof-bytes="' + str(item["uncompressed_bytes"]) + '"'
                      ' data-optproof-sha256="' + item["uncompressed_sha256"] + '"')
            anchor = anchor.replace('>', marker + '>', 1)
            if name == "optproof.jsonl":
                anchor = anchor.replace('Uncompressed JSONL', 'Uncompressed JSONL (in browser)')
            elif name == "source_catalog.csv":
                anchor = anchor.replace('>CSV <', '>CSV (in browser) <')
            return anchor

        payload, count = re.subn(pattern, replace, payload, flags=re.S)
        if name in {"optproof.jsonl", "source_catalog.csv"} and count == 0:
            raise ValueError("Missing expected uncompressed download link: " + name)
    script = r'''<script>
(() => {
  'use strict';
  const links = document.querySelectorAll('a[data-optproof-decompress]');
  for (const link of links) {
    const name = link.dataset.optproofDecompress;
    if (typeof DecompressionStream !== 'function' || !globalThis.crypto?.subtle) {
      link.title = 'Full gzip download; decompress this file locally.';
      if (name === 'optproof.jsonl') link.textContent = 'JSONL (.gz)';
      else link.querySelector('.download-format')?.replaceChildren(document.createTextNode('CSV.GZ ↗'));
      continue;
    }
    link.addEventListener('click', async event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      if (link.getAttribute('aria-busy') === 'true') return;
      const oldTitle = link.title;
      link.setAttribute('aria-busy', 'true');
      link.title = 'Preparing the complete uncompressed file…';
      try {
        const response = await fetch(link.href);
        if (!response.ok || !response.body) throw new Error('Download failed: ' + response.status);
        const blob = await new Response(response.body.pipeThrough(new DecompressionStream('gzip'))).blob();
        if (blob.size !== Number(link.dataset.optproofBytes)) throw new Error('Uncompressed file size mismatch');
        const digest = await crypto.subtle.digest('SHA-256', await blob.arrayBuffer());
        const actual = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('');
        if (actual !== link.dataset.optproofSha256) throw new Error('Uncompressed file checksum mismatch');
        const objectURL = URL.createObjectURL(blob);
        const download = document.createElement('a');
        download.href = objectURL;
        download.download = name;
        document.body.append(download);
        download.click();
        download.remove();
        setTimeout(() => URL.revokeObjectURL(objectURL), 60000);
      } catch (error) {
        let message = document.getElementById('optproof-download-error');
        if (!message) {
          message = document.createElement('p');
          message.id = 'optproof-download-error';
          message.setAttribute('role', 'alert');
          document.getElementById('downloads').append(message);
        }
        message.textContent = 'The uncompressed download could not be prepared. Download this complete gzip file and decompress it locally.';
      } finally {
        link.removeAttribute('aria-busy');
        link.title = oldTitle;
      }
    });
  }
})();
</script>'''
    if payload.count('</body>') != 1:
        raise ValueError("Expected one HTML body closing tag")
    return payload.replace('</body>', START + '\n' + script + '\n' + END + '\n</body>')


def readme_suffix(manifest: dict | None) -> str:
    if manifest is None:
        return ""
    omitted = ', '.join('`' + name + '`' for name, item in manifest['files'].items()
                        if item['direct_url'] is None)
    return ("\nLarge-download delivery: " + omitted + " exceed this release's raw-file threshold. "
            "Their complete, lossless `.gz` files are provided instead. The website's "
            "uncompressed download prepares the exact original bytes in a supported browser; "
            "without browser decompression, download the gzip file and decompress it locally. "
            "`download_manifest.json` records filenames, byte counts and SHA-256 checksums. "
            "For example: `gzip -dc optproof.jsonl.gz > optproof.jsonl`. No records are omitted.\n")
