"""Tests for site_check.py. No internet: every site is served from 127.0.0.1 or read from a folder."""

import contextlib
import http.server
import io
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "de-site-launch" / "scripts" / "site_check.py"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(SCRIPT.parent))

import site_check  # noqa: E402

CMP = '<script id="Cookiebot" src="https://consent.cookiebot.com/uc.js"></script>'
GTAG = '<script async src="https://www.googletagmanager.com/gtag/js?id=G-TEST000000"></script>'
GTM = ("<script>(function(w,d,s,l,i){w[l]=w[l]||[];var j=d.createElement(s);"
       "j.src='https://www.googletagmanager.com/gtm.js?id='+i;d.head.appendChild(j);})"
       "(window,document,'script','dataLayer','GTM-TEST');</script>")
YOUTUBE = '<iframe title="Video" src="https://www.youtube-nocookie.com/embed/aaaaaaaaaaa"></iframe>'


class Server:
    """Serves a folder on 127.0.0.1 and remembers the requested paths."""

    def __init__(self, folder, headers=(), routes=None):
        self.paths = paths = []
        routes = routes or {}

        class Handler(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=str(folder), **kwargs)

            def do_GET(self):
                paths.append(self.path)
                if self.path in routes:
                    status, extra, body = routes[self.path]
                    self.send_response(status)
                    for key, value in extra:
                        self.send_header(key, value)
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    super().do_GET()

            def end_headers(self):
                for key, value in headers:
                    self.send_header(key, value)
                super().end_headers()

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_port
        self.url = f"http://127.0.0.1:{self.port}/"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


