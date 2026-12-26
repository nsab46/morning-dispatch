#!/usr/bin/env python3
"""Build Ned's Morning Dispatch (EPUB 3) from content.json.

Usage: python3 build.py content.json out_dir
Outputs out_dir/digest.epub plus out_dir/preview.html (print-render check).
The template is fixed; only content.json changes day to day.
"""
import json, sys, os, zipfile, uuid, html, datetime, math
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FONTS = {
    "serif": "SourceSerif4-Regular.ttf",
    "serif-it": "SourceSerif4-It.ttf",
    "serif-bold": "SourceSerif4-Bold.ttf",
    "sans": "SourceSans3-Regular.ttf",
    "sans-semi": "SourceSans3-Semibold.ttf",
}
START = datetime.date(2026, 12, 19)
IMG_FONTS = {"display": "LibreCaslonDisplay-Regular.ttf"}  # cover image only (not embedded)
LAT, LON = 37.69, -97.34  # Wichita, for sunrise/sunset
e = html.escape
MAST = "Morning Dispatch"


def F(name, size):
    fn = FONTS.get(name) or IMG_FONTS[name]
    return ImageFont.truetype(os.path.join(HERE, "fonts", fn), int(size))


def sun_times(date):
    """Local sunrise/sunset for Wichita (NOAA approximation), as 'h:mm AM' strings."""
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("America/Chicago")
    n = date.timetuple().tm_yday
    out = []
    for rising in (True, False):
        lng_hour = LON / 15
        t = n + ((6 if rising else 18) - lng_hour) / 24
        M = 0.9856 * t - 3.289
        L = (M + 1.916 * math.sin(math.radians(M)) + 0.020 * math.sin(math.radians(2 * M)) + 282.634) % 360
        RA = math.degrees(math.atan(0.91764 * math.tan(math.radians(L)))) % 360
        RA = (RA + (math.floor(L / 90) * 90 - math.floor(RA / 90) * 90)) / 15
        sin_dec = 0.39782 * math.sin(math.radians(L))
        cos_dec = math.cos(math.asin(sin_dec))
        cos_h = (math.cos(math.radians(90.833)) - sin_dec * math.sin(math.radians(LAT))) / (cos_dec * math.cos(math.radians(LAT)))
        H = (360 - math.degrees(math.acos(cos_h))) if rising else math.degrees(math.acos(cos_h))
        T = H / 15 + RA - 0.06571 * t - 6.622
        UT = (T - lng_hour) % 24
        dt = datetime.datetime(date.year, date.month, date.day, tzinfo=datetime.timezone.utc) + datetime.timedelta(hours=UT)
        out.append(dt.astimezone(tz).strftime("%-I:%M %p"))
    return out


def reading_minutes(c):
    words = 0
    for s in c["sections"]:
        for st in s["stories"]:
            words += sum(len(p.split()) for p in st["paras"]) + len(st.get("why", "").split()) + len(st.get("since", "").split())
        words += sum(len(b["text"].split()) for b in s.get("briefs", []))
    words += sum(len(g["summary"].split()) + len(g["headline"].split()) for g in c["glance"])
    return max(5, round(words / 230))


