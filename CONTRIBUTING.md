# Getting help and contributing

- **Questions and setup help:** [Discussions](https://github.com/leducjjr/export-iphone-messages/discussions)
  (the Q&A category).
- **Something broken:** open a [bug report](https://github.com/leducjjr/export-iphone-messages/issues/new/choose).
- **Ideas:** open a [feature idea](https://github.com/leducjjr/export-iphone-messages/issues/new/choose).
- **Security problems:** report them [privately](https://github.com/leducjjr/export-iphone-messages/security/advisories/new).

## Keep private data out

Everything in Issues and Discussions is public. Exports contain your private messages and other
people's names and phone numbers. Don't post screenshots of your own archive or paste exported
files. Copy the console output and replace names and numbers with `XXX`. To show what a page looks
like, use the made-up demo data from `tests/make_screenshots.py`.

## Changing the code

- `export_iphone_messages.py` stays a single file that uses only Python's standard library (3.9+).
- Run `python tests/smoke_test.py` before sending a pull request, and add a check for what you
  changed. Tests use only the made-up data in `tests/make_mock_backup.py`.
- [`CLAUDE.md`](CLAUDE.md) describes the architecture and the rules the project follows.

By contributing, you agree that your contribution is licensed under the [MIT license](LICENSE).