class Base(unittest.TestCase):
    def site(self, fixture="clean", **changes):
        """Copy a fixture; changes: file stem -> list of (old, new) or a full replacement string."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name) / "site"
        shutil.copytree(FIXTURES / fixture, folder)
        for stem, change in changes.items():
            path = folder / f"{stem}.html"
            if isinstance(change, str):
                path.write_text(change, encoding="utf-8")
                continue
            text = path.read_text(encoding="utf-8")
            for old, new in change:
                self.assertIn(old, text)
                text = text.replace(old, new)
            path.write_text(text, encoding="utf-8")
        return folder

    def check(self, target, **options):
        options.setdefault("delay", 0)
        return site_check.run_check(str(target), **options)

    def get(self, report, rule_id):
        return [f for f in report["findings"] if f["id"] == rule_id]

    def assertStatus(self, report, rule_id, status, contains=""):
        found = self.get(report, rule_id)
        self.assertTrue(found, f"{rule_id} is not in the report")
        self.assertIn(status, [f["status"] for f in found], found)
        if contains:
            text = " ".join(f["summary"] + " " + " ".join(f["evidence"]) for f in found)
            self.assertIn(contains, text)

    def head(self, html):
        return [("</head>", html + "</head>")]

    def body(self, html):
        return [("</main>", html + "</main>")]


class CleanSite(Base):
    def test_no_fail_and_no_warn_over_http(self):
        with Server(FIXTURES / "clean") as server:
            report = self.check(server.url)
        self.assertEqual([f for f in report["findings"] if f["status"] in ("FAIL", "WARN")], [])
        self.assertEqual(report["exit_code"], 0)
        self.assertEqual(len(report["pages"]), 5)

    def test_no_fail_and_no_warn_from_folder(self):
        report = self.check(FIXTURES / "clean")
        self.assertEqual([f for f in report["findings"] if f["status"] in ("FAIL", "WARN")], [])
        self.assertEqual(report["mode"], "folder")


class Impressum(Base):
    LINK = '<a href="/impressum.html">Impressum</a> '

    def test_link_missing_on_one_page(self):
        report = self.check(self.site(leistungen=[(self.LINK, "")]))
        self.assertStatus(report, "impressum.link", "FAIL", "/leistungen.html")
        self.assertEqual(report["exit_code"], 2)

    def test_link_goes_nowhere(self):
        report = self.check(self.site(index=[("/impressum.html", "#")]))
        self.assertStatus(report, "impressum.link", "FAIL", "no target")

    def test_target_missing(self):
        folder = self.site()
        (folder / "impressum.html").unlink()
        self.assertStatus(self.check(folder), "impressum.link", "FAIL", "404")

    def test_hidden_link_does_not_count(self):
        hidden = self.LINK.replace("<a ", '<a style="display:none" ')
        report = self.check(self.site(index=[(self.LINK, hidden)]))
        self.assertStatus(report, "impressum.link", "FAIL")

    def test_unclear_label_is_a_warning(self):
        report = self.check(self.site(index=[(">Impressum<", ">Legal<")]))
        self.assertStatus(report, "impressum.link", "WARN", "Legal")

    def test_section_on_the_same_page(self):
        text = (FIXTURES / "clean" / "impressum.html").read_text(encoding="utf-8")
        section = text.split("<main>")[1].split("</main>")[0]
        report = self.check(self.site(
            index=[("/impressum.html", "#imprint"),
                   ("</main>", f'<section id="imprint">{section}</section></main>')],
        ), max_pages=1)
        self.assertStatus(report, "impressum.address", "PASS")

    def test_placeholder(self):
        for sample in ("Max Mustermann", "Musterstraße 1", "Lorem ipsum dolor", "info@example.com",
                       "[Ihre Adresse]", "{{ company }}"):
            with self.subTest(sample):
                report = self.check(self.site(impressum=self.body(f"<p>{sample}</p>")))
                self.assertStatus(report, "impressum.placeholder", "FAIL")

    def test_image_only(self):
        page = ('<html lang="de"><title>Impressum</title><body><main><img src="/assets/icon.svg" alt="">'
                '</main><footer><a href="/impressum.html">Impressum</a> '
                '<a href="/datenschutz.html">Datenschutz</a></footer></body></html>')
        self.assertStatus(self.check(self.site(impressum=page)), "impressum.readable", "WARN", "<img")
        self.assertEqual(self.check(self.site(impressum=page))["exit_code"], 0)

    def test_missing_details_are_warnings(self):
        cases = {
            "impressum.address": ("10999 Berlin", ""),
            "impressum.second_contact": ("Telefon: +49 30 23125001", ""),
            "impressum.vat_id": ("USt-IdNr.: DE 000 000 000", ""),
            "impressum.register": ("Amtsgericht Charlottenburg, HRB 000001", ""),
            "impressum.representative": ("Geschäftsführerin: Ada Fichtner", ""),
        }
        for rule_id, change in cases.items():
            with self.subTest(rule_id):
                report = self.check(self.site(impressum=[change]))
                self.assertStatus(report, rule_id, "WARN", "heuristic")
                self.assertEqual(report["exit_code"], 0)
        report = self.check(self.site(impressum=[(
            '<a href="mailto:kontakt@blaukiefer.example">kontakt@blaukiefer.example</a>', "")]))
        self.assertStatus(report, "impressum.email", "WARN")
        for rule_id in (*cases, "impressum.email", "impressum.name"):
            self.assertStatus(self.check(FIXTURES / "clean"), rule_id, "PASS")

    def test_sole_trader_needs_no_register(self):
        report = self.check(self.site(impressum=[
            ("Testbetrieb Blaukiefer GmbH<br>", "Ada Fichtner<br>"),
            ("Geschäftsführerin: Ada Fichtner", ""), ("Amtsgericht Charlottenburg, HRB 000001<br>", "")]))
        self.assertStatus(report, "impressum.name", "PASS", "Ada Fichtner")
        self.assertEqual(self.get(report, "impressum.register"), [])

    def test_ug_suffix(self):
        for name, status in (("Blaukiefer UG", "WARN"), ("Blaukiefer UG (haftungsbeschränkt)", "PASS")):
            report = self.check(self.site(impressum=[("Testbetrieb Blaukiefer GmbH", name)]))
            self.assertStatus(report, "impressum.ug_suffix", status)


class Privacy(Base):
    def test_link_missing(self):
        link = ' <a href="/datenschutz.html">Datenschutzerklärung</a>'
        self.assertStatus(self.check(self.site(kontakt=[(link, "")])), "privacy.link", "FAIL", "/kontakt")

    def test_services_named_or_not(self):
        report = self.check(self.site(index=self.body(YOUTUBE)))
        self.assertStatus(report, "privacy.services_named", "WARN", "YouTube")
        report = self.check(self.site(index=self.body(YOUTUBE),
                                      datenschutz=self.body("<p>Wir binden Videos von YouTube ein.</p>")))
        self.assertStatus(report, "privacy.services_named", "PASS")

    def test_placeholder(self):
        report = self.check(self.site(datenschutz=self.body("<p>Muster GmbH</p>")))
        self.assertStatus(report, "privacy.placeholder", "FAIL")


class ThirdParties(Base):
    FONT = '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter">'

    def test_google_fonts_link(self):
        report = self.check(self.site(index=self.head(self.FONT)))
        self.assertStatus(report, "thirdparty.google_fonts", "FAIL", "fonts.googleapis.com")
        self.assertStatus(self.check(FIXTURES / "clean"), "thirdparty.google_fonts", "PASS")

    def test_google_fonts_inside_css_and_nested_import(self):
        folder = self.site()
        (folder / "assets" / "style.css").write_text('@import "more.css";', encoding="utf-8")
        (folder / "assets" / "more.css").write_text(
            "@font-face{font-family:x;src:url(https://fonts.gstatic.com/s/x.woff2)}", encoding="utf-8")
        self.assertStatus(self.check(folder), "thirdparty.google_fonts", "FAIL", "/assets/more.css")

    def test_commented_out_css_is_ignored(self):
        folder = self.site()
        (folder / "assets" / "style.css").write_text(
            "/* @import url(https://fonts.googleapis.com/css2?family=X); */", encoding="utf-8")
        self.assertStatus(self.check(folder), "thirdparty.google_fonts", "PASS")

    def test_preconnect_only(self):
        hint = '<link rel="preconnect" href="https://fonts.gstatic.com">'
        self.assertStatus(self.check(self.site(index=self.head(hint))),
                          "thirdparty.google_fonts", "WARN", "preconnect")

    def test_analytics_without_consent_tool(self):
        for code, name in ((GTAG, "Google Analytics"), (GTM, "Google Tag Manager")):
            with self.subTest(name):
                report = self.check(self.site(index=self.head(code)))
                self.assertStatus(report, "thirdparty.trackers", "FAIL", name)
                self.assertStatus(report, "consent.tool", "FAIL", name)

    def test_analytics_with_consent_tool(self):
        report = self.check(self.site(index=self.head(CMP + GTAG)))
        self.assertStatus(report, "consent.tool", "INFO", "Cookiebot")
        self.assertStatus(report, "thirdparty.trackers", "WARN", "--browser")
        self.assertStatus(report, "consent.quality", "MANUAL")
        self.assertEqual(report["consent_tools"], ["Cookiebot"])

    def test_held_back_script(self):
        code = CMP + GTAG.replace("<script ", '<script type="text/plain" ')
        report = self.check(self.site(index=self.head(code)))
        self.assertStatus(report, "thirdparty.trackers", "INFO", "held back")

    def test_link_to_a_service_is_not_a_request(self):
        report = self.check(self.site(index=self.body(
            '<a href="https://www.youtube.com/watch?v=x">Video</a>'
            '<a href="https://www.google.com/maps/place/x">Karte</a>')))
        self.assertStatus(report, "thirdparty.embeds", "PASS")
        self.assertEqual(report["third_parties"], [])

    def test_embeds(self):
        cases = {
            YOUTUBE: "nocookie address still contacts Google",
            '<iframe src="https://www.google.com/maps/embed?pb=1"></iframe>': "Google Maps",
            '<iframe src="https://player.vimeo.com/video/1"></iframe>': "Vimeo",
            '<script src="https://www.google.com/recaptcha/api.js"></script>': "reCAPTCHA",
        }
        for code, name in cases.items():
            with self.subTest(name):
                report = self.check(self.site(index=self.body(code)))
                self.assertStatus(report, "thirdparty.embeds", "WARN", name)
                self.assertEqual(report["exit_code"], 0)

    def test_click_to_load_embed(self):
        code = ('<iframe data-src="https://www.youtube-nocookie.com/embed/x"></iframe>'
                '<script>b.onclick = () => { f.src = "https://www.youtube-nocookie.com/embed/x"; }</script>')
        report = self.check(self.site(index=self.body(code)))
        self.assertStatus(report, "thirdparty.embeds", "INFO", "held back")

    def test_cdn_and_unknown_host(self):
        code = ('<script src="https://cdn.jsdelivr.net/npm/x"></script>'
                '<script src="https://widget.unbekannt.example/w.js"></script>')
        report = self.check(self.site(index=self.head(code)))
        self.assertStatus(report, "thirdparty.cdn", "INFO", "jsDelivr")
        self.assertStatus(report, "thirdparty.unknown", "WARN", "widget.unbekannt.example")

    def test_static_limit_is_stated(self):
        self.assertStatus(self.check(FIXTURES / "clean"), "scan.method", "INFO", "Static check only")

    def test_javascript_page_is_not_judged(self):
        page = '<html lang="de"><title>App</title><body><div id="root"></div><script src="/a.js"></script>'
        report = self.check(self.site(index=page))
        self.assertStatus(report, "scan.js_rendered", "WARN")
        self.assertStatus(report, "impressum.link", "WARN", "JavaScript")
        self.assertStatus(report, "thirdparty.google_fonts", "INFO", "cannot be judged")


class Cookies(Base):
    def test_tracking_and_other_cookies(self):
        headers = [("Set-Cookie", "_ga=1; Max-Age=63072000"), ("Set-Cookie", "session=1; HttpOnly")]
        with Server(FIXTURES / "clean", headers) as server:
            report = self.check(server.url)
        self.assertStatus(report, "cookies.tracking", "FAIL", "_ga (first party, 127.0.0.1, lifetime: 730")
        self.assertStatus(report, "cookies.other", "INFO", "session")
        self.assertEqual({c["name"]: c["tracking"] for c in report["cookies"]},
                         {"_ga": True, "session": False})

    def test_no_cookies(self):
        with Server(FIXTURES / "clean") as server:
            report = self.check(server.url)
        self.assertStatus(report, "cookies.tracking", "PASS")
        self.assertEqual(report["cookies"], [])


class Https(Base):
    def test_http_form_action(self):
        folder = self.site(kontakt=[('action="/senden"', 'action="http://forms.blaukiefer.example/x"')])
        self.assertStatus(self.check(folder), "https.forms", "FAIL", "http://forms.blaukiefer.example")
        self.assertStatus(self.check(FIXTURES / "clean"), "https.forms", "PASS")

    def test_mixed_content(self):
        image = '<img alt="" src="http://bilder.blaukiefer.example/a.jpg">'
        report = self.check(self.site(index=self.body(image)))
        self.assertStatus(report, "https.mixed_content", "WARN")
        self.assertEqual(report["exit_code"], 0)
        self.assertStatus(self.check(FIXTURES / "clean"), "https.mixed_content", "PASS")

    def test_redirect(self):
        for location, status in (("https://127.0.0.1/", "PASS"), ("http://127.0.0.1/x", "WARN")):
            with Server(FIXTURES / "clean", routes={"/": (301, [("Location", location)], b"")}) as server:
                self.assertEqual(site_check.check_http_redirect("127.0.0.1", 5, server.port)[0], status)
        with Server(FIXTURES / "clean") as server:
            self.assertEqual(site_check.check_http_redirect("127.0.0.1", 5, server.port)[0], "WARN")

    def test_served_over_http(self):
        """Only http is a FAIL; http next to a working https address is a WARN."""
        rules, _ = site_check.load_rules()
        for works, status in ((False, "FAIL"), (True, "WARN")):
            with self.subTest(https_works=works):
                source = SimpleNamespace(mode="url", start="http://blaukiefer.example/", timeout=5,
                                         own_hosts={"blaukiefer.example"})
                site = SimpleNamespace(source=source, pages=[],
                                       first_response=site_check.Response(source.start, 200))
                checker = site_check.Checker(site, rules)
                with mock.patch.object(site_check, "https_works", return_value=works) as probe:
                    checker.https()
                probe.assert_called_once_with("blaukiefer.example", 5)
                found = [f["status"] for f in checker.findings if f["id"] == "https.redirect"]
                self.assertEqual(found, [status])

    def test_certificate_expiry(self):
        now = time.mktime((2026, 12, 31, 12, 0, 0, 0, 0, 0))
        for date, status in (("Dec 31 12:00:00 2027 GMT", "PASS"), ("Jan 10 12:00:00 2027 GMT", "WARN"),
                             ("Dec  1 12:00:00 2026 GMT", "FAIL")):
            self.assertEqual(site_check.judge_expiry(date, now)[0], status)

    def openssl(self, *args):
        subprocess.run(["openssl", *map(str, args)], check=True, capture_output=True)

    def tls_server(self, folder, cert, key):
        server = Server(folder)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.httpd.socket = context.wrap_socket(server.httpd.socket, server_side=True)
        return server

    @unittest.skipUnless(shutil.which("openssl"), "openssl is needed to create test certificates")
    def test_self_signed_certificate(self):
        folder = self.site()
        key, cert = folder.parent / "k.txt", folder.parent / "c.txt"
        self.openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "90",
                     "-subj", "/CN=127.0.0.1", "-keyout", key, "-out", cert)
        with self.tls_server(folder, cert, key) as server:
            report = self.check(f"https://127.0.0.1:{server.port}/")
            self.assertFalse(site_check.https_works("127.0.0.1", 5, server.port))
        self.assertStatus(report, "https.certificate", "FAIL")
        self.assertStatus(report, "https.hsts", "INFO")
        self.assertEqual(len(report["pages"]), 5)  # the pages are read all the same

    @unittest.skipUnless(shutil.which("openssl"), "openssl is needed to create test certificates")
    def test_unknown_issuer_then_trusted(self):
        folder = self.site()
        tmp = folder.parent
        (tmp / "ext.txt").write_text("subjectAltName=IP:127.0.0.1\nauthorityKeyIdentifier=keyid\n")
        self.openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "90", "-subj", "/CN=Test CA",
                     "-keyout", tmp / "cak.txt", "-out", tmp / "ca.txt")
        self.openssl("req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=127.0.0.1",
                     "-keyout", tmp / "k.txt", "-out", tmp / "r.txt")
        self.openssl("x509", "-req", "-in", tmp / "r.txt", "-CA", tmp / "ca.txt", "-CAkey", tmp / "cak.txt",
                     "-set_serial", "7", "-days", "60", "-extfile", tmp / "ext.txt", "-out", tmp / "c.txt")
        with self.tls_server(folder, tmp / "c.txt", tmp / "k.txt") as server:
            self.assertEqual(site_check.check_certificate("127.0.0.1", server.port, 5)[0], "WARN")
            with mock.patch.dict(os.environ, {"SSL_CERT_FILE": str(tmp / "ca.txt")}):
                report = self.check(f"https://127.0.0.1:{server.port}/")
                self.assertTrue(site_check.https_works("127.0.0.1", 5, server.port))
        self.assertStatus(report, "https.certificate", "PASS", "days")
        self.assertFalse(site_check.https_works("127.0.0.1", 1, server.port))  # nothing answers any more


class OutdatedText(Base):
    def test_odr(self):
        link = '<a href="https://ec.europa.eu/consumers/odr/">Plattform</a>'
        report = self.check(self.site(impressum=self.body(link)))
        self.assertStatus(report, "odr.link", "WARN", "ec.europa.eu/consumers/odr")
        report = self.check(self.site(impressum=self.body("<p>Zur OS-Plattform der EU</p>")))
        self.assertStatus(report, "odr.link", "WARN")
        self.assertStatus(self.check(FIXTURES / "clean"), "odr.link", "PASS")

    def test_old_laws(self):
        report = self.check(self.site(impressum=self.body("<p>Angaben gemäß § 5 TMG</p>"),
                                      datenschutz=self.body("<p>§ 25 Abs. 1 TTDSG</p>")))
        self.assertStatus(report, "text.outdated_law", "WARN", "§ 5 TMG")
        self.assertStatus(report, "text.outdated_law", "WARN", "TTDSG")
        self.assertStatus(self.check(FIXTURES / "clean"), "text.outdated_law", "PASS")


class Shop(Base):
    RULES = ("shop.withdrawal_info", "shop.terms", "shop.shipping", "shop.payment",
             "shop.withdrawal_function", "a11y.statement")

    def test_missing_information(self):
        report = self.check(FIXTURES / "shop-bad")
        self.assertEqual(report["type"]["detected"], "shop")
        for rule_id in self.RULES:
            self.assertStatus(report, rule_id, "WARN")
        for rule_id in ("shop.order_button", "shop.prices"):
            self.assertStatus(report, rule_id, "MANUAL")

    def test_complete_information(self):
        report = self.check(FIXTURES / "shop-good")
        for rule_id in self.RULES:
            self.assertStatus(report, rule_id, "PASS")
        self.assertEqual([f for f in report["findings"] if f["status"] in ("FAIL", "WARN")], [])

    def test_withdrawal_information_is_not_the_withdrawal_function(self):
        folder = self.site("shop-good")
        for path in folder.glob("*.html"):
            text = path.read_text(encoding="utf-8")
            path.write_text(text.replace('<a href="/widerrufen.html">Vertrag widerrufen</a>', ""),
                            encoding="utf-8")
        report = self.check(folder)
        self.assertStatus(report, "shop.withdrawal_info", "PASS")
        self.assertStatus(report, "shop.withdrawal_function", "WARN")

    def test_type_option(self):
        self.assertEqual(self.get(self.check(FIXTURES / "shop-bad", site_type="business"), "shop.terms"), [])
        self.assertStatus(self.check(FIXTURES / "clean", site_type="shop"), "shop.terms", "WARN")

    def test_menu_prices_are_not_a_shop(self):
        report = self.check(self.site(index=self.body("<p>Suppe 6,50 €</p><p>Pizza 9,90 €</p>")))
        self.assertEqual(report["type"]["detected"], "business")

    def test_product_data_and_booking(self):
        data = '<script type="application/ld+json">{"@type": "Product", "name": "x"}</script>'
        self.assertEqual(self.check(self.site(index=self.head(data)))["type"]["detected"], "shop")
        report = self.check(self.site(index=self.body("<button>Termin buchen</button>")))
        self.assertStatus(report, "shop.booking", "MANUAL")

    def test_subscription(self):
        folder = self.site("shop-bad", index=self.body("<p>Abo, 9,90 € pro Monat</p>"))
        self.assertStatus(self.check(folder), "shop.cancellation", "MANUAL")


class AccessibilityAndHygiene(Base):
    def test_signals(self):
        cases = {
            "a11y.lang": [('<html lang="de">', "<html>")],
            "a11y.images_alt": self.body('<img src="/assets/icon.svg">'),
            "a11y.form_labels": self.body('<input name="x" placeholder="Name">'),
            "a11y.empty_links": self.body('<a href="/kontakt.html"><i class="icon"></i></a>'),
            "hygiene.title": [("<title>Testbetrieb Blaukiefer – Möbel nach Maß</title>",
                               "<title>Vite App</title>")],
            "hygiene.noindex": self.head('<meta name="robots" content="noindex, nofollow">'),
            "hygiene.broken_links": self.body('<a href="/gibt-es-nicht.html">Mehr</a>'),
            "hygiene.sample_text": self.body("<p>Lorem ipsum dolor sit amet</p>"),
        }
        clean = self.check(FIXTURES / "clean")
        for rule_id, change in cases.items():
            with self.subTest(rule_id):
                self.assertStatus(self.check(self.site(index=change)), rule_id, "WARN")
                self.assertNotIn("WARN", [f["status"] for f in self.get(clean, rule_id)])

    def test_missing_title_and_favicon(self):
        folder = self.site()
        for path in folder.glob("*.html"):
            text = path.read_text(encoding="utf-8")
            path.write_text(text.replace('<link rel="icon" href="/assets/icon.svg">', ""), encoding="utf-8")
        report = self.check(folder)
        self.assertStatus(report, "hygiene.favicon", "WARN")
        report = self.check(self.site(kontakt=[("<title>Kontakt – Testbetrieb Blaukiefer</title>", "")]))
        self.assertStatus(report, "hygiene.title", "WARN", "/kontakt.html: no title")

    def test_noindex_header_and_robots_txt(self):
        folder = self.site()
        (folder / "robots.txt").write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")
        with Server(folder, [("X-Robots-Tag", "noindex")]) as server:
            report = self.check(server.url)
        self.assertStatus(report, "hygiene.noindex", "WARN")
        self.assertStatus(report, "hygiene.robots_txt", "WARN")
        self.assertFalse(site_check.robots_blocks_all("User-agent: BadBot\nDisallow: /\n"))
        self.assertFalse(site_check.robots_blocks_all("User-agent: *\nDisallow: /admin\n"))

    def test_bfsg_is_a_question(self):
        self.assertStatus(self.check(FIXTURES / "clean"), "a11y.bfsg_scope", "MANUAL")


class Crawler(Base):
    def test_max_pages(self):
        links = "".join(f'<a href="/p{i}.html">Seite {i}</a>' for i in range(30))
        folder = self.site(index=self.body(links))
        for i in range(30):
            shutil.copy(folder / "leistungen.html", folder / f"p{i}.html")
        with Server(folder) as server:
            report = self.check(server.url, max_pages=6)
        read = [p for p in server.paths if p.endswith((".html", "/"))]
        self.assertEqual(len(read), 6)
        self.assertEqual(len(report["pages"]), 6)
        self.assertIn("/impressum.html", read)  # legal pages come first
        self.assertStatus(report, "scan.method", "INFO", "not read")

    def test_same_host_only(self):
        with Server(FIXTURES / "clean") as other:
            folder = self.site(index=self.body(
                f'<a href="http://localhost:{other.port}/">Andere Seite</a>'
                f'<a href="{other.url}">Anderer Port</a>'
                f'<img alt="" src="http://localhost:{other.port}/a.png">'))
            with Server(folder, routes={"/weg.html": (302, [("Location", f"http://localhost:{other.port}/")],
                                                      b"")}) as server:
                (folder / "leistungen.html").write_text('<a href="/weg.html">Weg</a>', encoding="utf-8")
                self.check(server.url)
            self.assertEqual(other.paths, [])
            self.assertIn("/weg.html", server.paths)

    def test_start_redirect_to_other_host_is_an_error(self):
        with Server(FIXTURES / "clean", routes={
                "/": (301, [("Location", "http://localhost:9/")], b"")}) as server:
            with self.assertRaisesRegex(site_check.CheckError, "another host"):
                self.check(server.url)

    def test_skips_links_with_side_effects(self):
        folder = self.site(index=self.body('<a href="/logout">Abmelden</a><a href="/?add-to-cart=1">+</a>'))
        with Server(folder) as server:
            self.check(server.url)
        self.assertFalse([p for p in server.paths if "logout" in p or "add-to-cart" in p])

    def test_broken_link_over_http(self):
        with Server(self.site(index=self.body('<a href="/weg.html">Mehr</a>'))) as server:
            self.assertStatus(self.check(server.url), "hygiene.broken_links", "WARN", "/weg.html")

    def test_delay_and_user_agent(self):
        source = site_check.HttpSource("http://127.0.0.1:9/", delay=0.2, timeout=1)
        started = time.monotonic()
        source.get("http://127.0.0.1:9/a")
        source.get("http://127.0.0.1:9/b")
        self.assertGreaterEqual(time.monotonic() - started, 0.2)
        self.assertEqual(site_check.USER_AGENT, "de-site-launch-check/0.1.0")

    def test_folder_stays_inside(self):
        source = site_check.FolderSource(FIXTURES / "clean")
        self.assertIsNone(source.resolve("/../bad-business/index.html"))
        self.assertIsNone(source.resolve("/%2e%2e/bad-business/index.html"))
        self.assertIsNotNone(source.resolve("/impressum"))  # clean addresses


class CommandLine(Base):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = site_check.main(list(args))
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def test_exit_codes(self):
        self.assertEqual(self.run_cli("check", str(FIXTURES / "clean"))[0], 0)
        self.assertEqual(self.run_cli("check", str(FIXTURES / "bad-business"))[0], 2)
        for args in (("check", "/does/not/exist"), ("check",), (), ("check", "x", "--nope"),
                     ("check", str(ROOT / "tests")), ("check", "http://127.0.0.1:9/", "--delay", "0"),
                     ("check", str(FIXTURES / "clean"), "--max-pages", "0")):
            with self.subTest(args):
                self.assertEqual(self.run_cli(*args)[0], 1)

    def test_text_report(self):
        _, out, _ = self.run_cli("check", str(FIXTURES / "bad-business"))
        self.assertEqual(out.strip().splitlines()[-1], "Technical pre-check only. Not legal advice. "
                         "Nur technische Vorprüfung. Keine Rechtsberatung.")
        self.assertRegex(out, r"Summary: \d+ FAIL, \d+ WARN, \d+ MANUAL, \d+ INFO, \d+ PASS\.")
        for word in ("rechtssicher", "abmahnsicher", "compliant", "illegal"):
            self.assertNotIn(word, out.lower())

    def test_help_warns_against_scanning_other_sites(self):
        for args in (("--help",), ("check", "--help")):
            code, out, _ = self.run_cli(*args)
            self.assertEqual(code, 0)
            self.assertIn("Do not use this tool to scan other people's websites", " ".join(out.split()))

    def test_readme_example_is_real_output(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        command, example = re.search(r"```text\n\$ python3 \S+ (check \S+)\n(.*?)```", readme, re.S).groups()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(ROOT)
        _, out, _ = self.run_cli(*command.split())
        position = 0
        for part in example.split("[...]"):
            self.assertIn(part.strip("\n"), out[position:])
            position = out.index(part.strip("\n"), position)

    def test_json_shape(self):
        code, out, _ = self.run_cli("check", str(FIXTURES / "bad-business"), "--json")
        report = json.loads(out)
        self.assertEqual(set(report), {
            "tool", "version", "target", "checked_at", "rules_last_reviewed", "mode", "method", "type",
            "pages", "third_parties", "cookies", "consent_tools", "findings", "summary", "exit_code",
            "disclaimer"})
        self.assertEqual(report["exit_code"], code)
        self.assertEqual(sum(report["summary"].values()), len(report["findings"]))
        for finding in report["findings"]:
            self.assertEqual(set(finding), {
                "id", "area", "status", "title", "summary", "evidence", "meaning", "legal_basis",
                "effective", "fix", "how_checked"})
            for basis in finding["legal_basis"]:
                self.assertEqual(set(basis), {"text", "url"})

    def test_control_characters_are_removed(self):
        folder = self.site(index=[("Möbel nach Maß</title>", "x\x1b[2J\u202e</title>")],
                           leistungen=self.body('<img src="/\x1b[31m.png">'))
        _, out, _ = self.run_cli("check", str(folder))
        self.assertNotIn("\x1b", out)

    def test_missing_playwright_is_reported(self):
        with mock.patch.dict(sys.modules, {"playwright": None, "playwright.sync_api": None}):
            report = self.check(FIXTURES / "clean", browser=True)
        self.assertEqual(report["method"], "static")
        self.assertStatus(report, "scan.method", "INFO", "Playwright is not installed")


class RuleData(unittest.TestCase):
    def test_rules(self):
        data = json.loads(site_check.RULES_FILE.read_text(encoding="utf-8"))
        self.assertRegex(data["last_reviewed"], r"^\d{4}-\d\d-\d\d$")
        ids = [r["id"] for r in data["rules"]]
        self.assertEqual(len(ids), len(set(ids)))
        used = set()
        for rule in data["rules"]:
            self.assertIn(rule["severity"], ("FAIL", "WARN", "INFO", "MANUAL"))
            self.assertIn(rule["check"], ("automatic", "heuristic", "manual"))
            self.assertIn(rule["area"], ("legal", "accessibility", "hygiene", "scan"))
            self.assertTrue(rule["meaning"] and rule["fix"])
            if rule["area"] == "legal":
                self.assertTrue(rule["basis"], rule["id"])
            if rule["area"] == "hygiene":
                self.assertNotEqual(rule["severity"], "FAIL")
            used |= set(rule["basis"])
        self.assertEqual(used, set(data["sources"]))
        for source in data["sources"].values():
            self.assertRegex(source["url"], r"^https://(www\.gesetze-im-internet\.de|eur-lex\.europa\.eu"
                                            r"|www\.gesetze-bayern\.de|www\.recht\.bund\.de)/")

    def test_script_uses_exactly_these_rules(self):
        code = SCRIPT.read_text(encoding="utf-8")
        for rule in json.loads(site_check.RULES_FILE.read_text(encoding="utf-8"))["rules"]:
            self.assertIn(f'"{rule["id"]}"', code)

    def test_plugin_files(self):
        plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual(plugin["version"], site_check.VERSION)
        self.assertEqual(market["metadata"]["version"], site_check.VERSION)
        self.assertEqual(market["plugins"][0]["name"], plugin["name"])
        skill = (SCRIPT.parent.parent / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(skill.startswith("---\nname: de-site-launch\ndescription: "))


def chromium_available():
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            p.chromium.launch(args=["--host-resolver-rules=MAP * ~NOTFOUND"]).close()
        return True
    except Exception:
        return False


@unittest.skipUnless(chromium_available(), "Playwright with Chromium is not installed")
class BrowserMode(Base):
    """Name resolution is switched off, so requests to real hosts are recorded but never sent."""

    def browse(self, target, **options):
        return self.check(target, browser=True, browser_offline=True, **options)

    def test_script_injected_tracker_and_cookie(self):
        code = ("<script>document.cookie='_ga=1;max-age=3600';var s=document.createElement('script');"
                "s.src='https://www.google-analytics.com/'+'analytics.js';document.head.append(s)</script>")
        with Server(self.site(index=self.head(code))) as server:
            report = self.browse(server.url)
        self.assertEqual(report["method"], "browser")
        self.assertStatus(report, "thirdparty.trackers", "FAIL", "requested by the browser")
        self.assertStatus(report, "cookies.tracking", "FAIL", "_ga (first party")

    def test_tracker_loaded_only_after_click(self):
        code = ("<button onclick=\"var s=document.createElement('script');"
                "s.src='https://www.google-analytics.com/analytics.js';document.head.append(s)\">OK</button>")
        with Server(self.site(index=self.body(code))) as server:
            report = self.browse(server.url)
        self.assertStatus(report, "thirdparty.trackers", "PASS")

    def test_page_built_by_javascript_from_folder(self):
        text = (FIXTURES / "clean" / "index.html").read_text(encoding="utf-8")
        inner = text.split("<body>")[1].split("</body>")[0]
        page = ('<html lang="de"><head><title>Blaukiefer</title></head><body><div id="root"></div>'
                '<script src="/app.js"></script></body></html>')
        folder = self.site(index=page)
        (folder / "app.js").write_text(f"document.getElementById('root').innerHTML = {json.dumps(inner)};",
                                       encoding="utf-8")
        report = self.browse(folder)
        self.assertStatus(report, "impressum.link", "PASS")
        self.assertEqual(len(report["pages"]), 5)
        self.assertEqual([f for f in report["findings"] if f["status"] == "FAIL"], [])


if __name__ == "__main__":
    unittest.main()
