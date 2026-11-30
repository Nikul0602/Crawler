# Changelog

## Unreleased

### Removed

- Removed the IT job crawler (`--mode jobs`, `--all-jobs`, `--jobs-output`,
  `ITJobExtractor`, `JobListing`, and IT keyword configuration). Use
  `--mode crawl`; JSON-LD `JobPosting` data remains available in
  `pages[].structured_data[]`.
