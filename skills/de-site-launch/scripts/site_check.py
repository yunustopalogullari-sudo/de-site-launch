#!/usr/bin/env python3
"""Technical pre-launch check for websites of businesses in Germany.

    python3 site_check.py check https://staging.example.org
    python3 site_check.py check ./dist --json

Python 3.10+, standard library only. Playwright is used only with --browser.
Run it on sites you own or are building, not on other people's sites. It sends GET requests only.

Exit codes: 0 = no FAIL, 2 = at least one FAIL, 1 = usage or network error.
Technical pre-check only. Not legal advice. Nur technische Vorprüfung. Keine Rechtsberatung.
"""

from __future__ import annotations

import argparse
import email.utils
import heapq
import http.client
import http.server
import json
import re
import socket
import ssl
import sys
import textwrap
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

VERSION = "0.1.0"
USER_AGENT = f"de-site-launch-check/{VERSION}"
DISCLAIMER = ("Technical pre-check only. Not legal advice. "
              "Nur technische Vorprüfung. Keine Rechtsberatung.")
OWN_SITES_ONLY = ("Do not use this tool to scan other people's websites in order to send warning letters "
                  "or claims. Do not run it against a site without the operator's permission.")
RULES_FILE = Path(__file__).resolve().parent.parent / "rules.json"

LOCAL_BASE = "http://local-folder.invalid"
MAX_BYTES = 5 * 1024 * 1024
MAX_CSS_FILES = 30
CERT_WARN_DAYS = 21
UNKNOWN_ISSUER = {2, 20, 21}  # OpenSSL codes: the issuer is not in the local CA list
STATUSES = ("FAIL", "WARN", "MANUAL", "INFO", "PASS")
LOOPBACK = {"127.0.0.1", "localhost", "::1"}


class CheckError(Exception):
    """Usage or network problem that prevents a check (exit code 1)."""


# --------------------------------------------------------------------------
# Known third-party services
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Service:
    name: str
    category: str  # fonts | tracker | embed | cdn | payment | consent | form
    hosts: tuple   # host suffixes
    path: str = ""      # regex on path + query; empty = any
    mention: str = ""   # regex for the privacy page; empty = the name


# First match wins, so specific entries come before general ones.
SERVICES = (
    Service("Google Fonts", "fonts", ("fonts.googleapis.com", "fonts.gstatic.com"),
            mention=r"google[\s-]*(web[\s-]*)?fonts"),
    Service("Google Tag Manager", "tracker", ("googletagmanager.com",), r"/(gtm\.js|ns\.html)",
            r"tag[\s-]*manager"),
    Service("Google Analytics", "tracker",
            ("googletagmanager.com", "google-analytics.com", "analytics.google.com"),
            mention=r"google[\s-]*analytics"),
    Service("Google Ads / DoubleClick", "tracker",
            ("doubleclick.net", "googleadservices.com", "googlesyndication.com"),
            mention=r"google[\s-]*(ads|adwords|adsense)|double[\s-]*click"),
    Service("Meta Pixel", "tracker", ("connect.facebook.net",), r"fbevents\.js",
            r"(facebook|meta)[\s-]*pixel"),
    Service("Meta Pixel", "tracker", ("facebook.com",), r"^/tr\b", r"(facebook|meta)[\s-]*pixel"),
    Service("Hotjar", "tracker", ("hotjar.com", "hotjar.io")),
    Service("Microsoft Clarity", "tracker", ("clarity.ms",), mention=r"clarity"),
    Service("Microsoft Advertising", "tracker", ("bat.bing.com",),
            mention=r"(microsoft|bing)[\s-]*(ads|advertising)"),
    Service("LinkedIn Insight Tag", "tracker", ("snap.licdn.com", "px.ads.linkedin.com"),
            mention=r"linkedin"),
    Service("TikTok Pixel", "tracker", ("analytics.tiktok.com",), mention=r"tiktok"),
    Service("Pinterest Tag", "tracker", ("ct.pinterest.com",), mention=r"pinterest"),
    Service("Pinterest Tag", "tracker", ("s.pinimg.com",), r"^/ct/", r"pinterest"),
    Service("X/Twitter Ads", "tracker", ("static.ads-twitter.com", "analytics.twitter.com"),
            mention=r"twitter|\bx corp"),
    Service("HubSpot", "tracker",
            ("hs-scripts.com", "hs-analytics.net", "hs-banner.com", "hsforms.net", "hubspot.com")),
    Service("Segment", "tracker", ("cdn.segment.com", "api.segment.io")),
    Service("Mixpanel", "tracker", ("mixpanel.com", "mxpnl.com")),
    Service("Amplitude", "tracker", ("amplitude.com",)),
    Service("Yandex Metrica", "tracker", ("mc.yandex.ru", "mc.yandex.com"), mention=r"yandex"),
    Service("Criteo", "tracker", ("criteo.com", "criteo.net")),
    Service("Taboola", "tracker", ("taboola.com",)),
    Service("Outbrain", "tracker", ("outbrain.com",)),
    Service("Matomo Cloud", "tracker", ("matomo.cloud",), mention=r"matomo"),
    Service("Cloudflare Web Analytics", "embed", ("static.cloudflareinsights.com",),
            mention=r"cloudflare"),
    Service("Plausible Analytics", "embed", ("plausible.io",), mention=r"plausible"),
    Service("Fathom Analytics", "embed", ("usefathom.com",), mention=r"fathom"),

    Service("YouTube (youtube-nocookie.com)", "embed", ("youtube-nocookie.com",),
            mention=r"youtube"),
    Service("YouTube", "embed", ("youtube.com", "ytimg.com", "googlevideo.com", "youtu.be"),
            mention=r"youtube"),
    Service("Vimeo", "embed", ("vimeo.com", "vimeocdn.com")),
    Service("Google reCAPTCHA", "embed", ("recaptcha.net",), mention=r"recaptcha"),
    Service("Google reCAPTCHA", "embed", ("google.com", "gstatic.com"), r"^/recaptcha/",
            r"recaptcha"),
    Service("Google Maps", "embed", ("maps.google.com", "maps.google.de", "maps.googleapis.com",
                                     "maps.gstatic.com"), mention=r"google[\s-]*maps"),
    Service("Google Maps", "embed", ("google.com", "google.de"), r"^/maps", r"google[\s-]*maps"),
    Service("hCaptcha", "embed", ("hcaptcha.com",)),
    Service("Cloudflare Turnstile", "embed", ("challenges.cloudflare.com",),
            mention=r"turnstile|cloudflare"),
    Service("Facebook embed", "embed", ("connect.facebook.net", "facebook.com", "fbcdn.net"),
            mention=r"facebook|meta platforms"),
    Service("Instagram embed", "embed", ("instagram.com", "cdninstagram.com"),
            mention=r"instagram"),
    Service("X/Twitter embed", "embed", ("platform.twitter.com", "twitter.com", "x.com"),
            mention=r"twitter|\bx corp"),
    Service("TikTok embed", "embed", ("tiktok.com",), mention=r"tiktok"),
    Service("Pinterest embed", "embed", ("pinterest.com", "pinimg.com"), mention=r"pinterest"),
    Service("LinkedIn embed", "embed", ("linkedin.com",), mention=r"linkedin"),
    Service("Spotify", "embed", ("spotify.com",)),
    Service("SoundCloud", "embed", ("soundcloud.com",)),
    Service("OpenStreetMap", "embed", ("openstreetmap.org", "openstreetmap.de"),
            mention=r"open[\s-]*street[\s-]*map"),
    Service("Mapbox", "embed", ("mapbox.com",)),
    Service("Calendly", "embed", ("calendly.com",)),
    Service("Typeform", "embed", ("typeform.com",)),
    Service("Elfsight", "embed", ("elfsight.com", "elfsightcdn.com")),
    Service("Trustpilot", "embed", ("trustpilot.com",)),
    Service("Trusted Shops", "embed", ("trustedshops.com",)),
    Service("Intercom", "embed", ("intercom.io", "intercomcdn.com")),
    Service("Tawk.to", "embed", ("tawk.to",), mention=r"tawk"),
    Service("Crisp", "embed", ("crisp.chat",)),
    Service("Zendesk", "embed", ("zdassets.com", "zendesk.com")),
    Service("OpenTable", "embed", ("opentable.com", "opentable.de")),
    Service("Resmio", "embed", ("resmio.com",)),
    Service("Adobe Fonts", "embed", ("typekit.net",), mention=r"adobe[\s-]*fonts|typekit"),

    Service("Stripe", "payment", ("stripe.com", "stripe.network")),
    Service("PayPal", "payment", ("paypal.com", "paypalobjects.com")),
    Service("Klarna", "payment", ("klarna.com", "klarnacdn.net", "klarnaservices.com")),

    Service("Google Hosted Libraries", "cdn", ("ajax.googleapis.com",),
            mention=r"google[\s-]*hosted|googleapis"),
    Service("jsDelivr", "cdn", ("jsdelivr.net",)),
    Service("unpkg", "cdn", ("unpkg.com",)),
    Service("cdnjs (Cloudflare)", "cdn", ("cdnjs.cloudflare.com",), mention=r"cdnjs|cloudflare"),
    Service("Cloudflare", "cdn", ("cloudflare.com",)),
    Service("jQuery CDN", "cdn", ("code.jquery.com",), mention=r"jquery"),
    Service("BootstrapCDN", "cdn", ("bootstrapcdn.com",), mention=r"bootstrap"),
    Service("Tailwind CDN", "cdn", ("cdn.tailwindcss.com",), mention=r"tailwind"),
    Service("Font Awesome CDN", "cdn", ("fontawesome.com",), mention=r"font[\s-]*awesome"),
    Service("Bunny Fonts / CDN", "cdn", ("bunny.net", "b-cdn.net"), mention=r"bunny"),
    Service("Unsplash images", "cdn", ("unsplash.com",), mention=r"unsplash"),
    Service("Gravatar", "cdn", ("gravatar.com",)),
    Service("Amazon CloudFront", "cdn", ("cloudfront.net",), mention=r"cloudfront|amazon|aws"),
    Service("Google (other)", "embed", ("google.com", "google.de", "gstatic.com",
                                        "googleapis.com", "googleusercontent.com"),
            mention=r"google"),

    Service("Cookiebot", "consent", ("cookiebot.com", "cookiebot.eu")),
    Service("Usercentrics", "consent", ("usercentrics.eu",)),
    Service("OneTrust", "consent", ("cookielaw.org", "onetrust.com"), mention=r"onetrust"),
    Service("CookieYes", "consent", ("cookieyes.com",)),
    Service("consentmanager", "consent", ("consentmanager.net",)),
    Service("iubenda", "consent", ("iubenda.com",)),
    Service("Didomi", "consent", ("privacy-center.org", "didomi.io")),
    Service("CookieFirst", "consent", ("cookiefirst.com",)),
    Service("Cookie Script", "consent", ("cookie-script.com",), mention=r"cookie[\s-]*script"),
    Service("Axeptio", "consent", ("axept.io",), mention=r"axeptio"),
    Service("Termly", "consent", ("termly.io",)),

    Service("Formspree", "form", ("formspree.io",)),
    Service("Web3Forms", "form", ("web3forms.com",)),
    Service("FormSubmit", "form", ("formsubmit.co",)),
)

