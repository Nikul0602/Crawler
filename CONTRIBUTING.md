# Contributing to CrawlMaster

Thank you for contributing! Please keep pull requests focused, tested, and free
of secrets or runtime artifacts.

## Local Setup

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m playwright install chromium
```

Copy `.env.example` to `.env` for local runs. Do not commit `.env`, `data/`,
`output/`, `crawl_state.json`, or `tasks.json`.

## Checks to Run Before Opening a PR

These match `.github/workflows/ci.yml`:

```powershell
python -m compileall -q backend tests
pytest -m "not network"
```

If you have `gitleaks` installed locally, you can also run:

```powershell
gitleaks git --log-opts="--all" --redact --verbose
```

## Guidelines

- **Keep tests offline by default:** Mock external HTTP/browser calls and mark
  any live-network test with `@pytest.mark.network`.
- **Protect secrets and runtime data:** Never commit API keys, tokens,
  credentials, or generated crawl outputs. Use descriptive placeholders in docs
  and clearly synthetic strings in tests.
- **Use repository-relative links in Markdown:** Never commit `file:///` or
  machine-specific absolute paths in documentation.
- **License:** By contributing, you agree that your contributions are licensed
  under the [Apache License 2.0](LICENSE).
