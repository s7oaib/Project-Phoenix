# ruff: noqa: E501
"""SiteSpec -> one self-contained responsive HTML file (inline CSS, no JS libs).

Pure string rendering. Every model- or user-supplied string goes through
``html.escape``; the only unescaped values are fixed template text, validated
hex colors and base64 data URIs built from allow-listed image types.
Site types change the call to action; the font sets the look; layouts a/b/c change
the composition of each section kind; themes are the colors plus font.
"""

import base64
from collections.abc import Callable
from html import escape

from phoenix.sites.spec import Item, Section, SiteSpec, _lum

ImageLoader = Callable[[str], str | None]  # asset name -> data URI or None

FONTS = {
    "serif": "'Iowan Old Style','Palatino Linotype',Palatino,Georgia,serif",
    "sans": "'Inter','Segoe UI Variable Text','Segoe UI',system-ui,-apple-system,sans-serif",
    "mono": "ui-monospace,'Cascadia Code',Consolas,'SF Mono',Menlo,monospace",
    "display": "'Segoe UI Variable Display','Avenir Next','Trebuchet MS',system-ui,sans-serif",
}
MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
CTA = {"landing": "Get started", "portfolio": "See the work", "business": "Contact us"}
NAV = {
    "features": "Features",
    "gallery": "Gallery",
    "testimonials": "Reviews",
    "pricing": "Pricing",
    "contact": "Contact",
}