# name -> regex on attribute values (src, href of resources, id, class) and inline scripts
CONSENT_TOOLS = {
    "Cookiebot": r"cookiebot",
    "Usercentrics": r"usercentrics",
    "OneTrust": r"onetrust|cookielaw\.org",
    "Borlabs Cookie": r"borlabs",
    "Complianz": r"complianz|cmplz",
    "CookieYes": r"cookieyes|cky-consent",
    "Real Cookie Banner": r"real-cookie-banner|rcb-consent",
    "consentmanager": r"consentmanager",
    "Klaro": r"\bklaro\b",
    "CCM19": r"ccm19",
    "iubenda": r"iubenda",
    "Didomi": r"didomi",
    "Cookie Script": r"cookie-script\.com",
    "CookieFirst": r"cookiefirst",
    "Osano": r"osano",
    "Sourcepoint": r"sp_message|sourcepoint",
    "Axeptio": r"axeptio",
    "Termly": r"termly",
    "vanilla-cookieconsent": r"vanilla-cookieconsent|cookieconsent(\.umd|\.esm|\.min)?\.(js|css)",
}
GENERIC_CONSENT = re.compile(
    r"\b(cookie|consent)[-_]?(banner|consent|notice|bar|dialog|modal|popup|overlay|hinweis)\b", re.I)

TRACKING_COOKIE = re.compile(
    r"^(_ga($|_)|_gid$|_gat|_gcl_|__gads|__gpi|_dc_gtm|_fbp$|_fbc$|fr$|_hj|_pk_(id|ses|ref)|_clck$"
    r"|_clsk$|CLID$|MUID$|_uet|IDE$|test_cookie$|_ttp$|_tt_|li_|bcookie$|lidc$|UserMatchHistory$"
    r"|hubspotutk$|__hs|_pin_|_pinterest|YSC$|VISITOR_INFO1_LIVE$|NID$|mp_|ajs_|amplitude_|_ym_"
    r"|cto_|_scid)")

SELF_HOSTED_MATOMO = re.compile(r"/(matomo|piwik)\.(js|php)\b", re.I)

IMPRESSUM_RE = re.compile(r"\b(impressum|imprint|anbieterkennzeichnung)\b", re.I)
PRIVACY_RE = re.compile(r"datenschutz|privacy|data protection", re.I)
KONTAKT_RE = re.compile(r"\b(kontakt|contact)", re.I)
A11Y_STATEMENT_RE = re.compile(r"barrierefrei|accessibility", re.I)
TERMS_RE = re.compile(r"\bagb\b|gesch(ä|ae)ftsbedingungen|terms (and|&|of)|\bterms\b", re.I)
SHIPPING_RE = re.compile(r"versand|liefer|shipping|delivery", re.I)
PAYMENT_RE = re.compile(r"zahlungsart|zahlungsm|zahlungsweise|bezahlm|\bzahlung\b|payment", re.I)
WITHDRAWAL_FUNCTION_RE = re.compile(
    r"vertrag\s+(hier\s+)?widerrufen|(kauf|bestellung|buchung)\s+widerrufen|hier\s+widerrufen"
    r"|widerruf\s+(erkl(ä|ae)ren|aus(ü|ue)ben|einreichen|starten)|widerrufsbutton"
    r"|withdraw\s+from\s+(the\s+|a\s+|your\s+)?contract", re.I)
WITHDRAWAL_INFO_RE = re.compile(r"widerruf|right of withdrawal|withdrawal", re.I)

SHOP_LABEL_RE = re.compile(
    r"\bwarenkorb\b|\bzur kasse\b|\bkasse\b|\bin den korb\b|\bjetzt kaufen\b|zahlungspflichtig"
    r"|\bcheckout\b|\badd to (cart|basket)\b|\bshopping (cart|basket)\b|\bbuy now\b", re.I)
SHOP_PATH_RE = re.compile(r"/(warenkorb|kasse|cart|checkout|basket)(/|\.html?|$)", re.I)
BOOKING_RE = re.compile(
    r"\bjetzt buchen\b|\bonline buchen\b|\btermin buchen\b|\breservier(en|ung)\b|\bbook now\b"
    r"|\bbook (a|an|your)\b", re.I)
PRICE_RE = re.compile(r"(\d{1,5}[.,]\d{2}\s?(€|EUR\b))|((€|EUR)\s?\d{1,5}([.,]\d{2})?)")
SUBSCRIPTION_RE = re.compile(
    r"\babonnement|\babo\b|\babonnieren\b|/\s?monat\b|\bpro monat\b|\bmonatlich k(ü|ue)ndbar"
    r"|\bmitgliedschaft abschlie|\bsubscribe now\b|/\s?month\b|\bper month\b", re.I)

ODR_URL_RE = re.compile(r"(webgate\.)?ec\.europa\.eu/(consumers/)?odr", re.I)
ODR_TEXT_RE = re.compile(
    r"\bOS-Plattform\b|Plattform\s+(der\s+(EU|Europäischen)[\w\s-]{0,20}\s)?zur\s+Online-Streitbeilegung"
    r"|online dispute resolution (\(ODR\) )?platform|\bODR platform\b", re.I)
ODR_ENDED_RE = re.compile(r"eingestellt|abgeschaltet|abgeschafft|discontinued|shut down|no longer", re.I)

OLD_LAW = (
    (re.compile(r"(§+\s*\d+[^.§\n]{0,25})?\b(TMG|Telemediengesetz(es)?)\b"), "TMG"),
    (re.compile(r"(§+\s*\d+[^.§\n]{0,25})?\bTTDSG\b"), "TTDSG"),
)

PLACEHOLDER_RE = re.compile(
    r"muster(mann|frau|firma|stra(ß|ss)e|weg|stadt|ort|hausen)\b|\bmuster gmbh\b|lorem ipsum"
    r"|\bexample\.(com|org|net|de)\b|\bbeispiel\.de\b|\b(john|jane) doe\b|\b123 main st"
    r"|\byour (company|name|address|email)\b|\bihre? (firma|firmenname|name|adresse) hier\b"
    r"|\[(ihre?|dein|name|firma|firmenname|adresse|stra(ß|ss)e|plz|ort|telefon|e-?mail|your|company"
    r"|address|phone|vor)[^\]\n]{0,40}\]|\{\{[^}\n]{1,40}\}\}|\bTODO\b|\bTBD\b|\bX{4,}\b"
    r"|\b0?123[ /-]?456[ /-]?789?0?\b|\bDE[ ]?123[ ]?456[ ]?789\b", re.I)
DEFAULT_TITLE_RE = re.compile(
    r"^(document|untitled( document| page)?|vite( \+ \w+)+( \+ ts)?|vite app|react app"
    r"|create next app|my (site|website|app)|new page|home|index|astro|title|page title)$", re.I)

LEGAL_FORM_RE = re.compile(
    r"\b(?P<gmbh>g?GmbH)\b|\b(?P<ug>UG)\b|\bUnternehmergesellschaft\b"
    r"|(?<=[\w)] )(?P<ag>AG)\b(?!\s+[A-ZÄÖÜ][a-zäöüß]+)|\b(?P<kg>KG|OHG)\b"
    r"|\b(?P<ek>e\.\s?K\.|e\.\s?Kfm\.|e\.\s?Kfr\.)|\b(?P<egbr>eGbR)\b|\b(?P<ev>e\.\s?V\.)"
    r"|\b(?P<partg>PartG)|\b(?P<eg>eG)\b")
STREET_RE = re.compile(
    r"(str(a(ß|ss)e|\.)|weg|platz|allee|gasse|ring|damm|ufer|hof|chaussee|markt|steig|pfad|berg"
    r"|graben|park|feld|tor|wall|promenade)\s*\d+\s?[a-z]?\b", re.I)
POSTCODE_RE = re.compile(r"(?<![\d.,/-])(D[- ]?)?\d{5}\s+[A-ZÄÖÜ][a-zäöüß]{1,}")
EMAIL_RE = re.compile(r"[\w.+-]{1,64}@[\w-]{1,63}(\.[\w-]{1,63})+")
EMAIL_AT_RE = re.compile(r"[\w.+-]{1,64}\s?[\[({]\s?(at|ät|@)\s?[\])}]\s?[\w-]+", re.I)
PHONE_RE = re.compile(
    r"(?:\+49|0049)[\s\d()/.\-–]{6,}\d"
    r"|\b(?:tel(?:efon)?|fon|phone|mobil|handy)\b\.?\s*:?\s*[+(]?\d[\s\d()/.\-–]{5,}\d", re.I)
VAT_RE = re.compile(r"\bDE[ .]?\d{3}[ .]?\d{3}[ .]?\d{3}(-\d{5})?\b")
REG_COURT_RE = re.compile(
    r"Amtsgericht|Registergericht|(Handels|Vereins|Partnerschafts|Gesellschafts|Genossenschafts)register"
    r"|\bAG\s+[A-ZÄÖÜ][a-zäöüß]+")
REG_NUMBER_RE = re.compile(r"\b(HRA|HRB|GsR|GnR|VR|PR)\s*(Nr\.?|Nummer)?\s*:?\s*\d+")
REPRESENTATIVE_RE = re.compile(
    r"Gesch(ä|ae)ftsf(ü|ue)hr|vertreten durch|vertretungsberechtigt|Vorstand|managing director"
    r"|represented by", re.I)
NAME_LABEL_RE = re.compile(
    r"\b(Inhaber(in)?|Betreiber(in)?|Diensteanbieter|Gesch(ä|ae)ftsf(ü|ue)hrer(in)?|Vertreten durch"
    r"|Owner)\b\s*:?\s*[\w.\s]{0,20}[A-ZÄÖÜ][a-zäöüß-]+\s+[A-ZÄÖÜ][a-zäöüß-]+")
TWO_WORDS_RE = re.compile(r"^([A-ZÄÖÜ][\w.&'-]*[,]?\s+){1,5}[A-ZÄÖÜ(][\w.&')-]*$")

SKIP_EXT = re.compile(
    r"\.(pdf|jpe?g|png|gif|webp|avif|svg|ico|css|js|mjs|json|xml|txt|zip|gz|mp[34]|webm|mov|docx?|xlsx?"
    r"|ics|vcf|woff2?|ttf|otf|eot|map|apk|dmg|exe)$", re.I)
SKIP_LINK = re.compile(r"log-?out|abmelden|add-to-cart|add_to_cart|[?&](delete|remove|action)=", re.I)


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def clean(text, limit=160):
    """One line, no control characters (pages are untrusted input), shortened."""
    text = re.sub(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069]+", " ", str(text))
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[:limit - 3] + "..."


def around(text, match, width=35):
    start, end = max(0, match.start() - width), match.end() + width
    return clean(text[start:end])


def unique(items):
    return list(dict.fromkeys(items))


def host_of(url):
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def host_matches(host, suffix):
    return host == suffix or host.endswith("." + suffix)


def find_service(url):
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    target = parts.path + ("?" + parts.query if parts.query else "")
    for service in SERVICES:
        if any(host_matches(host, h) for h in service.hosts):
            if not service.path or re.search(service.path, target, re.I):
                return service
    return None


def load_rules(path=RULES_FILE):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CheckError(f"cannot read the rule data file {path}: {exc}") from exc
    rules = {}
    for rule in data["rules"]:
        rule = dict(rule)
        rule["legal_basis"] = [dict(data["sources"][key]) for key in rule["basis"]]
        if rule.get("pinpoint") and rule["legal_basis"]:
            rule["legal_basis"][0]["text"] = rule["pinpoint"]
        rules[rule["id"]] = rule
    return rules, data["last_reviewed"]


# --------------------------------------------------------------------------
# HTML: a small tree, enough for links, labels and text
# --------------------------------------------------------------------------

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param",
        "source", "track", "wbr"}
BLOCK = {"address", "article", "aside", "blockquote", "body", "dd", "div", "dl", "dt", "fieldset",
         "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header",
         "hr", "li", "main", "nav", "ol", "p", "pre", "section", "table", "td", "th", "tr", "ul"}