# ---------------------------------------------------------------- icons
def draw_icon(d, kind, cx, cy, s, ink=0, fill=215):
    """Weather glyphs drawn with strokes; s = nominal radius."""
    lw = max(2, int(s * 0.09))

    def sun(x, y, r):
        d.ellipse([x - r, y - r, x + r, y + r], fill=255, outline=ink, width=lw)
        for k in range(8):
            a = k * math.pi / 4
            d.line([x + math.cos(a) * r * 1.35, y + math.sin(a) * r * 1.35,
                    x + math.cos(a) * r * 1.8, y + math.sin(a) * r * 1.8], fill=ink, width=lw)

    def cloud(x, y, w):
        h = w * 0.42
        parts = [(x - w * 0.22, y - h * 0.05, w * 0.24), (x + w * 0.02, y - h * 0.38, w * 0.30), (x + w * 0.26, y - h * 0.02, w * 0.22)]
        body = [x - w / 2, y - h * 0.08, x + w / 2, y + h / 2]
        for px, py, r in parts:
            d.ellipse([px - r, py - r, px + r, py + r], fill=fill, outline=ink, width=lw)
        d.rounded_rectangle(body, radius=h * 0.45, fill=fill, outline=ink, width=lw)
        for px, py, r in parts:
            d.ellipse([px - r + lw, py - r + lw, px + r - lw, py + r - lw], fill=fill)
        d.rounded_rectangle([body[0] + lw, body[1] + lw, body[2] - lw, body[3] - lw], radius=h * 0.4, fill=fill)

    if kind == "sun":
        sun(cx, cy, s * 0.55)
    elif kind == "partly":
        sun(cx + s * 0.25, cy - s * 0.25, s * 0.42)
        cloud(cx - s * 0.1, cy + s * 0.22, s * 1.45)
    elif kind == "cloud":
        cloud(cx, cy, s * 1.7)
    else:  # rain / snow / mix
        cloud(cx, cy - s * 0.25, s * 1.7)
        for i, dx in enumerate((-0.45, 0, 0.45)):
            x0, y0 = cx + dx * s, cy + s * 0.45
            k = kind if kind != "mix" else ("rain", "snow", "rain")[i]
            if k == "rain":
                d.line([x0 + s * 0.08, y0, x0 - s * 0.08, y0 + s * 0.4], fill=ink, width=lw)
            else:
                r = s * 0.14
                for a in range(3):
                    ang = a * math.pi / 3
                    d.line([x0 + math.cos(ang) * r, y0 + s * 0.2 + math.sin(ang) * r,
                            x0 - math.cos(ang) * r, y0 + s * 0.2 - math.sin(ang) * r], fill=ink, width=max(2, lw - 1))


