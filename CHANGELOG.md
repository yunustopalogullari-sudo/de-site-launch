# Changelog

This file follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Version numbers follow [Semantic Versioning](https://semver.org/).

Changes to rules are listed with the rule id, because they can change the result for a site that has not changed.

## [Unreleased]

## [0.1.0] - 2026-12-31

First version. Rules last reviewed: 2026-12-31.

### Added

- Command-line tool `site_check.py` for a built folder or a staging or live address. Python 3.10 or newer, standard library only.
- Checks for the Impressum and Datenschutzerklärung: links on every page, placeholder text and, as heuristics, the individual Impressum details.
- Checks for Google Fonts, analytics and advertising trackers, external embeds, public CDNs, unknown third-party hosts, consent tools and cookies.
- Checks for https: redirect, certificate, files requested over http, form targets.
- Checks for the closed EU ODR platform and for references to the replaced laws TMG and TTDSG.
- Shop checks: Widerrufsbelehrung, AGB, shipping and payment information, withdrawal function.
- Accessibility signals and launch hygiene: `lang`, `alt`, form labels, empty links, titles, leftover `noindex`, robots.txt, broken links, favicon, sample text.
- Optional `--browser` mode that records requests and cookies before any click. Needs Playwright.
- Text report, `--json` report and exit codes for use in scripts.
- `rules.json`: every rule with its severity, legal source, link and date.
- Agent skill (`SKILL.md`), manual checklist, and plugin files for Claude Code.
- Tests with local sample sites; no internet needed.