NO_TEXT = {"script", "style", "template", "noscript", "head"}


class Node:
    __slots__ = ("tag", "attrs", "children", "parent", "in_template", "is_hidden")

    def __init__(self, tag, attrs=None, parent=None):
        self.tag = tag
        self.attrs = attrs or {}
        self.children = []
        self.parent = parent
        # Passed down while parsing, so that deeply nested pages stay fast.
        self.in_template = tag == "template" or bool(parent and parent.in_template)
        self.is_hidden = bool(
            self.in_template or "hidden" in self.attrs or (parent and parent.is_hidden)
            or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", self.get("style"), re.I))

    def get(self, name, default=""):
        value = self.attrs.get(name, default)
        return default if value is None else value

    def walk(self):
        stack = [self]
        while stack:
            node = stack.pop()
            yield node
            stack.extend(c for c in reversed(node.children) if isinstance(c, Node))

    def find_all(self, *tags):
        return [n for n in self.walk() if n.tag in tags]

    def ancestors(self):
        node = self.parent
        while node is not None:
            yield node
            node = node.parent

    def raw(self):
        """Direct text content, for script and style."""
        return "".join(c for c in self.children if isinstance(c, str))

    def text(self, skip=()):
        out, stack = [], [self]
        while stack:
            item = stack.pop()
            if isinstance(item, str):
                out.append(re.sub(r"\s+", " ", item))
                continue
            if item.tag == "br":
                out.append("\n")
                continue
            if item is not self and (item.tag in NO_TEXT or item.tag in skip):
                continue
            if item.tag in BLOCK:
                out.append("\n")
                stack.append("\0")
            stack.extend(reversed(item.children))
        text = "".join(out).replace("\0", "\n")
        lines = (re.sub(r"[ \u00a0]+", " ", line).strip() for line in text.split("\n"))
        return "\n".join(line for line in lines if line)

    def label(self):
        """What a person sees or hears for this link or button."""
        parts = [self.text().replace("\n", " "), self.get("aria-label"), self.get("title")]
        for node in self.walk():
            if node.tag == "img":
                parts.append(node.get("alt"))
            elif node.tag == "title" and node is not self:
                parts.append(node.text())
            elif node.tag == "input" and node.get("type") in ("submit", "button"):
                parts.append(node.get("value"))
        return " ".join(p for p in parts if p).strip()

    def snippet(self):
        attrs = "".join(f' {k}="{v}"' if v is not None else f" {k}" for k, v in self.attrs.items())
        return clean(f"<{self.tag}{attrs}>")


class TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#document")
        self.current = self.root

    def handle_starttag(self, tag, attrs):
        if tag in BLOCK and self.current.tag == "p":
            self.current = self.current.parent
        if tag in ("li", "option", "tr", "td", "th", "dt", "dd") and self.current.tag == tag:
            self.current = self.current.parent
        seen = {}
        for key, value in attrs:
            seen.setdefault(key, value)
        node = Node(tag, seen, self.current)
        self.current.children.append(node)
        if tag not in VOID:
            self.current = node

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        # <svg/> style self-closing; on normal HTML elements browsers ignore the slash
        if tag not in VOID and any(a.tag == "svg" for a in self.current.ancestors()):
            self.current = self.current.parent

    def handle_endtag(self, tag):
        node = self.current
        while node is not None and node.tag != tag:
            node = node.parent
        if node is not None and node.parent is not None:
            self.current = node.parent

    def handle_data(self, data):
        self.current.children.append(data)


def parse_html(html):
    builder = TreeBuilder()
    builder.feed(html)
    builder.close()
    return builder.root


# --------------------------------------------------------------------------
# Fetching
# --------------------------------------------------------------------------

@dataclass
class Response:
    url: str
    status: int
    headers: list = field(default_factory=list)
    body: bytes = b""
    error: str = ""
    left_site: str = ""  # set when a redirect points to another host

    def header(self, name):
        for key, value in self.headers:
            if key.lower() == name.lower():
                return value
        return ""

    @property
    def is_html(self):
        kind = self.header("content-type").lower()
        return "html" in kind or (not kind and b"<html" in self.body[:2000].lower())

    @property
    def text(self):
        match = re.search(r"charset=[\"']?([\w-]+)", self.header("content-type"), re.I)
        if not match:
            match = re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", self.body[:3000], re.I)
        charset = match.group(1) if match else "utf-8"
        charset = charset.decode("ascii", "replace") if isinstance(charset, bytes) else charset
        try:
            return self.body.decode(charset, "replace")
        except LookupError:
            return self.body.decode("utf-8", "replace")


def tls_context():
    """Default verification, without the extra strictness that Python 3.13 added and browsers lack."""
    context = ssl.create_default_context()
    context.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)
    return context


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class HttpSource:
    """Reads one host over HTTP(S)."""

    mode = "url"

    def __init__(self, url, delay=1.0, timeout=20):
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise CheckError(f"not a website address: {url}")
        self.start = urlunsplit((parts.scheme, parts.netloc, parts.path or "/", parts.query, ""))
        self.own_hosts = {parts.hostname.lower()}
        self._allow_www()
        self.delay = delay
        self.timeout = timeout
        self.requests = 0
        self._last = 0.0
        self._cache = {}
        self.tls_error = ""
        self._open(tls_context())

    def _allow_www(self):
        for host in list(self.own_hosts):
            self.own_hosts.add(host[4:] if host.startswith("www.") else "www." + host)

    def _open(self, context):
        self.opener = urllib.request.build_opener(
            _NoRedirect, urllib.request.HTTPSHandler(context=context))

    def owns(self, url):
        return host_of(url) in self.own_hosts

    def display(self, url):
        return url

    def _request(self, url):
        wait = self._last + self.delay - time.monotonic()
        if self.requests and wait > 0:
            time.sleep(wait)
        self.requests += 1
        request = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT, "Accept": "*/*", "Accept-Language": "de,en;q=0.5"})
        try:
            with self.opener.open(request, timeout=self.timeout) as reply:
                return Response(url, reply.status, list(reply.headers.items()), reply.read(MAX_BYTES))
        except urllib.error.HTTPError as exc:
            with exc:
                return Response(url, exc.code, list(exc.headers.items()), exc.read(MAX_BYTES))
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, ssl.SSLCertVerificationError) and not self.tls_error:
                # Report the certificate, then read on without verifying it. Only GET, no secrets.
                self.tls_error = exc.reason.verify_message or str(exc.reason)
                context = ssl.create_default_context()
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
                self._open(context)
                return self._request(url)
            return Response(url, 0, error=clean(exc.reason))
        except (OSError, ValueError, http.client.HTTPException) as exc:
            return Response(url, 0, error=clean(exc) or type(exc).__name__)
        finally:
            self._last = time.monotonic()

    def get(self, url):
        if url in self._cache:
            return self._cache[url]
        current, cookies = url, []
        for _ in range(6):
            reply = self._request(current)
            cookies += [h for h in reply.headers if h[0].lower() == "set-cookie"]
            location = reply.header("location")
            if reply.status not in (301, 302, 303, 307, 308) or not location:
                break
            target = urljoin(current, location)
            if not self.owns(target):
                reply.left_site = target
                break
            current = target
        else:
            reply = Response(current, 0, error="too many redirects")
        rest = [h for h in reply.headers if h[0].lower() != "set-cookie"]
        reply.headers = rest + cookies
        self._cache[url] = reply
        return reply


class FolderSource:
    """Reads a folder of built static files the way a web server would."""

    mode = "folder"

    def __init__(self, folder):
        self.root = Path(folder).resolve()
        if not (self.root / "index.html").is_file():
            raise CheckError(f"no index.html in {folder}; point the check at the built site folder")
        self.start = LOCAL_BASE + "/"
        self.own_hosts = {host_of(LOCAL_BASE)}
        self.requests = 0
        self.tls_error = ""
        # Builds often contain absolute links to the final domain; the canonical link tells which.
        tree = parse_html((self.root / "index.html").read_bytes().decode("utf-8", "replace"))
        for node in tree.find_all("link", "meta"):
            if node.get("rel").lower() == "canonical" or node.get("property") == "og:url":
                host = host_of(node.get("href") or node.get("content"))
                if host:
                    bare = host[4:] if host.startswith("www.") else host
                    self.own_hosts |= {bare, "www." + bare}

    def owns(self, url):
        return host_of(url) in self.own_hosts

    def display(self, url):
        if self.owns(url):
            return urlsplit(url).path or "/"
        return url

    def resolve(self, url_path):
        path = (self.root / unquote(url_path).lstrip("/")).resolve()
        if path != self.root and self.root not in path.parents:
            return None
        for candidate in (path, path / "index.html", path.with_name(path.name + ".html")):
            if candidate.is_file():
                return candidate
        return None

    def get(self, url):
        self.requests += 1
        try:
            found = self.resolve(urlsplit(url).path)
            if found is None:
                return Response(url, 404, error="file not found")
            kind = {".html": "text/html", ".htm": "text/html", ".css": "text/css"}.get(
                found.suffix.lower(), "application/octet-stream")
            return Response(url, 200, [("Content-Type", kind)], found.read_bytes()[:MAX_BYTES])
        except (OSError, ValueError) as exc:
            return Response(url, 404, error=clean(exc))


# --------------------------------------------------------------------------
# What a page loads
# --------------------------------------------------------------------------

@dataclass
class Resource:
    url: str
    page: str
    evidence: str
    kind: str          # stylesheet, script, iframe, image, font, preconnect, inline-script, form ...
    held_back: bool = False   # present in the HTML, but not loaded by the browser as written
    unsure: bool = False      # inline script that seems to depend on consent


@dataclass
class Page:
    url: str
    status: int
    html: str = ""
    tree: Node = None
    headers: list = field(default_factory=list)
    links: list = field(default_factory=list)      # (absolute url or "", label, node)
    resources: list = field(default_factory=list)
    text: str = ""
    js_shell: bool = False
    requested: list = None    # browser mode: (url, in_embed)

    def header(self, name):
        return Response(self.url, self.status, self.headers).header(name)


JS_TYPES = {"", "text/javascript", "application/javascript", "module", "text/ecmascript",
            "application/x-javascript"}
CSS_URL_RE = re.compile(r"@import\s+(?:url\(\s*)?[\"']?([^\"')\s;]+)|url\(\s*[\"']?([^\"')]+)", re.I)
SCRIPT_URL_RE = re.compile(r"[\"'`](?:https?:)?//([a-z0-9.-]+\.[a-z]{2,}(?:/[^\"'`\s<>]*)?)", re.I)
CONSENT_WORD_RE = re.compile(r"consent|einwillig|zustimm|cookie[-_ ]?(ok|accept|choice|banner)|opt[-_]?in",
                             re.I)


def srcset_urls(value):
    return [part.strip().split()[0] for part in value.split(",") if part.strip()]


def css_resources(css, base, page, where):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for match in CSS_URL_RE.finditer(css):
        target = (match.group(1) or match.group(2) or "").strip()
        if target and not target.startswith(("data:", "#", "var(")):
            kind = "stylesheet" if match.group(1) else "css-file"
            yield Resource(urljoin(base, target), page, clean(f"{where}: {match.group(0)}"), kind)