# One stylesheet for the exported page and the app's preview (siteCss.ts is a copy;
# a test keeps them equal). The font picks the look: serif is elegant, display is
# bold, sans and mono are modern. All motion is CSS: the preview runs no scripts.
CSS = """
*{box-sizing:border-box;margin:0}html{scroll-behavior:smooth;background:var(--bg)}
body{background:var(--bg);color:var(--tx);font-family:var(--font);line-height:1.6;overflow-x:clip;
-webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility}
.mut{color:var(--mut)}a{color:inherit}
.sec{padding:clamp(64px,10vw,136px) clamp(20px,6vw,88px);position:relative}
.sec>*{max-width:1160px;margin-inline:auto}
h1,h2,h3{line-height:1.08;letter-spacing:-.025em;text-wrap:balance}
h1{font-size:clamp(2.6rem,7vw,5.6rem)}h2{font-size:clamp(1.8rem,4vw,3.1rem)}
h3{font-size:1.2rem;letter-spacing:-.01em}
p{text-wrap:pretty}.lead{font-size:clamp(1.05rem,1.6vw,1.3rem);color:var(--mut);max-width:58ch;margin-top:1.2rem}
.sec>.lead{max-width:1160px;padding-right:max(0px,calc(100% - 58ch))}
.k-contact.l-a>.lead{max-width:58ch;padding-right:0}
.nav{position:absolute;inset:0 0 auto;max-width:none;display:flex;gap:1.8rem;align-items:center;
padding:1.5rem clamp(20px,6vw,88px);font-size:.9rem;z-index:2}
.nav b{margin-right:auto;font-size:1.05rem}.nav a{text-decoration:none;color:var(--mut);transition:color .2s}.nav a:hover{color:var(--tx)}
.eyebrow{display:inline-block;font-size:.78rem;font-weight:600;color:var(--p);margin-bottom:1.3rem}
.btn{display:inline-block;margin-top:2.2rem;padding:1rem 1.8rem;background:var(--p);color:var(--onp);position:relative;overflow:hidden;
text-decoration:none;font-weight:650;border-radius:var(--rb);transition:transform .25s,box-shadow .25s;box-shadow:0 14px 34px -14px var(--p)}
.btn::after{content:"";position:absolute;inset:0;background:linear-gradient(105deg,transparent 35%,#ffffff59 50%,transparent 65%);
transform:translateX(-120%);transition:transform .7s}
.btn:hover{transform:translateY(-3px);box-shadow:0 22px 44px -14px var(--p)}.btn:hover::after{transform:translateX(120%)}
.card{background:var(--surf);border:1px solid var(--line);border-radius:var(--r);padding:2rem;
transition:border-color .3s,transform .3s,box-shadow .3s}
.card:hover{border-color:var(--p);transform:translateY(-6px);box-shadow:0 26px 50px -30px var(--p)}
.card p{color:var(--mut);margin-top:.7rem}
.grid{display:grid;gap:1.2rem;margin-top:3.2rem;grid-template-columns:repeat(auto-fit,minmax(250px,1fr))}
.k-hero{min-height:min(92vh,860px);display:grid;align-content:center;overflow:hidden;isolation:isolate;padding-top:120px}
.k-hero::before,.k-hero::after{content:"";position:absolute;pointer-events:none;z-index:-1;max-width:none;margin:0}
.k-hero.l-a .hero-in{text-align:center}.k-hero.l-a .lead{margin-inline:auto}
.hero-in{width:100%}.k-hero.l-c h1{font-size:clamp(3.2rem,11vw,8.6rem);max-width:12ch}
.split{display:grid;gap:clamp(2rem,5vw,4.5rem);align-items:center;grid-template-columns:1.1fr .9fr}
.vis{aspect-ratio:4/5;max-height:560px;width:100%;border-radius:var(--r);overflow:hidden;position:relative;
background:linear-gradient(150deg,var(--p),color-mix(in srgb,var(--p) 25%,var(--bg)) 55%,var(--surf))}
.vis::before,.vis::after{content:"";position:absolute;border-radius:50%;aspect-ratio:1}
.vis::before{width:80%;left:-18%;top:-12%;background:radial-gradient(circle at 35% 35%,#ffffff70,transparent 62%)}
.vis::after{width:66%;right:-14%;bottom:-12%;background:color-mix(in srgb,var(--p) 65%,var(--bg));box-shadow:0 0 90px var(--p)}
.vis img,.tile img,.fig img{width:100%;height:100%;object-fit:cover;display:block;position:relative;z-index:1}
.fig{margin-top:2.6rem;border-radius:var(--r);overflow:hidden;border:1px solid var(--line);max-height:460px}
.marquee{display:none}
.rows{margin-top:2.8rem}.rows>div{display:grid;grid-template-columns:3.5rem 1fr 1.4fr;gap:1.4rem;padding:1.8rem 0;
border-top:1px solid var(--line);align-items:baseline;transition:padding .3s}
.rows>div:hover{padding-left:1rem}.rows .n{color:var(--p);font-variant-numeric:tabular-nums}.rows p{color:var(--mut)}
.bento{display:grid;gap:1.2rem;margin-top:3.2rem;grid-template-columns:repeat(3,1fr)}
.bento .card:first-child{grid-column:span 2;grid-row:span 2;display:flex;flex-direction:column;justify-content:flex-end;min-height:300px;
background:linear-gradient(160deg,color-mix(in srgb,var(--p) 42%,var(--bg)),var(--surf) 70%)}
.bento .card:first-child h3{font-size:clamp(1.5rem,2.6vw,2.2rem)}
.tiles{display:grid;gap:1rem;margin-top:3.2rem;grid-template-columns:repeat(auto-fill,minmax(230px,1fr))}
.tile{--m:34%;aspect-ratio:1;border-radius:var(--r);overflow:hidden;position:relative;border:1px solid var(--line);
background:linear-gradient(145deg,color-mix(in srgb,var(--p) var(--m),var(--bg)),var(--surf));background-size:180% 180%;transition:transform .4s}
.tile:hover{transform:scale(1.025)}.tile:nth-child(3n+2){--m:62%}.tile:nth-child(3n){--m:48%}.tile:nth-child(4n){--m:76%}
.tile span{position:absolute;left:1.1rem;bottom:1rem;font-weight:650;z-index:2;text-shadow:0 1px 10px var(--bg)}
.l-b .tiles{grid-template-columns:repeat(4,1fr)}.l-b .tile:first-child{grid-column:span 2;grid-row:span 2}
.l-c .tiles{display:flex;overflow-x:auto;scroll-snap-type:x mandatory;scrollbar-width:thin}
.l-c .tile{flex:0 0 min(320px,74vw);scroll-snap-align:start}
.quote{font-size:1.15rem}.quote cite{display:block;margin-top:1.2rem;font-style:normal;font-size:.9rem;color:var(--mut)}
.quote::before{content:"\\201C";display:block;font-size:3.6rem;line-height:.6;color:var(--p)}
.big{font-size:clamp(1.6rem,3.6vw,2.8rem);margin-top:3rem;letter-spacing:-.02em;line-height:1.22}
.stack{max-width:780px;margin-top:3rem}.stack .quote{padding:2.2rem 0;border-top:1px solid var(--line)}
.tier h3{font-size:1.4rem}.tier.hot{border-color:var(--p);background:color-mix(in srgb,var(--p) 14%,var(--surf))}
.l-b .rows.tiers>div{grid-template-columns:1fr 2fr}
.band{background:var(--p);color:var(--onp);border-radius:var(--r);padding:clamp(40px,8vw,104px) 24px;text-align:center}
.band .lead{color:inherit;opacity:.85;margin-inline:auto}.band .btn{background:var(--onp);color:var(--p);box-shadow:none}
.field{display:block;margin-top:1rem;padding:1rem 1.1rem;border:1px solid var(--line);border-radius:var(--rb);color:var(--mut);background:var(--surf)}
.info{margin-top:2rem;display:grid;gap:.6rem}.info b{color:var(--p);font-weight:600;margin-right:.6rem}
.k-contact.l-a{text-align:center}.k-contact.l-a .lead{margin-inline:auto}
footer.sec{padding-block:52px;color:var(--mut);font-size:.95rem;border-top:1px solid var(--line);overflow:hidden}
.fcols{display:grid;gap:2rem;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));margin-top:1.6rem}
.fcols b{color:var(--tx)}.word{font-size:clamp(3rem,14vw,11rem);font-weight:800;letter-spacing:-.06em;line-height:.95;
color:color-mix(in srgb,var(--tx) 16%,var(--bg))}
/* elegant: serif, fine lines, slow candle glow */
.f-serif{--r:3px;--rb:2px}.f-serif h1,.f-serif h2,.f-serif .word{font-weight:400;letter-spacing:-.02em}
.f-serif .eyebrow{font-style:italic;font-size:1.05rem;font-weight:400}
.f-serif .k-hero::before{width:90vw;height:90vw;left:50%;top:-45vw;translate:-50% 0;border-radius:50%;
background:radial-gradient(closest-side,color-mix(in srgb,var(--p) 34%,transparent),transparent);animation:glow 9s ease-in-out infinite alternate}
.f-serif .k-hero::after{left:clamp(20px,6vw,88px);right:clamp(20px,6vw,88px);bottom:0;height:1px;
background:linear-gradient(90deg,transparent,var(--p),transparent);animation:draw 1.8s .5s cubic-bezier(.2,.7,.2,1) both}
.f-serif .card{background:none;border-width:1px 0 0;border-radius:0;padding:1.8rem 0}.f-serif .card:hover{box-shadow:none}
.f-serif .bento .card,.f-serif .tier{border-width:1px;padding:2rem}.f-serif .bento .card:not(:first-child),.f-serif .tier:not(.hot){background:var(--surf)}
.f-serif .bento .card:first-child{background:linear-gradient(160deg,color-mix(in srgb,var(--p) 42%,var(--bg)),var(--surf) 70%)}
.f-serif .tier.hot{background:color-mix(in srgb,var(--p) 14%,var(--surf))}
/* bold: heavy type, solid colour, a running banner */
.f-display{--r:0px;--rb:0px}.f-display h1,.f-display h2{font-weight:900;letter-spacing:-.055em;line-height:.94}
.f-display h1{font-size:clamp(3.2rem,11vw,8.6rem)}.f-display h2{font-size:clamp(2.2rem,6vw,4.6rem)}
.f-display .k-hero{padding-bottom:130px}
.f-display .k-hero::before{inset:-20% -20% -20% 52%;background:var(--p);transform:skewX(-14deg);animation:slab 1s cubic-bezier(.7,0,.15,1) both;opacity:.95}
.f-display .k-hero.l-a::before{inset:auto -10% -34% -10%;height:62%;transform:rotate(-4deg);animation-name:slabup}
.f-display .marquee{display:block;position:absolute;inset:auto 0 0;max-width:none;overflow:hidden;background:var(--tx);color:var(--bg);
font-weight:900;font-size:1.3rem;padding:.9rem 0;white-space:nowrap;z-index:2}
.marquee div{display:inline-flex;animation:run 26s linear infinite}.marquee span{padding-right:3rem}
.f-display .k-hero .btn{background:var(--tx);color:var(--bg);box-shadow:none}
.f-display .card{border-width:2px}.f-display .card:hover{background:var(--p);color:var(--onp);box-shadow:none}
.f-display .card:hover p,.f-display .card:hover cite,.f-display .card:hover::before{color:inherit}
.f-display .k-testimonials{background:var(--p);color:var(--onp);--mut:var(--onp);--line:var(--onp);--surf:transparent}
.f-display .k-testimonials .quote::before{color:inherit}.f-display .k-testimonials .card:hover{background:var(--onp);color:var(--p)}
/* modern: soft light moving behind a fine grid */
.f-sans,.f-mono{--r:20px;--rb:999px}.f-sans h1,.f-sans h2{font-weight:680;letter-spacing:-.045em}
.f-mono{--r:8px;--rb:6px}.f-mono h1,.f-mono h2{font-weight:600;letter-spacing:-.05em}
:is(.f-sans,.f-mono) .k-hero::before{inset:-25%;filter:blur(50px);
background:radial-gradient(34% 40% at 30% 35%,color-mix(in srgb,var(--p) 60%,transparent),transparent),
radial-gradient(30% 38% at 70% 30%,color-mix(in srgb,var(--p2) 55%,transparent),transparent),
radial-gradient(34% 34% at 55% 72%,color-mix(in srgb,var(--p) 32%,transparent),transparent);animation:drift 16s ease-in-out infinite alternate}
:is(.f-sans,.f-mono) .k-hero::after{inset:0;background:linear-gradient(var(--line) 1px,transparent 1px) 0 0/64px 64px,
linear-gradient(90deg,var(--line) 1px,transparent 1px) 0 0/64px 64px;
mask-image:radial-gradient(70% 70% at 50% 40%,#000,transparent);animation:pan 14s linear infinite;opacity:.7}
:is(.f-sans,.f-mono) .eyebrow{border:1px solid color-mix(in srgb,var(--p) 45%,var(--bg));padding:.4rem .95rem;border-radius:999px;
background:color-mix(in srgb,var(--p) 12%,var(--bg))}
@keyframes up{from{opacity:0;transform:translateY(34px);filter:blur(8px)}to{opacity:1;transform:none;filter:none}}
@keyframes wipe{from{clip-path:inset(0 0 110% 0);transform:translateY(38%)}to{clip-path:inset(-20% -20% -20% -20%);transform:none}}
@keyframes glow{from{opacity:.55;scale:.9}to{opacity:1;scale:1.12}}
@keyframes draw{from{transform:scaleX(0)}to{transform:none}}
@keyframes slab{from{transform:translateX(70%) skewX(-14deg)}to{transform:skewX(-14deg)}}
@keyframes slabup{from{transform:translateY(100%) rotate(-4deg)}to{transform:rotate(-4deg)}}
@keyframes run{to{transform:translateX(-50%)}}
@keyframes drift{from{transform:translate(-5%,-4%) rotate(0)}to{transform:translate(6%,5%) rotate(14deg) scale(1.15)}}
@keyframes pan{to{background-position:0 64px,64px 0}}
@keyframes float{from{translate:0 -12px}to{translate:0 14px}}
@keyframes shift{from{background-position:0 0}to{background-position:100% 100%}}
@keyframes reveal{from{opacity:0;transform:translateY(56px)}to{opacity:1;transform:none}}
@keyframes grow{from{transform:scaleX(0)}to{transform:scaleX(1)}}
@keyframes away{to{opacity:0;transform:translateY(-70px) scale(.96)}}
.nav,.eyebrow,.k-hero h1,.k-hero .lead,.k-hero .btn{animation:up .9s cubic-bezier(.2,.7,.2,1) both}
.k-hero h1{animation-delay:.12s}.k-hero .lead{animation-delay:.28s}.k-hero .btn{animation-delay:.42s}
.f-display .k-hero h1{animation:wipe .9s .15s cubic-bezier(.7,0,.15,1) both}
.vis{animation:up 1.1s .25s cubic-bezier(.2,.7,.2,1) both}.vis::before,.vis::after{animation:float 6s ease-in-out infinite alternate}
.vis::after{animation-duration:8s;animation-direction:alternate-reverse}.tile{animation:shift 9s ease-in-out infinite alternate}
@supports (animation-timeline:view()){
.sec:not(.k-hero) :is(h2,.lead,.card,.rows>div,.big,.stack .quote,.field,.info,.band,.word,.fig){animation:reveal linear both;
animation-timeline:view();animation-range:entry 0% cover 26%}
.sec:not(.k-hero) :is(.card,.field):nth-child(3n+2){animation-range:entry 8% cover 31%}
.sec:not(.k-hero) :is(.card,.field):nth-child(3n){animation-range:entry 16% cover 36%}
.sec .band>*{animation:none}footer.sec *{animation:none!important}
.hero-in{animation:away linear both;animation-timeline:scroll();animation-range:30vh 95vh}
body::before{content:"";position:fixed;inset:0 0 auto;height:3px;background:var(--p);transform-origin:0 50%;z-index:9;
animation:grow linear both;animation-timeline:scroll()}}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}html{scroll-behavior:auto}}
@media (max-width:820px){.split,.rows>div,.l-b .rows.tiers>div,.bento{grid-template-columns:1fr}.rows>div{gap:.4rem}.nav a{display:none}
.bento .card:first-child{grid-column:auto;grid-row:auto}.l-b .tiles{grid-template-columns:1fr 1fr}.vis{aspect-ratio:4/3}}
"""
SELECT_CSS = (
    ".phx-sel{outline:2px solid #22d3ee;outline-offset:-2px}"
    "[data-section-id]:hover{outline:1px dashed #22d3ee88;outline-offset:-2px;cursor:pointer}"
)
SELECT_JS = (
    "document.addEventListener('click',function(e){var s=e.target.closest('[data-section-id]');"
    "if(!s)return;e.preventDefault();document.querySelectorAll('.phx-sel').forEach(function(x)"
    "{x.classList.remove('phx-sel')});s.classList.add('phx-sel');window.parent.postMessage("
    "{type:'phoenix-select',sectionId:s.getAttribute('data-section-id')},'*')},true);"
)