def make_weather_panel(w, path):
    SS = 2
    W, H = 1100 * SS, 470 * SS
    img = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(img)
    M = 30 * SS
    hf = F("sans-semi", 30 * SS)
    d.text((M, 22 * SS), "WICHITA WEATHER", font=hf, fill=40)
    t = "TODAY"
    d.text((W - M - d.textlength(t, font=hf), 22 * SS), t, font=hf, fill=110)
    d.rectangle([M, 68 * SS, W - M, 70 * SS], fill=0)
    draw_icon(d, w["now_icon"], M + 100 * SS, 178 * SS, 100 * SS)
    big = F("serif-bold", 124 * SS)
    tx = M + 240 * SS
    hi = f"{w['high']}°"
    d.text((tx, 84 * SS), hi, font=big, fill=0)
    hx = tx + d.textlength(hi, font=big) + 24 * SS
    d.text((hx, 112 * SS), f"Low {w['low']}°", font=F("serif", 44 * SS), fill=70)
    d.text((hx, 166 * SS), w["summary"], font=F("serif-it", 34 * SS), fill=30)
    d.text((hx, 214 * SS), f"Wind {w['wind']}", font=F("sans", 28 * SS), fill=80)
    y0 = 284 * SS
    d.rectangle([M, y0, W - M, y0 + SS], fill=120)
    n = len(w["days"])
    cw = (W - 2 * M) / n
    lf = F("sans-semi", 26 * SS)
    tf2 = F("serif-bold", 42 * SS)
    lo = F("serif", 32 * SS)
    for i, day in enumerate(w["days"]):
        x0 = M + cw * i
        cx = x0 + cw / 2
        if i:
            d.rectangle([x0, y0 + 22 * SS, x0 + SS, H - 16 * SS], fill=170)
        d.text((cx - d.textlength(day["day"], font=lf) / 2, y0 + 16 * SS), day["day"], font=lf, fill=40)
        draw_icon(d, day["icon"], cx - 62 * SS, y0 + 112 * SS, 42 * SS)
        d.text((cx + 6 * SS, y0 + 70 * SS), f"{day['high']}°", font=tf2, fill=0)
        d.text((cx + 6 * SS, y0 + 122 * SS), f"{day['low']}°", font=lo, fill=100)
    img.resize((W // SS, H // SS), Image.LANCZOS).save(path, "PNG")


def wrap(d, text, font, width):
    words, lines, cur = text.split(), [], ""
    for w_ in words:
        t = (cur + " " + w_).strip()
        if d.textlength(t, font=font) <= width:
            cur = t
        else:
            lines.append(cur); cur = w_
    if cur:
        lines.append(cur)
    return lines


def make_cover(c, path):
    SS = 2
    W, H = 1236 * SS, 1648 * SS
    img = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(img)
    S = lambda v: int(v * SS)
    M = S(84)

    def center(text, font, y, fill=0, spacing=0):
        if spacing:
            wdt = sum(d.textlength(ch, font=font) for ch in text) + spacing * (len(text) - 1)
            x = (W - wdt) / 2
            for ch in text:
                d.text((x, y), ch, font=font, fill=fill); x += d.textlength(ch, font=font) + spacing
        else:
            d.text(((W - d.textlength(text, font=font)) / 2, y), text, font=font, fill=fill)

    def hl(y, t=2, fill=0):
        d.rectangle([M, S(y), W - M, S(y + t) - 1], fill=fill)

    ear = F("sans-semi", S(26))
    hl(70, 2)
    d.text((M, S(86)), f"VOL. I  \u00b7  NO. {c['issue']}", font=ear, fill=40)
    t = "EST. 2026"
    d.text((W - M - d.textlength(t, font=ear), S(86)), t, font=ear, fill=40)
    hl(130, 6); hl(142, 2)
    center(f"{c['reader'].upper()}\u2019S", F("sans-semi", S(46)), S(178), spacing=S(14))
    center("Morning", F("display", S(190)), S(214))
    center("Dispatch", F("display", S(190)), S(398))
    hl(636, 2); hl(644, 6)
    center(c["date_display"].upper(), F("sans-semi", S(32)), S(668), fill=20, spacing=S(5))
    center(f"Prepared for {c['reader']}  \u00b7  {len(c['sections'])} sections  \u00b7  about {reading_minutes(c)} min", F("serif-it", S(36)), S(714), fill=50)
    hl(772, 2)
    lead = c["glance"][0]
    y = S(800)
    center(f"TODAY\u2019S LEAD  \u00b7  {lead['section'].upper()}", F("sans-semi", S(28)), y, fill=40, spacing=S(3))
    y += S(52)
    hf = F("serif-bold", S(74))
    for ln in wrap(d, lead["headline"], hf, W - 2 * M - S(30)):
        center(ln, hf, y); y += S(84)
    sf = F("serif-it", S(38))
    y += S(6)
    for ln in wrap(d, lead["summary"], sf, W - 2 * M - S(80)):
        center(ln, sf, y, fill=40); y += S(50)
    y += S(18)
    cx = W // 2
    d.polygon([(cx, y - S(9)), (cx + S(9), y), (cx, y + S(9)), (cx - S(9), y)], fill=60)
    d.rectangle([cx - S(200), y - S(1), cx - S(30), y], fill=120)
    d.rectangle([cx + S(30), y - S(1), cx + S(200), y], fill=120)
    y += S(34)
    center("ALSO INSIDE", F("sans-semi", S(28)), y, fill=40, spacing=S(4))
    y += S(52)
    af = F("serif", S(34))
    for it in c["glance"][1:3]:
        center(wrap(d, it["headline"], af, W - 2 * M - S(60))[0], af, y, fill=20)
        y += S(48)
    by = H - S(60) - S(180)
    w = c["weather"]
    d.rectangle([M, by, W - M, H - S(60)], outline=0, width=S(3))
    draw_icon(d, w["now_icon"], M + S(100), by + S(92), S(60))
    d.text((M + S(195), by + S(26)), "WICHITA WEATHER", font=F("sans-semi", S(26)), fill=40)
    tf = F("serif-bold", S(76))
    temps = f"{w['high']}° / {w['low']}°"
    d.text((M + S(195), by + S(60)), temps, font=tf, fill=0)
    tx = M + S(195) + d.textlength(temps, font=tf) + S(36)
    cf = F("serif", S(32))
    for i, ln in enumerate(wrap(d, f"{w['summary']}. Wind {w['wind']}.", cf, W - M - S(30) - tx)[:3]):
        d.text((tx, by + S(70) + i * S(40)), ln, font=cf, fill=20)
    img.resize((1236, 1648), Image.LANCZOS).save(path, "PNG")


# ---------------------------------------------------------------- html
CSS = """
@font-face { font-family: "DS Serif"; src: url(fonts/SourceSerif4-Regular.ttf); font-weight: normal; font-style: normal; }
@font-face { font-family: "DS Serif"; src: url(fonts/SourceSerif4-It.ttf); font-weight: normal; font-style: italic; }
@font-face { font-family: "DS Serif"; src: url(fonts/SourceSerif4-Bold.ttf); font-weight: bold; font-style: normal; }
@font-face { font-family: "DS Sans"; src: url(fonts/SourceSans3-Regular.ttf); font-weight: normal; }
@font-face { font-family: "DS Sans"; src: url(fonts/SourceSans3-Semibold.ttf); font-weight: bold; }

html, body { margin: 0; padding: 0; }
body { font-family: "DS Serif", serif; font-size: 1.05em; line-height: 1.45; color: #000; text-align: left; hyphens: auto; -epub-hyphens: auto; }
p { margin: 0 0 0.55em 0; text-indent: 0; orphans: 2; widows: 2; }
a { color: #000; text-decoration: none; }

.label { font-family: "DS Sans", sans-serif; font-weight: bold; font-size: 0.68em; letter-spacing: 0.16em; text-transform: uppercase; color: #333; }
.strip { font-family: "DS Sans", sans-serif; font-size: 0.6em; letter-spacing: 0.14em; text-transform: uppercase; color: #777; margin: 0 0 1.4em 0; padding-bottom: 0.3em; border-bottom: 1px solid #999; }
.strip b { color: #444; }
.tag { font-family: "DS Sans", sans-serif; font-weight: bold; font-size: 0.72em; letter-spacing: 0.14em; color: #fff; background: #000; padding: 0.05em 0.4em; margin-right: 0.5em; }
.tag.dev { color: #000; background: #fff; border: 1px solid #000; }
.since { font-size: 0.95em; margin: 0 0 0.55em 0; }
.since b { font-family: "DS Sans", sans-serif; font-size: 0.8em; letter-spacing: 0.08em; text-transform: uppercase; }
.callout { page-break-inside: avoid; break-inside: avoid; text-align: center; margin: 1.1em 0 1.1em 0; padding: 0.5em 0 0.6em 0; border-top: 1px solid #000; border-bottom: 1px solid #000; }
.callout .fig { font-weight: bold; font-size: 2.6em; line-height: 1.05; margin: 0; }
.callout .cap { font-family: "DS Sans", sans-serif; font-size: 0.8em; color: #333; margin: 0.2em 1em 0 1em; }
.local { margin: 0 0 1.1em 0; }
.local p { font-size: 0.92em; margin: 0 0 0.35em 0; }
.local b, .fl b { font-family: "DS Sans", sans-serif; font-size: 0.78em; letter-spacing: 0.1em; text-transform: uppercase; margin-right: 0.35em; }
.fl { page-break-inside: avoid; break-inside: avoid; border: 1px solid #000; padding: 0.5em 0.7em 0.3em 0.7em; margin: 0 0 1.2em 0; }
.fl .label { display: block; margin-bottom: 0.3em; color: #000; }
.fl p { font-size: 0.9em; margin: 0 0 0.35em 0; }
.fl .raw { font-family: monospace; font-size: 0.68em; color: #333; line-height: 1.3; margin: 0 0 0.4em 0; }
.fl .fine { font-family: "DS Sans", sans-serif; font-size: 0.68em; color: #555; }
.nav { font-family: "DS Sans", sans-serif; font-size: 0.72em; letter-spacing: 0.12em; text-transform: uppercase; margin: 1.6em 0 0 0; border-top: 1px solid #999; padding-top: 0.5em; color: #444; }
.nav .r { float: right; }

.sec-num { font-family: "DS Sans", sans-serif; font-weight: bold; font-size: 0.68em; letter-spacing: 0.2em; color: #555; margin: 0 0 0.1em 0; }
h2.sec { font-weight: bold; font-size: 2.3em; line-height: 1.05; margin: 0 0 0.18em 0; page-break-after: avoid; }
hr.double { border: 0; border-top: 3px double #000; height: 0; margin: 0 0 0.55em 0; }
hr.hair { border: 0; border-top: 1px solid #999; height: 0; margin: 0.9em 0; }
.dek { font-style: italic; color: #222; margin: 0 0 1.3em 0; }

.hed { page-break-inside: avoid; break-inside: avoid; }
.kicker { margin: 0 0 0.2em 0; }
h3 { font-weight: bold; font-size: 1.3em; line-height: 1.2; margin: 0 0 0.3em 0; page-break-after: avoid; }
.src { font-family: "DS Sans", sans-serif; font-size: 0.74em; color: #555; margin: 0 0 0.55em 0; }
.dropcap { float: left; font-weight: bold; font-size: 3.1em; line-height: 0.85; margin: 0.05em 0.07em 0 0; }
.sc { font-variant: small-caps; letter-spacing: 0.03em; }
.why { font-size: 0.95em; font-style: italic; margin: 0.35em 0 0 0; padding-left: 0.7em; border-left: 2px solid #000; }

.brief-box { margin: 1.2em 0 0 0; border-top: 2px solid #000; padding-top: 0.45em; }
.brief-box .label { display: block; margin-bottom: 0.5em; }
.brief { margin: 0 0 0.6em 0; font-size: 0.95em; }
.brief b { font-family: "DS Sans", sans-serif; font-size: 0.78em; letter-spacing: 0.1em; text-transform: uppercase; margin-right: 0.35em; }
.brief .s { font-family: "DS Sans", sans-serif; font-size: 0.75em; color: #555; }

.kc { page-break-inside: avoid; break-inside: avoid; margin: 1.3em 0 0 0; border: 1px solid #000; padding: 0.6em 0.8em 0.3em 0.8em; }
.kc .label { display: block; margin-bottom: 0.35em; color: #000; }
.kc p { font-size: 0.95em; }
.kc .item { padding-left: 0.9em; text-indent: -0.9em; }

.wx { margin: 0 0 1.1em 0; text-align: center; }
.wx img { width: 100%; }
.wx-alert { font-family: "DS Sans", sans-serif; font-size: 0.8em; margin: 0.35em 0 0 0; text-align: left; }
.wx-alert b { letter-spacing: 0.1em; text-transform: uppercase; font-size: 0.9em; }
.g { width: 100%; border-collapse: collapse; margin: 0 0 0.55em 0; page-break-inside: avoid; }
.g td { padding: 0; vertical-align: top; border: 0; }
.gn { font-weight: bold; font-size: 1.6em; line-height: 1; width: 1.1em; padding-top: 0.05em; }
.g .label { font-size: 0.66em; }
.g .gh { font-weight: bold; font-size: 1.05em; line-height: 1.25; margin: 0 0 0.1em 0; }
.g .gs { font-size: 0.92em; color: #222; margin: 0; }

.toc p { margin: 0 0 0.6em 0; }
.toc .n { font-family: "DS Sans", sans-serif; font-weight: bold; font-size: 0.6em; letter-spacing: 0.12em; color: #666; margin-right: 0.8em; }
.toc .t { font-weight: bold; font-size: 1.15em; display: block; line-height: 1.2; }
.toc .d { font-size: 0.82em; font-style: italic; color: #333; display: block; margin-left: 2.1em; }

.back { font-family: "DS Sans", sans-serif; font-size: 0.72em; letter-spacing: 0.12em; text-transform: uppercase; text-align: right; margin: 1.6em 0 0 0; color: #444; }

.watch p { margin: 0 0 0.45em 0; }
.watch b { font-family: "DS Sans", sans-serif; font-size: 0.8em; letter-spacing: 0.1em; text-transform: uppercase; }
.sources p { font-family: "DS Sans", sans-serif; font-size: 0.72em; color: #333; margin: 0 0 0.3em 0; line-height: 1.3; }
.note { font-family: "DS Sans", sans-serif; font-size: 0.7em; color: #555; margin-top: 1em; }
.cover { margin: 0; padding: 0; text-align: center; }
.cover img { max-width: 100%; max-height: 100%; }
"""


def page(title, body, strip=True, dd=""):
    s = f'<div class="strip"><b>{e(MAST)}</b> &#160;&#183;&#160; {e(dd)}</div>' if strip else ""
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="en" xml:lang="en">
<head><meta charset="utf-8"/><title>{e(title)}</title><link rel="stylesheet" type="text/css" href="style.css"/></head>
<body>{s}{body}</body></html>"""


def story_html(st, first):
    tag = st.get("tag", "").upper()
    tag_html = f'<span class="tag{" dev" if tag == "DEVELOPING" else ""}">{e(tag)}</span>' if tag else ""
    o = ['<div class="hed">', f'<p class="kicker label">{tag_html}{e(st["kicker"])}</p>',
         f'<h3>{e(st["headline"])}</h3>', f'<p class="src">{e(st["source"])}</p></div>']
    if st.get("since"):
        o.append(f'<p class="since"><b>Since yesterday</b> &#8212; {e(st["since"])}</p>')
        first = False  # no drop cap when a since-line leads
    for i, p in enumerate(st["paras"]):
        if first and i == 0:
            words = p.split(" ")
            o.append(f'<p><span class="dropcap">{e(words[0][0])}</span><span class="sc">{e(" ".join([words[0][1:]] + words[1:4]))}</span> {e(" ".join(words[4:]))}</p>')
        else:
            o.append(f"<p>{e(p)}</p>")
    if st.get("why"):
        o.append(f'<p class="why">{e(st["why"])}</p>')
    return "\n".join(o)


BACK = '<p class="back"><a href="contents.xhtml">Contents &#8593;</a></p>'


def build(content_path, out_dir):
    global MAST
    c = json.load(open(content_path))
    MAST = f"{c['reader']}\u2019s Morning Dispatch"
    c["issue"] = max(1, (datetime.date.fromisoformat(c["edition_date"]) - START).days + 1)
    os.makedirs(out_dir, exist_ok=True)
    dd = c["date_display"]
    w = c["weather"]
    secs = c["sections"]
    href = {s["id"]: f'{s["id"]}.xhtml' for s in secs}
    by_title = {s["title"]: s["id"] for s in secs}
    files = []

    make_cover(c, os.path.join(out_dir, "cover.png"))
    make_weather_panel(w, os.path.join(out_dir, "weather.png"))

    g = ['<p class="sec-num">THE FRONT PAGE</p><h2 class="sec">Today</h2><hr class="double"/>',
         f'<div class="wx"><img src="weather.png" alt="Wichita weather: {e(w["summary"])}, high {w["high"]}, low {w["low"]}"/>',
         f'<p class="wx-alert"><b>Ahead</b> &#8212; {e(w["alert"])} <span style="color:#666">({e(w["source"])})</span></p></div>',
         ]
    g.append('<p class="label" style="margin:0 0 0.7em 0">The Briefing</p>')
    for i, it in enumerate(c["glance"], 1):
        tgt = href.get(by_title.get(it["section"]), "front.xhtml")
        g.append(f'<table class="g"><tr><td class="gn">{i}</td><td class="gb">'
                 f'<p class="gh"><a href="{tgt}">{e(it["headline"])}</a></p><p class="gs"><span class="label">{e(it["section"])}</span>&#160; {e(it["summary"])}</p></td></tr></table>')
    if c.get("local"):
        g.append('<hr class="hair"/><div class="local"><p class="label" style="margin:0 0 0.4em 0">Wichita</p>')
        g += [f'<p><b>{e(x["label"])}</b>{e(x["text"])}</p>' for x in c["local"]]
        g.append("</div>")
    fl = c.get("flightline")
    if fl:
        rise, set_ = sun_times(datetime.date.fromisoformat(c["edition_date"]))
        g.append('<div class="fl"><span class="label">Flight Line &#183; KIAB / KICT</span>')
        if fl.get("summary"):
            g.append(f'<p>{e(fl["summary"])}</p>')
        if fl.get("hazards"):
            g.append(f'<p><b>Hazards</b>{e(fl["hazards"])}</p>')
        g.append(f'<p><b>Sun</b>Rise {rise} &#183; Set {set_}</p>')
        raw = "<br/>".join(e(x) for x in fl.get("raw", []))
        if raw:
            g.append(f'<p class="raw">{raw}</p>')
        g.append(f'<p class="fine">{e(fl.get("source", "aviationweather.gov"))}. Awareness only, not a flight briefing.</p></div>')
    files.append(("front.xhtml", "front", page("Today", "\n".join(g), dd=dd)))

    t = ['<p class="sec-num">IN THIS EDITION</p><h2 class="sec">Contents</h2><hr class="double"/><div class="toc">']
    for i, s in enumerate(secs, 1):
        t.append(f'<p><a href="{href[s["id"]]}"><span class="t"><span class="n">{i:02d}</span>{e(s["title"])}</span>'
                 f'<span class="d">{e(s["stories"][0]["headline"])}</span></a></p>')
    t.append(f'<p><a href="closing.xhtml"><span class="t"><span class="n">{len(secs) + 1:02d}</span>Tomorrow &amp; Sources</span></a></p></div>')
    files.append(("contents.xhtml", "contents", page("Contents", "\n".join(t), dd=dd)))

    for i, s in enumerate(secs, 1):
        b = [f'<p class="sec-num">SECTION {i:02d}</p><h2 class="sec" id="{s["id"]}">{e(s["title"])}</h2><hr class="double"/>',
             f'<p class="dek">{e(s["lead"])}</p>']
        for j, st in enumerate(s["stories"]):
            if j:
                b.append('<hr class="hair"/>')
            b.append(story_html(st, j == 0))
            if j == 0 and s.get("callout"):
                co = s["callout"]
                b.append(f'<div class="callout"><p class="fig">{e(co["figure"])}</p><p class="cap">{e(co["caption"])}</p></div>')
        if s.get("briefs"):
            b.append('<div class="brief-box"><span class="label">In Brief</span>')
            for br in s["briefs"]:
                b.append(f'<p class="brief"><b>{e(br["label"])}</b>{e(br["text"])} <span class="s">{e(br["source"])}</span></p>')
            b.append("</div>")
        if s.get("kc46"):
            k = s["kc46"]
            b.append(f'<div class="kc"><span class="label">KC-46 Pegasus Desk</span><p><b>Today:</b> {e(k["today"])}</p>')
            if k.get("recent"):
                b.append('<p class="src" style="margin-top:0.4em">Recent context</p>')
                b += [f'<p class="item">&#8226;&#160; {e(x)}</p>' for x in k["recent"]]
            b.append("</div>")
        nxt = (href[secs[i]["id"]], secs[i]["title"]) if i < len(secs) else ("closing.xhtml", "Tomorrow")
        b.append(f'<p class="nav"><a href="contents.xhtml">&#8593; Contents</a><span class="r"><a href="{nxt[0]}">Next: {e(nxt[1])} &#8594;</a></span></p>')
        files.append((href[s["id"]], s["id"], page(s["title"], "\n".join(b), dd=dd)))

    cl = ['<p class="sec-num">LOOKING AHEAD</p><h2 class="sec">Tomorrow</h2><hr class="double"/><div class="watch">']
    for x in c["tomorrow"]:
        day, _, rest = x.partition(" — ")
        cl.append(f"<p><b>{e(day)}</b> &#8212; {e(rest)}</p>")
    cl.append('</div><hr class="hair"/><p class="label">Sources</p><div class="sources">')
    cl += [f"<p>{e(x)}</p>" for x in c["sources"]]
    cl.append('</div><p class="note">Every item is summarized in original words from the outlets listed. No article text or news photos are reproduced. '
              'Claims that could not be independently verified are labeled. '
              f'Compiled by Claude for {e(c["reader"])}. Set in Source Serif 4 and Source Sans 3 (<a href="license.xhtml">font license</a>).</p>')
    cl.append(BACK)
    files.append(("closing.xhtml", "closing", page("Tomorrow & Sources", "\n".join(cl), dd=dd)))

    cover_x = page("Cover", '<div class="cover"><img src="cover.png" alt="Cover"/></div>', strip=False)
    nav_items = [("front.xhtml", "Today"), ("contents.xhtml", "Contents")] + [(href[s["id"]], s["title"]) for s in secs] + [("closing.xhtml", "Tomorrow & Sources")]
    nav = page("Navigation", '<nav epub:type="toc" id="toc"><h2>Contents</h2><ol>' +
               "".join(f'<li><a href="{h}">{e(x)}</a></li>' for h, x in nav_items) +
               '</ol></nav><nav epub:type="landmarks" hidden="hidden"><ol><li><a epub:type="cover" href="cover.xhtml">Cover</a></li>'
               '<li><a epub:type="bodymatter" href="front.xhtml">Start</a></li></ol></nav>', strip=False)
    lic = open(os.path.join(HERE, "OFL.txt")).read()
    lic_x = page("Font license", '<h3>Font license</h3><p>Source Serif 4 and Source Sans 3 are used under the SIL Open Font License 1.1.</p>'
                 f'<pre style="white-space:pre-wrap;font-size:0.7em">{e(lic)}</pre>', strip=False)

    bid = "urn:uuid:" + str(uuid.uuid5(uuid.NAMESPACE_URL, "morning-dispatch-" + c["edition_date"]))
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    man = ['<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
           '<item id="css" href="style.css" media-type="text/css"/>',
           '<item id="cover-image" href="cover.png" media-type="image/png" properties="cover-image"/>',
           '<item id="wx" href="weather.png" media-type="image/png"/>',
           '<item id="cover" href="cover.xhtml" media-type="application/xhtml+xml"/>',
           '<item id="license" href="license.xhtml" media-type="application/xhtml+xml"/>']
    man += [f'<item id="f{i}" href="fonts/{fn}" media-type="font/ttf"/>' for i, fn in enumerate(FONTS.values())]
    man += [f'<item id="{i}" href="{h}" media-type="application/xhtml+xml"/>' for h, i, _ in files]
    spine = ['<itemref idref="cover"/>'] + [f'<itemref idref="{i}"/>' for _, i, _ in files] + ['<itemref idref="license" linear="no"/>']
    opf = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid" xml:lang="en">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="bookid">{bid}</dc:identifier>
<dc:title>{e(MAST)} — {e(dd)}</dc:title>
<dc:creator>{e(MAST)}</dc:creator>
<dc:language>en</dc:language>
<dc:date>{c["edition_date"]}</dc:date>
<dc:publisher>Compiled by Claude</dc:publisher>
<dc:rights>Original summaries. Fonts under SIL Open Font License 1.1.</dc:rights>
<meta property="dcterms:modified">{now}</meta>
<meta name="cover" content="cover-image"/>
</metadata>
<manifest>{"".join(man)}</manifest>
<spine>{"".join(spine)}</spine>
</package>"""
    container = ('<?xml version="1.0" encoding="utf-8"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                 '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
    epub = os.path.join(out_dir, "digest.epub")
    D = zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(epub, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", container, compress_type=D)
        z.writestr("OEBPS/content.opf", opf, compress_type=D)
        z.writestr("OEBPS/nav.xhtml", nav, compress_type=D)
        z.writestr("OEBPS/style.css", CSS, compress_type=D)
        z.writestr("OEBPS/cover.xhtml", cover_x, compress_type=D)
        z.writestr("OEBPS/license.xhtml", lic_x, compress_type=D)
        for img in ("cover.png", "weather.png"):
            z.write(os.path.join(out_dir, img), f"OEBPS/{img}", compress_type=zipfile.ZIP_STORED)
        for fn in FONTS.values():
            z.write(os.path.join(HERE, "fonts", fn), f"OEBPS/fonts/{fn}", compress_type=D)
        for h, _, x in files:
            z.writestr(f"OEBPS/{h}", x, compress_type=D)

    od = os.path.abspath(out_dir)
    pv = CSS.replace("url(fonts/", f"url(file://{HERE}/fonts/") + "@page { size: 4.12in 5.49in; margin: 0.3in 0.32in 0.34in 0.32in; } body { font-size: 10.5pt; } .pg { page-break-before: always; } @page cover { margin: 0; } .cv { page: cover; }"
    parts = [f'<div class="cv"><img src="file://{od}/cover.png" style="width:4.12in;height:5.49in;display:block"/></div>']
    for h, _, x in files:
        inner = x.split("<body>", 1)[1].rsplit("</body>", 1)[0].replace('src="weather.png"', f'src="file://{od}/weather.png"')
        parts.append(f'<div class="pg">{inner}</div>')
    open(os.path.join(out_dir, "preview.html"), "w").write(f'<!DOCTYPE html><html><head><meta charset="utf-8"/><style>{pv}</style></head><body style="margin:0">{"".join(parts)}</body></html>')
    return epub


if __name__ == "__main__":
    print(build(sys.argv[1], sys.argv[2]))