def collect_resources(tree, base, page):
    """Everything the HTML makes a browser request, plus items held back in the markup."""
    out = []

    def add(value, node, kind, held=False, unsure=False, evidence=None):
        value = value.strip()
        if not value or value.startswith(("data:", "blob:", "javascript:", "about:", "#")):
            return
        try:
            url = urljoin(base, value)
        except ValueError:
            return
        if urlsplit(url).scheme in ("http", "https"):
            out.append(Resource(url, page, evidence or node.snippet(), kind, held, unsure))

    for node in tree.walk():
        tag = node.tag
        held = node.in_template
        if tag == "link":
            rel = node.get("rel").lower().split()
            if "stylesheet" in rel:
                add(node.get("href"), node, "stylesheet", held)
            elif {"preload", "modulepreload", "prefetch"} & set(rel):
                add(node.get("href"), node, "preload", held)
            elif "preconnect" in rel:
                add(node.get("href"), node, "preconnect", held)
            elif {"icon", "manifest", "apple-touch-icon", "mask-icon"} & set(rel):
                add(node.get("href"), node, "image", held)
        elif tag == "script":
            runs = node.get("type").strip().lower() in JS_TYPES
            if node.get("src"):
                add(node.get("src"), node, "script", held or not runs)
            elif node.get("data-src"):
                add(node.get("data-src"), node, "script", True)
            elif node.get("type").strip().lower() not in ("application/ld+json", "application/json",
                                                          "importmap", "speculationrules"):
                code = node.raw()
                unsure = bool(CONSENT_WORD_RE.search(code))
                for match in SCRIPT_URL_RE.finditer(code):
                    service = find_service("https://" + match.group(1))
                    # Only trackers: an embed address in a script is usually the click-to-load fix.
                    if service and service.category == "tracker":
                        add("https://" + match.group(1), node, "inline-script", held or not runs,
                            unsure, evidence=f"inline script: {around(code, match, 20)}")
                match = SELF_HOSTED_MATOMO.search(code)
                if match or re.search(r"\b_paq\.push\b", code):
                    add("/matomo.js", node, "inline-script", held or not runs, unsure,
                        evidence=f"inline script: {clean(code, 90)}")
        elif tag in ("iframe", "frame"):
            if node.get("srcdoc"):
                out.extend(collect_resources(parse_html(node.get("srcdoc")), base, page))
                add(node.get("src"), node, "iframe", True)
            elif node.get("src") and node.get("src") != "about:blank":
                add(node.get("src"), node, "iframe", held)
            else:
                for key, value in node.attrs.items():
                    if key.startswith("data-") and value and re.match(r"(https?:)?//", value):
                        add(value, node, "iframe", True)
        elif tag in ("img", "source", "video", "audio", "embed", "track", "input"):
            kind = "image" if tag in ("img", "input", "source") else tag
            if tag != "input" or node.get("type").lower() == "image":
                add(node.get("src"), node, kind, held)
                add(node.get("poster"), node, "image", held)
                for url in srcset_urls(node.get("srcset")):
                    add(url, node, kind, held)
        elif tag == "object":
            add(node.get("data"), node, "object", held)
        elif tag == "style":
            out.extend(css_resources(node.raw(), base, page, "<style>"))
        elif tag == "form":
            add(node.get("action"), node, "form")
        if "url(" in node.get("style"):
            out.extend(css_resources(node.get("style"), base, page, "style attribute"))
    return out


# --------------------------------------------------------------------------
# Optional browser (Playwright)
# --------------------------------------------------------------------------

class BrowserUnavailable(Exception):
    pass


class Browser:
    """Opens pages in a fresh Chromium profile and records requests and cookies."""

    def __init__(self, source, offline=False):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise BrowserUnavailable("Playwright is not installed") from exc
        self.source = source
        self.server = None
        self.origin = ""
        self._pw = sync_playwright().start()
        try:
            args = []
            if offline:  # used by the tests: names are not resolved, requests are still recorded
                args = ["--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"]
            self._browser = self._pw.chromium.launch(args=args)
            self._context = self._browser.new_context(
                locale="de-DE", timezone_id="Europe/Berlin", ignore_https_errors=True)
        except Exception as exc:
            self._pw.stop()
            raise BrowserUnavailable(clean(str(exc).split("\n")[0])) from exc
        if source.mode == "folder":
            self._serve(source)

    def _serve(self, source):
        class Handler(http.server.SimpleHTTPRequestHandler):
            def do_GET(self):
                try:
                    found = source.resolve(urlsplit(self.path).path)
                except (OSError, ValueError):
                    found = None
                if found is None:
                    self.send_error(404)
                    return
                body = found.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", self.guess_type(str(found)))
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.origin = f"http://127.0.0.1:{self.server.server_port}"

    def visit(self, url):
        """Return (requests, rendered html). No clicks, no scrolling."""
        requests = []
        page = self._context.new_page()

        def record(request):
            in_embed = False
            try:
                frame = request.frame
                in_embed = frame.parent_frame is not None and not request.is_navigation_request()
            except Exception:
                pass
            address = request.url
            if self.origin and address.startswith(self.origin):
                address = LOCAL_BASE + address[len(self.origin):]
            if address.startswith(("http://", "https://")):
                requests.append((address, in_embed))

        page.on("request", record)
        target = url
        if self.origin:
            parts = urlsplit(url)
            target = self.origin + parts.path + ("?" + parts.query if parts.query else "")
        try:
            page.goto(target, wait_until="load", timeout=30000)
            page.wait_for_timeout(1500)
            html = page.content()
            if self.origin:
                html = html.replace(self.origin, LOCAL_BASE)
            return requests, html
        except Exception as exc:
            raise CheckError(clean(str(exc).split("\n")[0])) from exc
        finally:
            page.close()

    def cookies(self):
        out = []
        for cookie in self._context.cookies():
            expires = cookie.get("expires", -1)
            days = None if expires is None or expires < 0 else (expires - time.time()) / 86400
            out.append({"name": cookie["name"], "domain": cookie["domain"].lstrip("."),
                        "lifetime_days": None if days is None else round(days, 1)})
        return out

    def close(self):
        for action in (self._context.close, self._browser.close, self._pw.stop):
            try:
                action()
            except Exception:
                pass
        if self.server:
            self.server.shutdown()
            self.server.server_close()


# --------------------------------------------------------------------------
# Crawl
# --------------------------------------------------------------------------

class Site:
    def __init__(self, source, max_pages=15, browser=None):
        self.source = source
        self.max_pages = max_pages
        self.browser = browser
        self.browser_errors = []
        self.pages = []
        self.by_url = {}
        self.broken = []     # (target, page it was linked from, reason)
        self.css_files = {}
        self.first_response = None
        self.attempted = 0

    def norm(self, url):
        """One address per page: no fragment, own host spelled one way, no index.html."""
        parts = urlsplit(url)
        netloc, scheme = parts.netloc, parts.scheme
        if self.source.owns(url):
            start = urlsplit(self.source.start)
            if parts.port in (None, 80, 443) and start.port in (None, 80, 443) or \
                    self.source.mode == "folder":
                netloc, scheme = start.netloc, start.scheme
        path = re.sub(r"/index\.html?$", "/", parts.path) or "/"
        return urlunsplit((scheme, netloc, path, parts.query, ""))

    def crawl(self):
        counter = 0
        queue = [(0, counter, self.norm(self.source.start), "")]
        queued = {queue[0][2]}
        while queue and self.attempted < self.max_pages:
            _, _, url, linked_from = heapq.heappop(queue)
            page = self._load(url, linked_from)
            if page is None:
                continue
            for target, label, _node in page.links:
                if not target or not self.source.owns(target):
                    continue
                target = self.norm(target)
                parts = urlsplit(target)
                if (target in queued or SKIP_EXT.search(parts.path) or SKIP_LINK.search(target)
                        or parts.netloc != urlsplit(self.norm(self.source.start)).netloc):
                    continue
                queued.add(target)
                counter += 1
                words = f"{label} {parts.path}"
                legal = any(r.search(words) for r in (
                    IMPRESSUM_RE, PRIVACY_RE, WITHDRAWAL_INFO_RE, TERMS_RE, A11Y_STATEMENT_RE))
                heapq.heappush(queue, (0 if legal else 1, counter, target, page.url))
        self.not_visited = len(queue)
        return self

    def _load(self, url, linked_from):
        self.attempted += 1
        reply = self.source.get(url)
        if self.first_response is None:
            self.first_response = reply
            if reply.left_site:
                raise CheckError(f"{url} redirects to another host: {reply.left_site}. "
                                 "If that is your site, run the check on that address.")
            if reply.status == 0:
                raise CheckError(f"cannot open {url}: {reply.error}")
            if reply.status >= 400:
                raise CheckError(f"{url} answered with HTTP status {reply.status}")
            if not reply.is_html:
                raise CheckError(f"{url} is not an HTML page")
        if reply.left_site:
            return None
        if reply.status == 0 or reply.status >= 400:
            reason = f"HTTP status {reply.status}" if reply.status else reply.error
            self.broken.append((url, linked_from, reason))
            self.by_url[url] = Page(url, reply.status)
            return None
        if not reply.is_html:
            return None
        final = self.norm(reply.url)
        if final in self.by_url:  # a redirect to a page that was already read
            self.by_url[url] = self.by_url[final]
            return None

        page = Page(final, reply.status, reply.text, headers=reply.headers)
        if self.browser:
            try:
                page.requested, page.html = self.browser.visit(final)
            except CheckError as exc:
                self.browser_errors.append((final, str(exc)))
        self._read(page)
        self.pages.append(page)
        self.by_url[url] = self.by_url[final] = page
        return page

    def _read(self, page):
        page.tree = parse_html(page.html)
        base = page.url
        for node in page.tree.find_all("base"):
            if node.get("href"):
                base = urljoin(page.url, node.get("href"))
                break
        page.text = page.tree.text()
        for node in page.tree.find_all("a", "area"):
            href = node.get("href").strip()
            try:
                target = urljoin(base, href) if href and not href.startswith("#") else ""
            except ValueError:
                target = ""
            page.links.append((target if target.startswith("http") else "", node.label(), node))
        page.resources = collect_resources(page.tree, base, page.url)
        for resource in list(page.resources):
            if resource.kind == "stylesheet" and not resource.held_back:
                page.resources += self._css(resource.url, page.url, 0)
        scripts = [n for n in page.tree.find_all("script") if n.get("src")]
        page.js_shell = bool(page.requested is None and scripts and len(page.text) < 150
                             and len(page.links) < 2)

    def _css(self, url, page_url, depth):
        """External addresses inside our own stylesheets, following our own @imports."""
        if not self.source.owns(url) or depth > 3:
            return []
        if url not in self.css_files:
            if len(self.css_files) >= MAX_CSS_FILES:
                return []
            reply = self.source.get(url)
            self.css_files[url] = reply.text if reply.status == 200 else ""
            if reply.status == 0 or reply.status >= 400:
                self.broken.append((url, page_url, f"HTTP status {reply.status}"
                                    if reply.status else reply.error))
        where = f"in {self.source.display(url)}"
        found = list(css_resources(self.css_files[url], url, page_url, where))
        for resource in list(found):
            if resource.kind == "stylesheet":
                found += self._css(resource.url, page_url, depth + 1)
        return found


# --------------------------------------------------------------------------
# Checks
# --------------------------------------------------------------------------