def _e(value: str) -> str:
    return escape(value, quote=True)


def data_uri(name: str, raw: bytes) -> str | None:
    mime = MIME.get("." + name.rsplit(".", 1)[-1].lower())
    return (
        None if mime is None else f"data:{mime};base64,{base64.b64encode(raw).decode()}"
    )


def _head(s: Section, tag: str = "h2", lead: bool = True) -> str:
    body = f'<p class="lead">{_e(s.body)}</p>' if lead and s.body else ""
    return f"<{tag}>{_e(s.title)}</{tag}>{body}"


def _card(i: Item, cls: str = "card") -> str:
    return f'<div class="{cls}"><h3>{_e(i.title)}</h3><p>{_e(i.body)}</p></div>'


def _img(src: str | None, cls: str) -> str:
    return f'<div class="{cls}"><img src="{src}" alt=""></div>' if src else ""


def _hero(s: Section, spec: SiteSpec, img: str | None, first_next: str) -> str:
    same = s.title.strip().lower() == spec.name.strip().lower()
    eyebrow = "" if same else f'<span class="eyebrow">{_e(spec.name)}</span>'
    cta = f'<a class="btn" href="#{first_next}">{CTA[spec.type]}</a>'
    text = (
        f"{eyebrow}<h1>{_e(s.title)}</h1>"
        + (f'<p class="lead">{_e(s.body)}</p>' if s.body else "")
        + cta
    )
    if s.layout == "b":
        pic = f'<img src="{img}" alt="">' if img else ""
        text = f'<div class="split"><div>{text}</div><div class="vis">{pic}</div></div>'
    elif s.layout == "c":
        text += _img(img, "fig")
    middle = spec.sections[1:-1]
    links = "".join(f'<a href="#{m.id}">{NAV[m.kind]}</a>' for m in middle[:4])
    words = [spec.name, *(i.title for m in middle for i in m.items if i.title)][:8]
    run = "".join(f"<span>{_e(w)}</span>" for w in words) * 4
    return (
        f'<nav class="nav"><b>{_e(spec.name)}</b>{links}</nav>'
        f'<div class="hero-in">{text}</div>'
        f'<div class="marquee" aria-hidden="true"><div>{run}</div></div>'
    )


