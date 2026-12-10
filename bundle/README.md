# Take-home bundle

`BRIEF.md` and `DATA_GUIDE.md` are Cityflo's originals, unchanged.

The raw data (`data/tickets.jsonl`, `data/trips.csv`) is **not committed**. The ticket file contains rider names, contacts and other PII. It is synthetic, but the brief says to treat it as real, so it stays out of this public repo. Fetch it (checksums are verified) with:

```bash
scripts/fetch_bundle.sh
```

Then rebuild the redacted discovery views with `python3 scripts/build_discovery.py`.