class Checker:
    def __init__(self, site, rules, site_type="auto"):
        self.site = site
        self.source = site.source
        self.rules = rules
        self.type = site_type
        self.detected = "business"
        self.findings = []
        self.services = {}        # name -> {"service", "loaded", "unsure", "held", "requested"}
        self.unknown = {}         # host -> [Resource]
        self.cookies = []
        self.consent_tools = []
        self.legal_pages = {}
        first = urlsplit(self.source.start)
        self.own_domains = {h[4:] if h.startswith("www.") else h for h in self.source.own_hosts}
        self.loopback = self.source.mode == "url" and first.hostname in LOOPBACK

    # -- reporting

    def add(self, rule_id, status, summary, evidence=()):
        rule = self.rules[rule_id]
        self.findings.append({
            "id": rule_id, "area": rule["area"], "status": status, "title": rule["title"],
            "summary": clean(summary, 400), "evidence": [clean(e, 240) for e in evidence],
            "meaning": rule["meaning"], "legal_basis": rule["legal_basis"],
            "effective": rule["effective"], "fix": rule["fix"], "how_checked": rule["check"],
        })

    def show(self, url):
        return self.source.display(url)

    def where(self, urls, limit=5):
        urls = unique(self.show(u) for u in urls)
        rest = f" and {len(urls) - limit} more" if len(urls) > limit else ""
        return ", ".join(urls[:limit]) + rest

    def is_own(self, url):
        host = host_of(url)
        return any(host_matches(host, d) for d in self.own_domains)

    def run(self):
        self.scan_method()
        self.impressum()
        self.privacy()
        self.collect_services()
        self.third_parties()
        self.cookie_check()
        self.consent()
        self.privacy_cross_check()
        self.https()
        self.outdated_text()
        self.shop()
        self.accessibility()
        self.hygiene()
        return self.findings

    def scan_method(self):
        pages = self.site.pages
        note = f"{len(pages)} page(s) read"
        if self.site.not_visited:
            note += f", {self.site.not_visited} more linked page(s) not read (limit --max-pages)"
        browser_pages = [p for p in pages if p.requested is not None]
        if browser_pages:
            note += (f". Browser used on {len(browser_pages)} page(s): requests and cookies "
                     "were recorded before any click, without scrolling.")
        else:
            note += (". Static check only: HTML and first-party CSS were read. Requests that scripts "
                     "start later are not visible to this method.")
        self.add("scan.method", "INFO", note,
                 [f"{self.show(u)}: browser could not open the page ({e})"
                  for u, e in self.site.browser_errors])
        shells = [p.url for p in pages if p.js_shell]
        if shells:
            self.add("scan.js_rendered", "WARN",
                     "Almost no text or links were found in the HTML of: " + self.where(shells))

    # -- legal pages

    def find_link(self, page, pattern):
        """Return (state, target, label): ok | external | dead | unclear-label | button | None"""
        by_path = None
        best = None
        for target, label, node in page.links:
            if node.is_hidden:
                continue
            named = pattern.search(label)
            if not named:
                if target and self.source.owns(target) and pattern.search(
                        re.sub(r"[-_/.]", " ", urlsplit(target).path)):
                    by_path = by_path or ("unclear-label", target, label)
                continue
            href = node.get("href").strip()
            if href.startswith("#") and len(href) > 1:
                if any(n.get("id") == href[1:] or n.get("name") == href[1:]
                       for n in page.tree.walk()):
                    return "ok", page.url + href, label
                best = best or ("dead", href, label)
            elif not target:
                best = best or ("dead", href, label)
            elif self.source.owns(target):
                return "ok", target, label
            else:
                best = best or ("external", target, label)
        if best:
            return best
        if by_path:
            return by_path
        for node in page.tree.find_all("button"):
            if not node.is_hidden and pattern.search(node.label()):
                return "button", "", node.label()
        return None, "", ""

    def legal_link(self, rule_id, pattern, name):
        """Check a footer link on all pages. Returns (page, text) of the target or (None, '')."""
        problems, evidence, targets, notes = [], [], [], []
        only_shells = True
        for page in self.site.pages:
            state, target, label = self.find_link(page, pattern)
            here = self.show(page.url)
            if state == "ok":
                targets.append(target)
            elif state == "external":
                notes.append(f"{here}: link \"{clean(label, 40)}\" goes to another host: {target}")
            elif state == "button":
                notes.append(f"{here}: a button \"{clean(label, 40)}\" was found instead of a link")
            elif state == "unclear-label":
                notes.append(f"{here}: link to {self.show(target)} is labelled "
                             f"\"{clean(label, 40)}\", not {name}")
                targets.append(target)
            elif state == "dead":
                problems.append(page.url)
                evidence.append(f"{here}: link \"{clean(label, 40)}\" has no target "
                                f"(href=\"{clean(target, 40)}\")")
                only_shells = False
            elif not any(self.site.norm(t) == page.url for t in targets) \
                    and not pattern.search(re.sub(r"[-_/.]", " ", urlsplit(page.url).path)):
                problems.append(page.url)
                evidence.append(f"{here}: no link labelled {name} was found")
                only_shells = only_shells and page.js_shell

        result, result_text = None, ""
        for target in unique(targets):
            url = self.site.norm(target)
            page = self.site.by_url.get(url)
            if page is None:
                notes.append(f"{self.show(url)} was not opened (not an HTML page, or page limit reached)")
            elif page.tree is None:
                evidence.append(f"{self.show(url)} did not open: "
                                f"HTTP status {page.status or 'none'}")
                problems.append(url)
                only_shells = False
            elif result is None:
                result = page
                fragment = urlsplit(target).fragment
                node = next((n for n in page.tree.walk() if fragment and n.get("id") == fragment), None)
                result_text = node.text() if node is not None else page.text
        shown = evidence[:6] + ([f"... and {len(evidence) - 6} more"] if len(evidence) > 6 else [])
        if problems and only_shells:
            self.add(rule_id, "WARN", f"No {name} link was found, but the affected pages are built by "
                     "JavaScript, so the static check cannot judge this.", shown + notes[:3])
        elif problems:
            self.add(rule_id, self.rules[rule_id]["severity"],
                     f"No working {name} link on {len(unique(problems))} page(s).", shown + notes[:3])
        elif notes:
            self.add(rule_id, "WARN", f"The {name} link needs a look.", notes[:6])
        else:
            self.add(rule_id, "PASS", f"The {name} link was found on every page read and it opens.",
                     [self.where(targets)])
        return result, result_text

    def placeholder(self, rule_id, page, text, name):
        hits = unique(around(line, m) for line in text.split("\n") for m in PLACEHOLDER_RE.finditer(line))
        if hits:
            self.add(rule_id, "FAIL", f"Placeholder text was found on the {name} page.",
                     [f"{self.show(page.url)}: \"{h}\"" for h in hits[:6]])
        else:
            self.add(rule_id, "PASS", f"No known placeholder text was found on the {name} page.")

    def impressum(self):
        page, text = self.legal_link("impressum.link", IMPRESSUM_RE, "Impressum")
        self.legal_pages["impressum"] = page
        if page is None:
            return
        here = self.show(page.url)
        content = page.tree.text(skip=("nav", "header", "footer"))
        if len(content) < 80 and len(text) < 400:
            images = [n for n in page.tree.find_all("img")
                      if not any(a.tag in ("nav", "header", "footer") for a in n.ancestors())]
            if images:
                self.add("impressum.readable", "WARN",
                         "The Impressum page has almost no text, but it has an image.",
                         [f"{here}: {images[0].snippet()}"])
                return
            if not page.js_shell and len(text) < 80:
                self.add("impressum.readable", "WARN", "The Impressum page is almost empty.", [here])
                return
        if page.js_shell:
            return
        self.add("impressum.readable", "PASS", "The Impressum page contains readable text.")
        self.placeholder("impressum.placeholder", page, text, "Impressum")
        self.impressum_details(page, text, here)
        self.add("impressum.facts", "MANUAL", "The owner has to confirm that every detail is true "
                 "and complete.")

    def impressum_details(self, page, text, here):
        lines = text.split("\n")
        forms = {k for m in LEGAL_FORM_RE.finditer(text) for k, v in m.groupdict().items() if v}
        if "Unternehmergesellschaft" in text:
            forms.add("ug")
        mails = [n.get("href")[7:].split("?")[0] for n in page.tree.find_all("a")
                 if n.get("href").lower().startswith("mailto:")]
        phones = [n.get("href")[4:] for n in page.tree.find_all("a")
                  if n.get("href").lower().startswith("tel:")]

        def result(rule_id, found, ok, missing):
            if found and PLACEHOLDER_RE.search(found):
                return  # already reported as placeholder text
            if found:
                self.add(rule_id, "PASS", ok, [f"{here}: \"{clean(found, 80)}\""])
            else:
                self.add(rule_id, "WARN", missing + " (heuristic - verify by reading)", [here])

        name = ""
        match = LEGAL_FORM_RE.search(text)
        if match:
            name = next(line for line in lines if match.group(0) in line)
        elif NAME_LABEL_RE.search(text):
            name = NAME_LABEL_RE.search(text).group(0)
        else:
            for i, line in enumerate(lines[1:], 1):
                if STREET_RE.search(line):
                    if TWO_WORDS_RE.match(lines[i - 1]):
                        name = lines[i - 1]
                    break
        result("impressum.name", name, "Something that looks like a provider name was found.",
               "No name or company was recognised in the Impressum.")

        postcode, street = POSTCODE_RE.search(text), STREET_RE.search(text)
        if postcode and street:
            result("impressum.address", f"{around(text, street, 20)} / {postcode.group(0)}",
                   "Something that looks like a postal address was found.", "")
        elif re.search(r"\bPostfach\b", text):
            self.add("impressum.address", "WARN", "Only a P.O. box (Postfach) was recognised, no street "
                     "address (heuristic - verify by reading)", [here])
        else:
            missing = "postcode and town" if not postcode else "street and house number"
            result("impressum.address", "", "", f"No {missing} was recognised in the Impressum.")

        mail = EMAIL_RE.search(text) or EMAIL_AT_RE.search(text)
        protected = "cdn-cgi/l/email-protection" in page.html
        result("impressum.email", (mails and mails[0]) or (mail and mail.group(0))
               or (protected and "address hidden by Cloudflare e-mail protection"),
               "An e-mail address was found.", "No e-mail address was recognised in the Impressum.")

        phone = PHONE_RE.search(text)
        contact = next((p for p in self.site.pages if any(
            f.find_all("textarea") for f in p.tree.find_all("form"))), None)
        if phones or phone:
            result("impressum.second_contact", phones[0] if phones else phone.group(0),
                   "A phone number was found.", "")
        elif contact:
            self.add("impressum.second_contact", "WARN", "No phone number was recognised in the "
                     "Impressum; a contact form was found on the site (heuristic - verify by reading)",
                     [f"form on {self.show(contact.url)}"])
        else:
            result("impressum.second_contact", "", "",
                   "No phone number or other direct channel was recognised in the Impressum.")

        vat = VAT_RE.search(text)
        result("impressum.vat_id", vat and vat.group(0), "Something that looks like a USt-IdNr. or "
               "W-IdNr. was found.", "No USt-IdNr. or W-IdNr. was recognised in the Impressum.")

        if forms:
            number, court = REG_NUMBER_RE.search(text), REG_COURT_RE.search(text)
            if number and court:
                result("impressum.register", f"{court.group(0)} / {number.group(0)}",
                       "A register and a number were found.", "")
            else:
                gone = " and ".join(w for w, ok in (("register court", court), ("register number", number))
                                    if not ok)
                result("impressum.register", "", "",
                       f"The text names a registered legal form, but no {gone} was recognised.")
        if forms & {"gmbh", "ug", "ag", "ev", "eg"}:
            match = REPRESENTATIVE_RE.search(text)
            result("impressum.representative", match and around(text, match, 30),
                   "Wording for an authorised representative was found.",
                   "The text names a company, but no representative (for example Geschäftsführer) "
                   "was recognised.")
        if "ug" in forms:
            ok = re.search(r"(UG|Unternehmergesellschaft)\s*\(haftungsbeschränkt\)", text)
            result("impressum.ug_suffix", ok and ok.group(0), "The suffix was found.",
                   "\"UG\" was found without \"(haftungsbeschränkt)\".")

    def privacy(self):
        page, text = self.legal_link("privacy.link", PRIVACY_RE, "Datenschutzerklärung")
        self.legal_pages["privacy"] = page
        self.privacy_text = text
        if page is not None and not page.js_shell:
            self.placeholder("privacy.placeholder", page, text, "Datenschutzerklärung")
            self.add("privacy.content", "MANUAL", "A person has to read the text; this tool only "
                     "compares service names.")

    # -- third parties

    def collect_services(self):
        def slot(service):
            return self.services.setdefault(service.name, {
                "service": service, "loaded": [], "unsure": [], "held": [], "requested": [],
                "forms": []})

        for page in self.site.pages:
            for res in page.resources:
                service = find_service(res.url)
                if self.is_own(res.url):
                    if SELF_HOSTED_MATOMO.search(res.url):
                        service = Service("Matomo (self-hosted)", "embed", (), mention=r"matomo|piwik")
                    else:
                        continue
                if res.kind == "form":
                    if self.is_own(res.url):
                        continue
                    host = host_of(res.url)
                    slot(service or Service(host, "form", (host,), mention=re.escape(host)))[
                        "forms"].append(res)
                elif service is None:
                    self.unknown.setdefault(host_of(res.url), []).append(res)
                else:
                    slot(service)["held" if res.held_back else "unsure" if res.unsure
                                  else "loaded"].append(res)
            for url, in_embed in page.requested or ():
                if self.is_own(url):
                    if SELF_HOSTED_MATOMO.search(url):
                        slot(Service("Matomo (self-hosted)", "embed", (), mention=r"matomo|piwik"))[
                            "requested"].append(Resource(url, page.url, url, "request"))
                    continue
                if in_embed:  # belongs to the iframe, which is reported itself
                    continue
                service = find_service(url)
                res = Resource(url, page.url, f"requested on load: {url}", "request")
                if service:
                    slot(service)["requested"].append(res)
                else:
                    self.unknown.setdefault(host_of(url), []).append(res)
        self.consent_tools = self.detect_consent_tools()

    def detect_consent_tools(self):
        found = {}
        for page in self.site.pages:
            blob = []
            for node in page.tree.walk():
                if node.tag == "a":
                    continue
                blob += [node.get(k) for k in ("src", "href", "id", "class", "data-src")]
                if node.tag == "script":
                    blob.append(node.raw()[:20000])
            blob += [url for url, _ in page.requested or ()]
            blob = "\n".join(b for b in blob if b)
            for name, pattern in CONSENT_TOOLS.items():
                match = re.search(pattern, blob, re.I)
                if match:
                    found.setdefault(name, f"{self.show(page.url)}: {around(blob, match, 30)}")
            match = GENERIC_CONSENT.search(blob)
            if match:
                found.setdefault("", f"{self.show(page.url)}: {around(blob, match, 30)}")
        if len(found) > 1:
            found.pop("", None)
        return [{"name": name or "unnamed or self-built banner", "evidence": evidence}
                for name, evidence in found.items()]

    @property
    def browser_used(self):
        return any(p.requested is not None for p in self.site.pages)

    def judge(self, slot):
        """Return (severity key, sentence, resources) for a font or tracker service."""
        if slot["requested"]:
            return "hard", "was requested by the browser before any click", slot["requested"]
        in_html = slot["loaded"] + slot["unsure"]
        if self.browser_used and in_html:
            return "soft", "is in the HTML but was not requested on first load in the browser", in_html
        if slot["loaded"]:
            if all(r.kind == "preconnect" for r in slot["loaded"]):
                return "soft", "is contacted through a preconnect hint", slot["loaded"]
            return "hard", "is loaded directly by the page", slot["loaded"]
        if slot["unsure"]:
            return "soft", "is loaded by an inline script that mentions consent; the static check " \
                   "cannot tell whether it waits", slot["unsure"]
        return "held", "is in the HTML but held back (blocked type or data attribute)", slot["held"]

    def evidence_for(self, resources, limit=4):
        lines = unique(f"{self.show(r.page)}: {r.evidence}" for r in resources)
        rest = [f"... and {len(lines) - limit} more"] if len(lines) > limit else []
        return lines[:limit] + rest

    def third_parties(self):
        note = "" if self.browser_used else " (static check: script-injected requests are not visible)"
        clear = "PASS"
        if any(p.js_shell for p in self.site.pages):
            clear, note = "INFO", ", but pages built by JavaScript cannot be judged without --browser"
        seen = {"fonts": 0, "tracker": 0, "embed": 0}
        blocker = [t["name"] for t in self.consent_tools]
        for name, slot in self.services.items():
            category = slot["service"].category
            if category not in seen or not any(slot[k] for k in ("loaded", "unsure", "held", "requested")):
                continue
            seen[category] += 1
            level, sentence, resources = self.judge(slot)
            evidence = self.evidence_for(resources)
            if category == "fonts":
                status = {"hard": "FAIL", "soft": "WARN", "held": "INFO"}[level]
                self.add("thirdparty.google_fonts", status, f"{name} {sentence}.", evidence)
            elif category == "tracker":
                status = {"hard": "FAIL", "soft": "WARN", "held": "INFO"}[level]
                if status == "FAIL" and blocker and not self.browser_used:
                    status = "WARN"
                    sentence += (f". A consent tool was detected ({', '.join(blocker)}); only --browser "
                                 "can show whether it blocks this")
                self.add("thirdparty.trackers", status, f"{name} {sentence}.", evidence)
            else:
                status = "INFO" if level == "held" else "WARN"
                if level == "hard" and blocker and not self.browser_used:
                    sentence += (f". A consent tool was detected ({', '.join(blocker)}); only --browser "
                                 "can show whether it blocks this")
                if "nocookie" in name and status == "WARN":
                    sentence += "; the nocookie address still contacts Google"
                elif "Matomo" in name and status == "WARN":
                    sentence += ("; whether consent is needed depends on its settings (cookies, "
                                 "reading device features)")
                self.add("thirdparty.embeds", status, f"{name} {sentence}.", evidence)
        if not seen["fonts"]:
            self.add("thirdparty.google_fonts", clear, f"No request to Google Fonts was found{note}.")
        if not seen["tracker"]:
            self.add("thirdparty.trackers", clear, f"No known tracker was found{note}.")
        if not seen["embed"]:
            self.add("thirdparty.embeds", clear, f"No known external embed was found{note}.")

        other = [(n, s) for n, s in self.services.items()
                 if s["service"].category in ("cdn", "payment", "consent", "form")
                 and any(s[k] for k in ("loaded", "requested", "held"))]
        if other:
            self.add("thirdparty.cdn", "INFO", "Files are loaded from: "
                     + ", ".join(n for n, _ in other) + ".",
                     [line for _, s in other for line in
                      self.evidence_for(s["requested"] or s["loaded"] or s["held"], 1)])
        if self.unknown:
            active = any(r.kind in ("script", "iframe", "request") and not r.held_back
                         for rs in self.unknown.values() for r in rs)
            self.add("thirdparty.unknown", "WARN" if active else "INFO",
                     f"{len(self.unknown)} further third-party host(s): "
                     + ", ".join(list(self.unknown)[:8]) + ".",
                     [line for rs in list(self.unknown.values())[:8]
                      for line in self.evidence_for(rs, 1)])

    # -- cookies and consent

    def static_cookies(self):
        out = []
        for key, value in self.site.first_response.headers:
            if key.lower() != "set-cookie":
                continue
            parts = [p.strip() for p in value.split(";")]
            name = parts[0].split("=", 1)[0]
            attrs = {k.strip().lower(): v.strip() for k, _, v in (p.partition("=") for p in parts[1:])}
            days = None
            if attrs.get("max-age", "").lstrip("-").isdigit():
                days = int(attrs["max-age"]) / 86400
            elif attrs.get("expires"):
                try:
                    when = email.utils.parsedate_to_datetime(attrs["expires"])
                    if when.tzinfo is None:
                        when = when.replace(tzinfo=timezone.utc)
                    days = (when - datetime.now(timezone.utc)).total_seconds() / 86400
                except (TypeError, ValueError):
                    pass
            out.append({"name": name, "lifetime_days": None if days is None else round(days, 1),
                        "domain": attrs.get("domain", "").lstrip(".")
                        or host_of(self.site.first_response.url)})
        return out

    def cookie_check(self):
        if self.source.mode == "folder" and not self.browser_used:
            self.add("cookies.other", "INFO", "Cookies cannot be checked in a folder without --browser.")
            return
        cookies = self.site.browser.cookies() if self.browser_used else []
        names = {c["name"] for c in cookies}
        cookies += [c for c in self.static_cookies() if c["name"] not in names]
        for cookie in cookies:
            own = self.is_own("http://" + cookie["domain"]) or cookie["domain"] in LOOPBACK
            cookie["party"] = "first" if own else "third"
            cookie["tracking"] = bool(TRACKING_COOKIE.search(cookie["name"]))
        self.cookies = cookies

        def line(cookie):
            days = cookie["lifetime_days"]
            life = "until the browser closes" if days is None else f"{days} days"
            return f"{cookie['name']} ({cookie['party']} party, {cookie['domain']}, lifetime: {life})"

        tracking = [c for c in cookies if c["tracking"]]
        other = [c for c in cookies if not c["tracking"]]
        method = "before any click" if self.browser_used else "by the first response of the server"
        if tracking:
            self.add("cookies.tracking", "FAIL", f"{len(tracking)} known tracking cookie(s) were set "
                     f"{method}.", [line(c) for c in tracking])
        else:
            self.add("cookies.tracking", "PASS", f"No known tracking cookie was set {method}.")
        if other:
            self.add("cookies.other", "INFO", f"{len(other)} other cookie(s) were set {method}.",
                     [line(c) for c in other])

    def consent(self):
        trackers = [(n, self.judge(s)[0]) for n, s in self.services.items()
                    if s["service"].category == "tracker"]
        firing = [n for n, level in trackers if level == "hard"]
        maybe = [n for n, level in trackers if level != "hard"]
        if self.consent_tools:
            self.add("consent.tool", "INFO", "Consent tool detected: "
                     + ", ".join(t["name"] for t in self.consent_tools) + ".",
                     [t["evidence"] for t in self.consent_tools])
        elif firing:
            self.add("consent.tool", "FAIL", "Trackers were found, but no consent tool was detected.",
                     ["Trackers: " + ", ".join(firing)])
        elif maybe:
            self.add("consent.tool", "WARN", "Tracker code was found, but no known consent tool was "
                     "detected.", ["Trackers: " + ", ".join(maybe)])
        else:
            self.add("consent.tool", "INFO", "No consent tool and no tracker was found.")
        if self.consent_tools or trackers:
            self.add("consent.quality", "MANUAL", "This tool does not judge whether rejecting is as easy "
                     "as accepting.")

    def privacy_cross_check(self):
        page = self.legal_pages.get("privacy")
        names = {}
        for name, slot in self.services.items():
            names[name] = slot["service"].mention or re.escape(name.lower())
        for host in self.unknown:
            names[host] = re.escape(".".join(host.split(".")[-2:]))
        if page is None or page.js_shell:
            return
        here = self.show(page.url)
        if not names:
            self.add("privacy.services_named", "PASS", "No third-party service was found that the "
                     "privacy page would have to cover.")
            return
        missing = [n for n, pattern in names.items()
                   if not re.search(pattern, self.privacy_text, re.I)]
        if missing:
            self.add("privacy.services_named", "WARN", "Found on the site but not mentioned by name on the "
                     "privacy page: " + ", ".join(missing) + ".", [here])
        else:
            self.add("privacy.services_named", "PASS", "All detected services are mentioned by name: "
                     + ", ".join(names) + ".", [here])

    # -- https

    def https(self):
        start = urlsplit(self.source.start)
        if self.source.mode == "folder" or (self.loopback and start.scheme == "http"):
            self.add("https.redirect", "INFO", "Redirect, certificate and HSTS were not checked: this is a "
                     "local folder or address. Check again on the live address.")
        else:
            final_https = urlsplit(self.site.first_response.url).scheme == "https"
            if not final_https:
                if start.port in (None, 80) and https_works(start.hostname, self.source.timeout):
                    self.add("https.redirect", "WARN", "The site also works over https, but the http "
                             "address does not redirect to it.", [self.site.first_response.url])
                else:
                    self.add("https.redirect", "FAIL", "The site is served over http without a redirect to "
                             "https.", [self.site.first_response.url])
            elif start.port in (None, 80, 443):
                self.add("https.redirect", *check_http_redirect(start.hostname, self.source.timeout))
            if final_https:
                port = urlsplit(self.site.first_response.url).port or 443
                self.add("https.certificate", *check_certificate(
                    host_of(self.site.first_response.url), port, self.source.timeout))
                hsts = self.site.first_response.header("strict-transport-security")
                self.add("https.hsts", "INFO", f"HSTS header: {hsts}" if hsts else
                         "No HSTS header was sent.")

        plain, forms, any_form = [], [], False
        for page in self.site.pages:
            any_form = any_form or bool(page.tree.find_all("form"))
            for res in page.resources:
                if (urlsplit(res.url).scheme != "http" or host_of(res.url) in LOOPBACK
                        or host_of(res.url) == host_of(LOCAL_BASE)):
                    continue
                if self.source.owns(res.url) and "http://" not in res.evidence.lower():
                    continue  # relative address; the page itself is reported by the redirect check
                (forms if res.kind == "form" else plain).append(res)
        if plain:
            self.add("https.mixed_content", "WARN", f"{len(plain)} file(s) are requested over http.",
                     self.evidence_for(plain))
        else:
            self.add("https.mixed_content", "PASS", "No file requested over http was found.")
        if forms:
            self.add("https.forms", "FAIL", f"{len(forms)} form(s) are sent to an http address.",
                     self.evidence_for(forms))
        elif any_form:
            self.add("https.forms", "PASS", "No form is sent to an http address.")

    # -- outdated text

    def outdated_text(self):
        odr, laws = [], []
        for page in self.site.pages:
            here = self.show(page.url)
            hits = []
            for target, label, node in page.links:
                if ODR_URL_RE.search(node.get("href")):
                    hits.append(f"{here}: {node.snippet()}")
            if not hits:
                for line in page.text.split("\n"):
                    match = ODR_URL_RE.search(line) or ODR_TEXT_RE.search(line)
                    if match and not ODR_ENDED_RE.search(line):
                        hits.append(f"{here}: \"{around(line, match)}\"")
            odr += hits
            for pattern, _name in OLD_LAW:
                match = pattern.search(page.text)
                if match:
                    laws.append(f"{here}: \"{around(page.text, match, 25)}\"")
        if odr:
            self.add("odr.link", "WARN", "A reference to the EU ODR platform was found.",
                     unique(odr)[:6])
        else:
            self.add("odr.link", "PASS", "No reference to the EU ODR platform was found.")
        if laws:
            self.add("text.outdated_law", "WARN", "References to replaced laws (TMG, TTDSG) were found.",
                     unique(laws)[:6])
        else:
            self.add("text.outdated_law", "PASS", "No reference to TMG or TTDSG was found.")
        self.add("vsbg.notice", "MANUAL", "Whether a statement about consumer arbitration is needed "
                 "depends on facts this tool cannot see.")

    # -- shop

    def shop(self):
        strong, booking, prices, subscription = [], [], [], []
        labels = []
        for page in self.site.pages:
            here = self.show(page.url)
            for target, label, node in page.links:
                labels.append((label, node))
                if SHOP_LABEL_RE.search(label) or (target and self.source.owns(target)
                                                   and SHOP_PATH_RE.search(urlsplit(target).path)):
                    strong.append(f"{here}: link \"{clean(label, 50)}\" -> {clean(node.get('href'), 60)}")
                elif BOOKING_RE.search(label):
                    booking.append(f"{here}: link \"{clean(label, 60)}\"")
            for node in page.tree.find_all("button", "input"):
                label = node.label()
                labels.append((label, node))
                if SHOP_LABEL_RE.search(label):
                    strong.append(f"{here}: button \"{clean(label, 60)}\"")
                elif BOOKING_RE.search(label):
                    booking.append(f"{here}: button \"{clean(label, 60)}\"")
            for node in page.tree.walk():
                if re.search(r"schema\.org/(Product|Offer)\b", node.get("itemtype")):
                    strong.append(f"{here}: {node.snippet()}")
                if node.tag == "script" and node.get("type").lower() == "application/ld+json":
                    match = re.search(r"\"@type\"\s*:\s*\[?\s*\"Product\"", node.raw())
                    if match:
                        strong.append(f"{here}: structured data with type Product")
            found = PRICE_RE.findall(page.text)
            if found:
                prices.append(f"{here}: {len(found)} price(s)")
            match = SUBSCRIPTION_RE.search(page.text)
            if match:
                subscription.append(f"{here}: \"{around(page.text, match, 25)}\"")

        self.detected = "shop" if strong else "business"
        is_shop = self.type == "shop" or (self.type == "auto" and bool(strong))
        self.is_shop = is_shop
        if self.type == "business":
            self.add("shop.detected", "INFO", "Shop checks were switched off with --type business.",
                     unique(strong)[:3])
            return
        if not is_shop:
            extra = " Prices were found, but no basket or checkout." if prices else ""
            self.add("shop.detected", "INFO", "No basket, checkout or product data was found." + extra,
                     prices[:3])
            if booking:
                self.add("shop.booking", "MANUAL", "Booking or reservation wording was found.",
                         unique(booking)[:4])
            return
        self.add("shop.detected", "INFO", "Shop signals were found." if strong else
                 "Shop checks were switched on with --type shop.", unique(strong)[:5])

        def has(pattern, exclude=None):
            return next((clean(label, 60) for label, node in labels if pattern.search(label)
                         and not (exclude and exclude.search(label)) and not node.is_hidden), "")

        for rule_id, name, pattern, exclude in (
                ("shop.withdrawal_info", "Widerrufsbelehrung", WITHDRAWAL_INFO_RE, WITHDRAWAL_FUNCTION_RE),
                ("shop.terms", "AGB", TERMS_RE, None),
                ("shop.shipping", "shipping or delivery information", SHIPPING_RE, None),
                ("shop.payment", "payment information", PAYMENT_RE, re.compile("zahlungspflichtig", re.I)),
                ("shop.withdrawal_function", "withdrawal function (for example \"Vertrag widerrufen\")",
                 WITHDRAWAL_FUNCTION_RE, None)):
            label = has(pattern, exclude)
            if label:
                self.add(rule_id, "PASS", f"A link or button for {name} was found.", [f"\"{label}\""])
            else:
                self.add(rule_id, "WARN", f"No link or button for {name} was found on the pages read.")
        self.add("shop.order_button", "MANUAL", "Needs a real walk through the checkout.")
        self.add("shop.prices", "MANUAL", "Needs a look at real product pages and the basket.")
        if subscription:
            self.add("shop.cancellation", "MANUAL", "Subscription wording was found.", subscription[:3])

    # -- accessibility signals

    def accessibility(self):
        no_lang, no_alt, no_label, no_text = [], [], [], []
        for page in self.site.pages:
            here = self.show(page.url)
            html = page.tree.find_all("html")
            if not html or not html[0].get("lang").strip():
                no_lang.append(page.url)
            labelled = {n.get("for") for n in page.tree.find_all("label") if n.get("for")}
            for node in page.tree.walk():
                if node.is_hidden:
                    continue
                if node.tag == "img" and "alt" not in node.attrs \
                        and node.get("role") not in ("presentation", "none") \
                        and node.get("aria-hidden") != "true":
                    no_alt.append(f"{here}: {node.snippet()}")
                elif node.tag in ("input", "select", "textarea"):
                    if node.get("type").lower() in ("hidden", "submit", "button", "reset", "image"):
                        continue
                    if (node.get("id") in labelled and node.get("id")) or node.get("aria-label") \
                            or node.get("aria-labelledby") or node.get("title") \
                            or any(a.tag == "label" for a in node.ancestors()):
                        continue
                    no_label.append(f"{here}: {node.snippet()}")
                elif node.tag == "a" and node.get("href") and not node.label() \
                        and not node.get("aria-labelledby") and node.get("aria-hidden") != "true":
                    no_text.append(f"{here}: {node.snippet()}")

        def signal(rule_id, items, bad, good):
            items = unique(items)
            more = [f"... and {len(items) - 5} more"] if len(items) > 5 else []
            self.add(rule_id, "WARN" if items else "PASS",
                     f"{len(items)} {bad}. This is a signal, not a WCAG audit." if items else good,
                     items[:5] + more)

        signal("a11y.lang", [self.show(u) for u in no_lang], "page(s) without a lang attribute",
               "Every page read has a lang attribute.")
        signal("a11y.images_alt", no_alt, "image(s) without an alt attribute",
               "Every image found has an alt attribute.")
        signal("a11y.form_labels", no_label, "form field(s) without a label",
               "No form field without a label was found.")
        signal("a11y.empty_links", no_text, "link(s) without text", "No link without text was found.")

        if self.is_shop:
            link = next((clean(label, 60) for page in self.site.pages for _t, label, node in page.links
                         if A11Y_STATEMENT_RE.search(label) and not node.is_hidden), "")
            if link:
                self.add("a11y.statement", "PASS", "A link to accessibility information was found.",
                         [f"\"{link}\""])
            else:
                self.add("a11y.statement", "WARN", "No link to accessibility information (for example "
                         "Barrierefreiheit) was found. Relevant only if the BFSG applies.")
        self.add("a11y.bfsg_scope", "MANUAL", "Depends on the size of the business and on what consumers "
                 "can do on the site.")

    # -- launch hygiene

    def hygiene(self):
        titles, bad = {}, []
        noindex, sample, favicon = [], [], False
        legal = {p.url for p in self.legal_pages.values() if p is not None}
        for page in self.site.pages:
            here = self.show(page.url)
            title = next((n.text().replace("\n", " ") for n in page.tree.find_all("title")
                          if not any(a.tag == "svg" for a in n.ancestors())), "")
            if not title:
                bad.append(f"{here}: no title")
            elif DEFAULT_TITLE_RE.match(title.strip()):
                bad.append(f"{here}: default title \"{clean(title, 60)}\"")
            else:
                titles.setdefault(title, []).append(page.url)
            robots = " ".join(n.get("content") for n in page.tree.find_all("meta")
                              if n.get("name").lower() in ("robots", "googlebot"))
            if re.search(r"noindex|\bnone\b", f"{robots} {page.header('x-robots-tag')}", re.I) \
                    and page.url not in legal:
                noindex.append(page.url)
            if page.url not in legal:
                match = re.search(r"lorem ipsum", page.text, re.I)
                if match:
                    sample.append(f"{here}: \"{around(page.text, match)}\"")
            favicon = favicon or any("icon" in n.get("rel").lower().split()
                                     for n in page.tree.find_all("link"))
        bad += [f"same title \"{clean(t, 60)}\" on {self.where(urls)}"
                for t, urls in titles.items() if len(urls) > 1]
        self.add("hygiene.title", "WARN" if bad else "PASS",
                 "Page titles are missing, left on a default or repeated." if bad else
                 "Every page read has its own title.", bad[:6])
        if noindex:
            self.add("hygiene.noindex", "WARN", f"noindex is set on {len(noindex)} page(s).",
                     [self.where(noindex)])
        else:
            self.add("hygiene.noindex", "PASS", "No noindex setting was found (legal pages not counted).")
        root = urlsplit(self.site.norm(self.source.start))
        robots = self.source.get(urlunsplit((root.scheme, root.netloc, "/robots.txt", "", "")))
        if robots.status == 200 and not robots.is_html and robots_blocks_all(robots.text):
            self.add("hygiene.robots_txt", "WARN", "robots.txt contains \"Disallow: /\" for all.")
        if not favicon:
            reply = self.source.get(urlunsplit((root.scheme, root.netloc, "/favicon.ico", "", "")))
            favicon = reply.status == 200
        self.add("hygiene.favicon", "PASS" if favicon else "WARN",
                 "A favicon was found." if favicon else "No favicon was found.")
        if sample:
            self.add("hygiene.sample_text", "WARN", "Sample text was found.", sample[:5])

        broken = list(self.site.broken)
        if self.source.mode == "folder":
            broken += self.missing_files()
        lines = unique(f"{self.show(url)} ({reason})" + (f", linked from {self.show(src)}" if src else "")
                       for url, src, reason in broken)
        if lines:
            self.add("hygiene.broken_links", "WARN", f"{len(lines)} internal address(es) did not open.",
                     lines[:8] + ([f"... and {len(lines) - 8} more"] if len(lines) > 8 else []))
        else:
            self.add("hygiene.broken_links", "PASS", "No broken internal link was found on the pages read.")

    def missing_files(self):
        """In a folder every address can be looked up, so links beyond the page limit count too."""
        known = {url for url, _, _ in self.site.broken}
        out = []
        for page in self.site.pages:
            targets = [t for t, _l, _n in page.links] + [r.url for r in page.resources
                                                         if r.kind not in ("form", "inline-script")]
            for target in unique(self.site.norm(t) for t in targets if t and self.source.owns(t)):
                if target not in known and self.source.get(target).status == 404:
                    known.add(target)
                    out.append((target, page.url, "file not found"))
        return out