def _features(s: Section, img: str | None) -> str:
    cards = s.items
    if s.layout == "b":
        rows = "".join(
            f'<div><span class="n">{n:02d}</span><h3>{_e(i.title)}</h3><p>{_e(i.body)}</p></div>'
            for n, i in enumerate(cards, 1)
        )
        return f'{_head(s)}<div class="rows">{rows}</div>'
    if s.layout == "c":
        return f'{_head(s)}<div class="bento">{"".join(_card(i) for i in cards)}</div>'
    return f'{_head(s)}<div class="grid">{"".join(_card(i) for i in cards)}</div>'


def _gallery(s: Section, img: str | None) -> str:
    items = s.items or tuple(Item(title="", body="") for _ in range(6))
    tiles = []
    for n, i in enumerate(items):
        pic = f'<img src="{img}" alt="">' if img and n == 0 else ""
        cap = f"<span>{_e(i.title)}</span>" if i.title else ""
        tiles.append(f'<div class="tile">{pic}{cap}</div>')
    return f'{_head(s)}<div class="tiles">{"".join(tiles)}</div>'


def _testimonials(s: Section, img: str | None) -> str:
    def q(i: Item) -> str:
        return f'<blockquote class="quote card"><p>{_e(i.body)}</p><cite>{_e(i.title)}</cite></blockquote>'

    if s.layout == "b" and s.items:
        first, rest = s.items[0], s.items[1:]
        return (
            f'{_head(s, lead=False)}<p class="big">{_e(first.body)}</p>'
            f'<p class="mut">{_e(first.title)}</p>'
            f'<div class="grid">{"".join(q(i) for i in rest)}</div>'
        )
    if s.layout == "c":
        stack = "".join(
            f'<blockquote class="quote"><p>{_e(i.body)}</p><cite>{_e(i.title)}</cite></blockquote>'
            for i in s.items
        )
        return f'{_head(s)}<div class="stack">{stack}</div>'
    return f'{_head(s)}<div class="grid">{"".join(q(i) for i in s.items)}</div>'


