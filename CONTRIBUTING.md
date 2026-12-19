# Contributing to Stock Analysis Desk

Thanks for your interest. This is a small open-source project maintained by a
student, built gradually with AI assistance. Contributions of any size are
welcome — bug reports, documentation fixes, translations, and code.

## Ground rules

- **Not investment advice.** This tool generates research reports from public
  market data with deterministic rules. Contributions must not add
  future-return claims, buy/sell recommendations, or any trading capability.
- **No secrets, no personal data.** Never commit API keys, tokens, personal
  holdings, local paths, or databases. The repository ships with
  `config.example.json` only; your `config.json` stays local.
- **Deterministic core.** Rule conclusions must stay reproducible from stored
  facts. The optional AI assistant is evidence-bound and read-only; it must
  never write the market database or change rule conclusions.

## Development setup

Requirements: Python 3.10+ (CI covers 3.10 / 3.11 / 3.12). The only
third-party dependencies are `python-docx` and `Pillow`.

```bash
git clone https://github.com/yanyiyangyyy-hash/stock-analysis.git
cd stock-analysis
pip install -r requirements.txt
cp config.example.json config.json
```

## Running the tests

The test suite uses the standard-library `unittest` framework (no pytest):

```bash
python -m unittest discover -s tests -v
```

Please make sure the full suite passes before opening a pull request, and add
tests for new behavior where practical. Tests must not require network access
or real market data.

## Making changes

1. Fork the repository and create a branch from `main`.
2. Keep changes focused — one topic per pull request.
3. Match the existing code style; prefer pure functions in the core modules.
4. Update documentation (`README.md` / `README.zh-CN.md` / `docs/`) when
   behavior changes. Note that `docs/` is currently in Chinese; English
   translations are especially welcome.
5. Describe what changed and why in the pull request, and note how you
   verified it (test run, sample report, etc.).

## Reporting bugs

Use the bug report issue template. Include your Python version, operating
system, the exact command you ran, and the full error output. Please remove
any personal config or holdings information before posting.

## License

By contributing, you agree that your contributions are licensed under the
[MIT License](LICENSE).