def robots_blocks_all(text):
    agents, in_rules, blocked = set(), False, False
    for line in text.splitlines():
        key, _, value = line.split("#", 1)[0].partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if in_rules:
                agents, in_rules = set(), False
            agents.add(value)
        elif key in ("allow", "disallow"):
            in_rules = True
            if "*" in agents and key == "disallow" and value == "/":
                blocked = True
            if "*" in agents and key == "allow" and value == "/":
                return False
    return blocked


def https_works(host, timeout=20, port=443):
    """True if https://host/ answers with an accepted certificate and does not lead back to http."""
    url = f"https://{host}/" if port == 443 else f"https://{host}:{port}/"
    opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=tls_context()))
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with opener.open(request, timeout=timeout):
            return True
    except urllib.error.HTTPError as exc:
        with exc:
            location = exc.headers.get("Location")
        return exc.code in (301, 302, 303, 307, 308) and bool(location) \
            and urlsplit(urljoin(url, location)).scheme == "https"
    except (OSError, http.client.HTTPException):
        return False


def check_http_redirect(host, timeout=20, port=80):
    """Return (status, summary, evidence) for http://host/ of a site that works over https."""
    url = f"http://{host}/" if port == 80 else f"http://{host}:{port}/"
    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with opener.open(request, timeout=timeout) as reply:
            return "WARN", "The http address answers without redirecting to https.", \
                [f"{url} -> HTTP status {reply.status}"]
    except urllib.error.HTTPError as exc:
        with exc:
            location = urljoin(url, exc.headers.get("Location") or "")
            line = [f"{url} -> HTTP status {exc.code}, Location: {exc.headers.get('Location')}"]
        if exc.code in (301, 302, 303, 307, 308):
            if urlsplit(location).scheme == "https":
                return "PASS", "The http address redirects to https.", line
            return "WARN", "The http address redirects, but not to https.", line
        return "WARN", "The http address answers with an error instead of a redirect.", line
    except (OSError, http.client.HTTPException) as exc:
        return "INFO", "The http address does not answer, so there is nothing to redirect.", \
            [f"{url}: {clean(getattr(exc, 'reason', exc))}"]