def _pricing(s: Section, img: str | None) -> str:
    hot = len(s.items) // 2 if len(s.items) > 2 else 0
    if s.layout == "b":
        rows = "".join(
            f"<div><h3>{_e(i.title)}</h3><p>{_e(i.body)}</p></div>" for i in s.items
        )
        return f'{_head(s)}<div class="rows tiers">{rows}</div>'
    if s.layout == "c":
        hot = 0
    cards = "".join(
        _card(i, "card tier hot" if n == hot else "card tier")
        for n, i in enumerate(s.items)
    )
    return f'{_head(s)}<div class="grid">{cards}</div>'


def _contact(s: Section, img: str | None) -> str:
    info = "".join(f"<p><b>{_e(i.title)}</b>{_e(i.body)}</p>" for i in s.items)
    info = f'<div class="info">{info}</div>' if info else ""
    if s.layout == "b":
        form = "".join(
            f'<span class="field">{f}</span>' for f in ("Name", "Email", "Message")
        )
        return f'<div class="split"><div>{_head(s)}{info}</div><div>{form}</div></div>'
    btn = f'<a class="btn" href="#">{CTA["business"]}</a>'
    if s.layout == "c":
        return f'<div class="band">{_head(s)}{btn}</div>'
    return f"{_head(s)}{info}{btn}"


