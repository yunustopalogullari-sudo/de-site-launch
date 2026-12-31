# de-site-launch

An agent skill and command-line tool that checks the website of a German business for technical problems before it goes live.

[![test](https://github.com/yunustopalogullari-sudo/de-site-launch/actions/workflows/test.yml/badge.svg)](https://github.com/yunustopalogullari-sudo/de-site-launch/actions/workflows/test.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)

![Terminal output of the check on a sample site: 7 FAIL and 13 WARN findings, each with what was found and where](docs/demo.svg)

You built a website for a business in Germany, by hand or with an AI agent, and it is about to go live. Is there an Impressum link on every page? Do the fonts load from Google? Does the YouTube video or the analytics script fire before anyone has agreed to anything? Is the old EU dispute-resolution link still in the footer? These are common reasons for owners to worry about an Abmahnung (a formal warning letter), and most of them can be seen in the HTML before launch.

This repository checks a built site or a staging address for these points. Every legal finding says what was found, where, on which legal source the rule rests and what to do.

> **This is a technical check, not legal advice.** It cannot tell you whether your site meets the law, and it gives no protection against warning letters. A run without FAIL only means that these checks found nothing on the pages that were read. For legal texts and decisions, ask a lawyer or your chamber (IHK/HWK). Rules last reviewed: **2026-12-31**.

## Example

Real output for a deliberately bad sample site in this repository, shortened where marked with `[...]`:

```text
$ python3 skills/de-site-launch/scripts/site_check.py check tests/fixtures/bad-business

de-site-launch 0.1.0 - tests/fixtures/bad-business
Rules last reviewed: 2026-12-31. Method: static. Pages read: 4.

== FAIL - fix before launch (7)

  [FAIL] Impressum link on every page  (impressum.link; legal)
    Found:   No working Impressum link on 1 page(s).
             - /kontakt.html: no link labelled Impressum was found
    Means:   Provider information has to be easy to recognise, directly reachable and permanently
             available. Courts have accepted a path of two clicks and the label "Kontakt" as well;
             this tool only looks for "Impressum", "Imprint" or "Anbieterkennzeichnung", so check by
             hand before treating this as a breach.
    Basis:   § 5 DDG - https://www.gesetze-im-internet.de/ddg/__5.html
    Do:      Put a visible link labelled "Impressum" in the footer of every page and make sure it
             opens a real page.

  [FAIL] No placeholder data in the Impressum  (impressum.placeholder; legal)
    Found:   Placeholder text was found on the Impressum page.
             - /impressum.html: "Max Mustermann"
             - /impressum.html: "Musterstraße 1"
             - /impressum.html: "12345 Musterstadt"
             - /impressum.html: "E-Mail: info@example.com"
    Means:   Sample text was left where the owner's real details belong.
    Basis:   § 5 DDG - https://www.gesetze-im-internet.de/ddg/__5.html
    Do:      Ask the owner for the real details and replace the sample text. Do not guess them.

  [FAIL] Datenschutzerklärung link on every page  (privacy.link; legal)
    Found:   No working Datenschutzerklärung link on 1 page(s).
             - /kontakt.html: no link labelled Datenschutzerklärung was found
    Means:   Visitors have to be able to find the information about how their data is used easily.
    Basis:   Art. 12 Abs. 1, Art. 13 DSGVO - https://eur-lex.europa.eu/eli/reg/2016/679/oj
    Do:      Put a visible link labelled "Datenschutz" or "Datenschutzerklärung" in the footer of
             every page and make sure it opens a real page.

  [FAIL] Google Fonts from Google servers  (thirdparty.google_fonts; legal)
    Found:   Google Fonts is loaded directly by the page.
             - /: <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
             - /: <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;700&display=swap">
    Means:   Every visitor's browser contacts Google for the fonts, which passes on the visitor's IP
             address without consent. A regional court (LG München I, first instance) held this
             unlawful in one case in 2022. The case law is not settled: related questions are
             pending before the EU Court of Justice (referred by the BGH on 28.08.2025, VI ZR
             258/24). Self-hosting avoids the question.
    Basis:   Art. 6 Abs. 1 DSGVO - https://eur-lex.europa.eu/eli/reg/2016/679/oj
    Basis:   LG München I, 20.01.2022, 3 O 17493/20 - https://www.gesetze-bayern.de/Content/Document/Y-300-Z-GRURRS-B-2022-N-612
    Do:      Self-host: download the font files as WOFF2, put them on your own server, declare them
             with @font-face, and delete the fonts.googleapis.com and fonts.gstatic.com references
             including preconnect hints.

  [FAIL] Analytics and advertising trackers before consent  (thirdparty.trackers; legal)
    Found:   Google Analytics is loaded directly by the page.
             - /: <script async src="https://www.googletagmanager.com/gtag/js?id=G-TEST000000">
    Means:   Storing or reading information on the visitor's device needs consent first unless it is
             strictly necessary for the service the visitor asked for.
    Basis:   § 25 TDDDG - https://www.gesetze-im-internet.de/ttdsg/__25.html
    Basis:   Art. 6 Abs. 1 DSGVO - https://eur-lex.europa.eu/eli/reg/2016/679/oj
    Do:      Remove the tracker, or load it only after the visitor has agreed in a consent dialog.

  [FAIL] Consent tool  (consent.tool; legal)
    Found:   Trackers were found, but no consent tool was detected.
             - Trackers: Google Analytics
    Means:   Services that need consent are present, so the visitor has to be asked before they
             load.
    Basis:   § 25 TDDDG - https://www.gesetze-im-internet.de/ttdsg/__25.html
    Basis:   Art. 6 Abs. 1 DSGVO - https://eur-lex.europa.eu/eli/reg/2016/679/oj
    Do:      Remove the trackers, or add a consent dialog that really blocks them until the visitor
             agrees.

  [FAIL] Forms are sent over https  (https.forms; legal)
    Found:   1 form(s) are sent to an http address.
             - /kontakt.html: <form action="http://formular.testwelle.example/send" method="post">
    Means:   What visitors type into the form would be sent unencrypted. The law asks for
             state-of-the-art protection as far as technically possible and economically reasonable,
             and names encryption as one such measure; it does not mention redirects or certificates
             in so many words.
    Basis:   § 19 Abs. 4 TDDDG - https://www.gesetze-im-internet.de/ttdsg/__19.html
    Basis:   Art. 32 Abs. 1 lit. a DSGVO - https://eur-lex.europa.eu/eli/reg/2016/679/oj
    Do:      Change the form action to https.

[...]

  [WARN] External embeds before consent  (thirdparty.embeds; legal)
    Found:   YouTube (youtube-nocookie.com) is loaded directly by the page; the nocookie address
             still contacts Google.
             - /: <iframe width="560" height="315" src="https://www.youtube-nocookie.com/embed/aaaaaaaaaaa" title="Video">
    Means:   The embed contacts another company as soon as the page opens and may store or read data
             on the device.
    Basis:   § 25 TDDDG - https://www.gesetze-im-internet.de/ttdsg/__25.html
    Basis:   Art. 6 Abs. 1 DSGVO - https://eur-lex.europa.eu/eli/reg/2016/679/oj
    Do:      Use click-to-load: show a local preview image with a short notice and create the iframe
             or script only after the click. Or link to the service instead.

[...]

  [WARN] Reference to the closed EU ODR platform  (odr.link; legal)
    Found:   A reference to the EU ODR platform was found.
             - /impressum.html: <a href="https://ec.europa.eu/consumers/odr">
    Means:   The EU platform for online dispute resolution has been shut down: new complaints ended
             on 2025-03-20 and its legal basis was repealed with effect from 2025-07-20.
    Basis:   Regulation (EU) 2024/3228, Art. 1 and 2 - https://eur-lex.europa.eu/eli/reg/2024/3228/oj
    Do:      Remove the link and the sentence around it. Keep a separate statement about consumer
             arbitration under § 36 VSBG if there is one.

[...]

Summary: 7 FAIL, 13 WARN, 5 MANUAL, 4 INFO, 4 PASS.
Technical pre-check only. Not legal advice. Nur technische Vorprüfung. Keine Rechtsberatung.
```

## What it checks

| Check | Result if not met | Legal basis |
|---|---|---|
| Impressum link on every page, and it opens | FAIL | [§ 5 DDG](https://www.gesetze-im-internet.de/ddg/__5.html) |
| Impressum: placeholder text | FAIL | § 5 DDG |
| Impressum: only an image, no readable text | WARN (heuristic) | § 5 DDG |
| Impressum: name, address, e-mail, second contact channel, USt-IdNr./W-IdNr., register entry, representative | WARN (heuristic) | § 5 Abs. 1 DDG, [§ 5a GmbHG](https://www.gesetze-im-internet.de/gmbhg/__5a.html) for the UG suffix |
| Datenschutzerklärung link on every page, and it opens | FAIL | [Art. 12, 13 DSGVO](https://eur-lex.europa.eu/eli/reg/2016/679/oj) |
| Detected services that the Datenschutzerklärung does not name | WARN | Art. 13 DSGVO |
| Google Fonts loaded from Google | FAIL | Art. 6 DSGVO, [LG München I, 3 O 17493/20](https://www.gesetze-bayern.de/Content/Document/Y-300-Z-GRURRS-B-2022-N-612) (first instance; the case law is not settled) |
| Analytics and advertising trackers before consent, or without a consent tool | FAIL | [§ 25 TDDDG](https://www.gesetze-im-internet.de/ttdsg/__25.html), Art. 6 DSGVO |
| YouTube (also youtube-nocookie.com), Vimeo, Google Maps, reCAPTCHA, social embeds | WARN | § 25 TDDDG, Art. 6 DSGVO |
| Known tracking cookies before consent | FAIL | § 25 TDDDG |
| Public CDNs, unknown third-party hosts | INFO / WARN | Art. 13 DSGVO |
| Site only served over http, invalid or expired certificate, forms sent to an http address | FAIL | [§ 19 Abs. 4 TDDDG](https://www.gesetze-im-internet.de/ttdsg/__19.html), Art. 32 DSGVO |
| https works but http does not redirect to it, files requested over http | WARN | § 19 Abs. 4 TDDDG, Art. 32 DSGVO |
| Link or reference to the closed EU ODR platform | WARN | [Regulation (EU) 2024/3228](https://eur-lex.europa.eu/eli/reg/2024/3228/oj) |
| References to TMG or TTDSG | WARN | replaced by DDG and TDDDG |
| Shops: Widerrufsbelehrung, AGB, shipping and payment information | WARN | [§ 312d](https://www.gesetze-im-internet.de/bgb/__312d.html), [§ 312j BGB](https://www.gesetze-im-internet.de/bgb/__312j.html), [Art. 246a EGBGB](https://www.gesetze-im-internet.de/bgbeg/art_246a__1.html), [§ 6 PAngV](https://www.gesetze-im-internet.de/pangv_2022/) |
| Shops: withdrawal function ("Vertrag widerrufen") | WARN | [§ 356a BGB](https://www.gesetze-im-internet.de/bgb/__356a.html) |
| Accessibility signals: `lang`, `alt`, form labels, empty links; for shops, a link to accessibility information | WARN | [BFSG](https://www.gesetze-im-internet.de/bfsg/__1.html), only where it applies |
| Launch hygiene: titles, leftover `noindex`, robots.txt, broken links, favicon, sample text | WARN | none, not a legal matter |

All rules are in one file, [rules.json](skills/de-site-launch/rules.json), each with source link and date.

## What it cannot check

- Whether the Impressum details are true, or whether the Datenschutzerklärung, AGB or Widerrufsbelehrung are correct. It only looks for links, patterns and service names.
- Whether the consent dialog is fair, for example whether rejecting is as easy as accepting. It tells you to look.
- The checkout: order button, order summary and price display need a real walk through an order.
- Whether an exemption applies to the business, such as the one for micro-enterprises in the BFSG.
- Accessibility as a whole. It reports a few signals and is not a WCAG audit.
- In static mode: anything that scripts load later. Trackers inside a JavaScript bundle or started through a tag manager are invisible without `--browser`. The report says which method was used.
- Data that scripts keep in the browser other than cookies, such as localStorage.
- Links hidden by a stylesheet, content behind a login, and pages beyond `--max-pages`.
- Services missing from its built-in table are listed as unknown hosts.

The points for a person are in the [manual checklist](skills/de-site-launch/reference/checklist.md).

## Install

**Claude Code**

```text
/plugin marketplace add yunustopalogullari-sudo/de-site-launch
/plugin install de-site-launch@de-site-launch
```

**Any other agent, or by hand:** copy the folder `skills/de-site-launch` into your agent's skills folder, for example `~/.claude/skills/`.

**Command line only:** clone the repository and run the script with Python 3.10 or newer. There is nothing to install.

## Usage

Use it only on sites that you own or are building.

Do not use this tool to scan other people's websites in order to send warning letters or claims. A German court has treated crawler-based mass warnings as an abuse of rights ([LG München I, 30.03.2023, 4 O 13063/22](https://www.gesetze-bayern.de/Content/Document/Y-300-Z-GRURRS-B-2023-N-6354)). The tool does not treat robots.txt as an access rule, because it is meant for your own site; do not run it against a site without the operator's permission.

```bash
cd skills/de-site-launch/scripts

# the built files, before upload
python3 site_check.py check ./path/to/dist

# a staging or live address
python3 site_check.py check https://staging.example.org
```

| Option | Meaning |
|---|---|
| `--max-pages 15` | Number of pages to read. Legal pages are read first. |
| `--type auto\|business\|shop` | `shop` forces the shop checks, `business` switches them off |
| `--browser` | Also opens the pages in Chromium and records requests and cookies before any click. Needs [Playwright](https://playwright.dev/python/); without it, the check continues in static mode and says so. |
| `--delay 1.0` | Seconds between requests |
| `--json` | Report as JSON |

The tool sends GET requests to the one host you name, identifies itself as `de-site-launch-check/0.1.0`, and skips links that look like logout or add-to-basket. Only with `--browser` are third-party hosts contacted, because the browser loads the page the way a visitor's browser would.

| Exit code | Meaning |
|---|---|
| 0 | No FAIL |
| 2 | At least one FAIL |
| 1 | Wrong usage, or the site could not be opened |

## JSON output

`--json` prints one object:

```text
tool, version, target, checked_at, rules_last_reviewed
mode                "url" or "folder"
method              "static" or "browser"
type                {requested, detected}
pages               [{url, status}]
third_parties       [{name, category, hosts, pages}]
cookies             [{name, domain, lifetime_days, party, tracking}]
consent_tools       [name]
findings            [{id, area, status, title, summary, evidence, meaning,
                      legal_basis: [{text, url}], effective, fix, how_checked}]
summary             {fail, warn, manual, info, pass}
exit_code, disclaimer
```

`status` is FAIL, WARN, MANUAL, INFO or PASS. `area` is `legal`, `accessibility`, `hygiene` or `scan`. `how_checked` is `automatic`, `heuristic` or `manual`. `effective` is a date or null. The same `id` can occur more than once, for example once per tracker.

## Symptoms this addresses

- "Impressum fehlt", "Impressum Pflicht Website", "Impressum nicht erreichbar"
- "Abmahnung Google Fonts", "Google Fonts lokal einbinden"
- "DSGVO Check Website", "Datenschutzerklärung fehlt", "Cookie-Banner Pflicht"
- "YouTube DSGVO-konform einbinden", "Google Maps ohne Einwilligung"
- "OS-Plattform Link entfernen", "Widerrufsbutton Pflicht", "BFSG Website prüfen"
- "website for a German business", "do I need an Impressum", "launch checklist Germany"
- "is my site ready to go live", "GDPR check for a static site", "AI-built website legal pages missing"

## What changed recently

Many articles and templates are older than these changes:

- **TMG is now DDG.** Since 2024-05-14 the Impressum duty is in § 5 DDG. The TMG was [repealed](https://www.recht.bund.de/bgbl/1/2024/149/VO.html).
- **TTDSG is now TDDDG.** The cookie rule is § 25 TDDDG. It was renamed by the same act.
- **The EU ODR platform is closed.** New complaints ended on 2025-03-20 and the underlying regulation was repealed with effect from 2025-07-20. Remove the link. The separate statement under [§ 36 VSBG](https://www.gesetze-im-internet.de/vsbg/__36.html) still exists.
- **Withdrawal function.** Since [2026-06-19](https://www.recht.bund.de/bgbl/1/2026/28/VO.html), § 356a BGB requires a function labelled "Vertrag widerrufen" or similar for distance contracts that consumers conclude through an online interface and that carry a right of withdrawal.
- **BFSG.** It covers e-commerce services for consumers provided after 2025-06-28. Micro-enterprises that offer or provide services are exempt: fewer than ten people, and either at most EUR 2 million annual turnover or at most EUR 2 million balance sheet total.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The tests use sample sites on 127.0.0.1 and need no internet. The browser tests are skipped if Playwright is not installed.

## Corrections

Law changes, and the rules will age. If one is wrong or outdated, please open an issue with a link to the primary source: the law, the official gazette or the court decision. Reports of missing services and false findings are welcome too, ideally with a small HTML sample. [CONTRIBUTING.md](CONTRIBUTING.md) says how, and [CHANGELOG.md](CHANGELOG.md) lists what changed. For security problems, see [SECURITY.md](SECURITY.md).

## Disclaimer

This project is a technical check. It is not legal advice, does not replace a lawyer and gives no guarantee against warning letters or claims. The rules were last reviewed on 2026-12-31 and may be incomplete or outdated.

Findings come from fixed pattern rules and describe the law in general terms. They are not an assessment of your individual case. If you run this check for a client, what you tell the client is your own statement; in Germany, legal advice on someone else's individual case is reserved to lawyers and other authorised persons (Rechtsdienstleistungsgesetz).

## License

[MIT](LICENSE)