def check_certificate(host, port=443, timeout=20):
    context = tls_context()
    if not context.get_ca_certs() and not ssl.get_default_verify_paths().capath:
        return "INFO", "This Python has no CA certificates, so the certificate was not checked.", []
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            with context.wrap_socket(sock, server_hostname=host) as tls:
                return judge_expiry(tls.getpeercert()["notAfter"])
    except ssl.SSLCertVerificationError as exc:
        line = [f"{host}: {exc.verify_message}"]
        if exc.verify_code in UNKNOWN_ISSUER:
            return "WARN", ("This computer does not know the issuer of the certificate. Either the server "
                            "does not send its intermediate certificate, or the CA list used by this "
                            "Python is incomplete. Open the address in a browser on another device."), line
        return "FAIL", "The certificate was not accepted.", line
    except (OSError, ssl.SSLError) as exc:
        return "WARN", "The certificate could not be read.", [f"{host}: {clean(exc)}"]


def judge_expiry(not_after, now=None):
    days = int((ssl.cert_time_to_seconds(not_after) - (now or time.time())) // 86400)
    if days < 0:
        return "FAIL", "The certificate has expired.", [f"valid until {not_after}"]
    if days < CERT_WARN_DAYS:
        return "WARN", f"The certificate expires in {days} day(s).", [f"valid until {not_after}"]
    return "PASS", f"The certificate is valid for another {days} days.", [f"valid until {not_after}"]


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------

def run_check(target, max_pages=15, site_type="auto", delay=1.0, browser=False, browser_offline=False,
              rules_file=RULES_FILE):
    """Run all checks and return the report as a dict (the --json shape)."""
    rules, reviewed = load_rules(rules_file)
    if re.match(r"https?://", target, re.I):
        source = HttpSource(target, delay)
    elif Path(target).is_dir():
        source = FolderSource(target)
    else:
        raise CheckError(f"{target} is neither a folder nor an address starting with http:// or https://")
    session, browser_note = None, ""
    if browser:
        try:
            session = Browser(source, browser_offline)
        except BrowserUnavailable as exc:
            browser_note = f"--browser was requested but could not be used: {exc}. Static check only."
    try:
        site = Site(source, max_pages, session).crawl()
        checker = Checker(site, rules, site_type)
        findings = checker.run()
    finally:
        if session:
            session.close()
    if browser_note:
        findings[0]["evidence"].insert(0, browser_note)
    findings.sort(key=lambda f: STATUSES.index(f["status"]))
    counts = {s.lower(): sum(f["status"] == s for f in findings) for s in STATUSES}
    parties = []
    for name, slot in checker.services.items():
        everything = slot["requested"] + slot["loaded"] + slot["unsure"] + slot["held"] + slot["forms"]
        parties.append({"name": name, "category": slot["service"].category,
                        "hosts": sorted({host_of(r.url) for r in everything}),
                        "pages": unique(source.display(r.page) for r in everything)})
    for host, resources in checker.unknown.items():
        parties.append({"name": host, "category": "unknown", "hosts": [host],
                        "pages": unique(source.display(r.page) for r in resources)})
    return {
        "tool": "de-site-launch", "version": VERSION, "target": target,
        "checked_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "rules_last_reviewed": reviewed,
        "mode": source.mode, "method": "browser" if checker.browser_used else "static",
        "type": {"requested": site_type, "detected": checker.detected},
        "pages": [{"url": source.display(p.url), "status": p.status} for p in site.pages],
        "third_parties": parties, "cookies": checker.cookies,
        "consent_tools": [t["name"] for t in checker.consent_tools],
        "findings": findings, "summary": counts,
        "exit_code": 2 if counts["fail"] else 0, "disclaimer": DISCLAIMER,
    }


HEADINGS = {
    "FAIL": "FAIL - fix before launch", "WARN": "WARN - look at these",
    "MANUAL": "MANUAL - a person has to check", "INFO": "INFO", "PASS": "PASS",
}
AREAS = {"legal": "legal", "accessibility": "accessibility signal", "hygiene": "launch hygiene, not legal",
         "scan": "scan"}


def format_report(report):
    out = [f"de-site-launch {report['version']} - {clean(report['target'], 200)}",
           f"Rules last reviewed: {report['rules_last_reviewed']}. Method: {report['method']}. "
           f"Pages read: {len(report['pages'])}."]

    def para(label, text):
        out.append(textwrap.fill(text, 100, initial_indent=f"    {label:<9}", subsequent_indent=" " * 13,
                                 break_long_words=False, break_on_hyphens=False))

    for status in STATUSES:
        group = [f for f in report["findings"] if f["status"] == status]
        if not group:
            continue
        out += ["", f"== {HEADINGS[status]} ({len(group)})"]
        for finding in group:
            if status == "PASS":
                out.append(textwrap.fill(f"{finding['title']}: {finding['summary']}", 100,
                                         initial_indent="  ", subsequent_indent="    "))
                continue
            out += ["", f"  [{status}] {finding['title']}  ({finding['id']}; {AREAS[finding['area']]})"]
            para("Found:", finding["summary"])
            out += [f"             - {line}" for line in finding["evidence"]]
            if status == "INFO" and not finding["evidence"]:
                continue
            para("Means:", finding["meaning"])
            for basis in finding["legal_basis"]:
                out.append(f"    Basis:   {basis['text']} - {basis['url']}")
            para("Do:", finding["fix"])
    counts = report["summary"]
    out += ["", "Summary: " + ", ".join(f"{counts[s.lower()]} {s}" for s in STATUSES) + ".",
            report["disclaimer"]]
    return "\n".join(out)


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # argparse would exit with 2, which means FAIL here
        self.print_usage(sys.stderr)
        print(f"error: {message}", file=sys.stderr)
        raise SystemExit(1)


def build_parser():
    parser = _Parser(prog="site_check.py", description="Technical pre-launch check for websites of "
                     "businesses in Germany. For sites you own or are building.",
                     epilog=f"{OWN_SITES_ONLY} {DISCLAIMER}")
    parser.add_argument("--version", action="version", version=VERSION)
    commands = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)
    check = commands.add_parser("check", help="check a live or staging address, or a built folder",
                                epilog=f"{OWN_SITES_ONLY} {DISCLAIMER}")
    check.add_argument("target", metavar="URL_OR_LOCAL_DIR")
    check.add_argument("--max-pages", type=int, default=15, help="pages to read (default 15)")
    check.add_argument("--type", choices=("auto", "business", "shop"), default="auto",
                       help="shop forces the shop checks, business switches them off")
    check.add_argument("--json", action="store_true", help="print the report as JSON")
    check.add_argument("--delay", type=float, default=1.0, help="seconds between requests (default 1.0)")
    check.add_argument("--browser", action="store_true",
                       help="also open the pages in Chromium (needs Playwright) and record requests and "
                            "cookies before any click")
    return parser


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.max_pages < 1 or args.delay < 0:
        parser.error("--max-pages must be at least 1 and --delay must not be negative")
    try:
        report = run_check(args.target, args.max_pages, args.type, args.delay, args.browser)
    except CheckError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("stopped", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_report(report))
    return report["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