def _footer(s: Section, spec: SiteSpec) -> str:
    if s.layout == "b":
        cols = "".join(
            f"<div><b>{_e(i.title)}</b><p>{_e(i.body)}</p></div>" for i in s.items
        )
        return (
            f'<b>{_e(spec.name)}</b><p>{_e(s.body)}</p><div class="fcols">{cols}</div>'
        )
    if s.layout == "c":
        return f'<p class="word">{_e(spec.name)}</p><p>{_e(s.body)}</p>'
    return f"<p><b>{_e(spec.name)}</b> &middot; {_e(s.body)}</p>"


def render(
    spec: SiteSpec, *, load_image: ImageLoader | None = None, select: bool = False
) -> str:
    """Render the whole page. select=True adds click-to-select for the preview."""
    t = spec.theme
    onp = "#ffffff" if _lum(t.primary) < 0.4 else "#111111"
    first_next = spec.sections[1].id
    parts = []
    for s in spec.sections:
        img = load_image(s.image) if load_image and s.image else None
        if s.kind == "hero":
            inner = _hero(s, spec, img, first_next)
        elif s.kind == "footer":
            inner = _footer(s, spec)
        else:
            inner = {
                "features": _features,
                "gallery": _gallery,
                "testimonials": _testimonials,
                "pricing": _pricing,
                "contact": _contact,
            }[s.kind](s, img)
            if img and s.kind != "gallery":
                inner += _img(img, "fig")
        tag = "footer" if s.kind == "footer" else "section"
        parts.append(
            f'<{tag} class="sec k-{s.kind} l-{s.layout}" id="{s.id}" data-section-id="{s.id}">'
            f"{inner}</{tag}>"
        )
    vars_ = (
        f"--p:{t.primary};--bg:{t.bg};--tx:{t.text};--onp:{onp};"
        "--p2:oklch(from var(--p) l c calc(h - 45));"
        f"--font:{FONTS[t.font]};"
        "--mut:color-mix(in srgb,var(--tx) 64%,var(--bg));"
        "--line:color-mix(in srgb,var(--tx) 13%,var(--bg));"
        "--surf:color-mix(in srgb,var(--tx) 5%,var(--bg))"
    )
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{_e(spec.name)}</title><style>:root{{{vars_}}}{CSS}"
        f"{SELECT_CSS if select else ''}</style></head>"
        f'<body class="t-{spec.type} f-{t.font}">{"".join(parts)}'
        f"{f'<script>{SELECT_JS}</script>' if select else ''}</body></html>"
    )
