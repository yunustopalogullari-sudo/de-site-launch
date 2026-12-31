# Contributing

Corrections and small additions are welcome. For anything larger, please open an issue first.

## The one rule

A change to a legal rule needs a link to a **primary source**: a statute portal such as [gesetze-im-internet.de](https://www.gesetze-im-internet.de/), the official gazette, EUR-Lex or a court database. Blog posts, law firm newsletters and generator websites are useful for finding the source, but they are not enough on their own.

If a point is disputed or depends on the individual case, the tool should say so or leave it to the [manual checklist](skills/de-site-launch/reference/checklist.md). It should not report a FAIL.

## Run the tests

```bash
python3 -m unittest discover -s tests -v
```

You need Python 3.10 or newer and nothing else. The browser tests are skipped if Playwright with Chromium is not installed.

One test compares the example in the README with the real output. If you change a text that appears there, run the tool on `tests/fixtures/bad-business` and copy the new output. The picture in `docs/demo.svg` shows parts of the same output and is updated by hand.

## Good first contributions

- **A service or consent tool the check does not know.** Add an entry to `SERVICES` or `CONSENT_TOOLS` in [site_check.py](skills/de-site-launch/scripts/site_check.py), and a test.
- **A page that fools a check.** Add a small HTML sample to the tests that shows the wrong result, with a fix if you have one.
- **A correction with a source.** Rules, sources and dates are in [rules.json](skills/de-site-launch/rules.json).

## Please keep in mind

- The script uses the Python standard library only.
- Sample sites use invented businesses and `.example` addresses. Do not add pages, names or data from real websites.
- Messages say what was found and what the rule says in general. They do not say that a site is legal or illegal.
