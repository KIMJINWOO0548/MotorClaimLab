"""Shared, network-free reading layout for locally generated research reports."""

from html import escape

_STYLE = """
*{box-sizing:border-box}
html{font:100%/1.65 "Segoe UI",system-ui,"Malgun Gothic",sans-serif;
 color:#142638;background:#f3f6fa;
 font-variant-numeric:tabular-nums;word-break:keep-all;overflow-wrap:anywhere}
body,figure{margin:0}
::selection{background:#b6e6df;color:#073f46}
main,.mast,nav,footer{width:min(74rem,92%);margin-inline:auto}
header{background:#101f31;color:#fff}
.mast,.brand,nav{display:flex;align-items:center;flex-wrap:wrap}
.mast{justify-content:space-between;gap:.4rem 1.5rem;padding-block:1rem}
.brand{font-weight:750;letter-spacing:-.02em;font-size:1.18rem;gap:.65rem}
.brand b{color:#69edcf}
.mast .kind{color:#d4e0eb;font-size:.88rem}
nav{gap:.35rem .5rem;font-weight:650;margin-block:1.15rem;font-size:.9rem}
nav a,footer a,.case-log a{display:inline-flex;align-items:center;justify-content:center}
a,summary{min-height:44pt;min-width:44pt}
nav a{padding:.45rem .85rem;text-decoration:none;background:#e3eaf2;border-radius:.55rem}
nav a:hover{background:#cdece6}
a{color:#006855;text-underline-offset:.21em;text-decoration-thickness:.09em}
a:hover{color:#a23818}
a:active,summary:active{color:#73270f}
:focus-visible{outline:3px solid #af4219;outline-offset:3px}
.skip{position:absolute;left:3%;top:-12rem;padding:1rem;background:#fff}
.skip:focus{top:.5rem;z-index:2}
h1,h2,h3,caption,summary{line-height:1.35;text-wrap:balance;letter-spacing:-.025em}
h1{font-size:2rem;margin:1.45rem 0 .55rem}
h2{font-size:1.42rem;margin:0 0 .75rem}
h3{font-size:1.1rem;margin:1.25rem 0 .4rem}
p{max-width:74ch;margin:.5rem 0}
.lead{font-size:1.06rem}
.note,footer{font-size:.93rem;color:#485e60}
.warning{background:#ffede3;color:#873013;padding:.65rem 1rem;font-weight:650;border-radius:.55rem}
main>section{margin-top:1.5rem;padding:1.5rem;background:white;border:1px solid #dce4ec;
 border-radius:1rem;box-shadow:0 2px 4px #12314805}
main>#costs{background:none;box-shadow:none}
section>h2{font-size:1.25rem}
footer{margin-top:2.25rem;padding-block:1.35rem .5rem;border-top:1px solid #dce4ec}
.case-readout{background:#123148;color:#fff;padding:1.25rem;border-radius:.8rem}
main .case-readout dt{color:#c7dce8}
main .case-readout dd{color:#7af5d7}
main .pair,main .scenario{border-radius:.85rem;overflow:hidden}
main .scenario h3{background:#123148}
main .track,main .track i{border-radius:6px}
main .scenario .rule,main .pair dl{background:#e9f7f4}
footer{padding-bottom:3rem}
[id]{scroll-margin-top:1rem}
section:target>h2{text-decoration:underline;text-decoration-color:#168678;text-underline-offset:.3em}
code{font:.9em/1.5 ui-monospace,Consolas,monospace;overflow-wrap:anywhere}
details{margin:.8rem 0;background:#fff;border:1px solid #dce4ec;border-radius:.7rem}
details>*:not(summary){margin-inline:1rem}
details>:last-child:not(summary){margin-bottom:1rem}
summary{cursor:pointer;color:#123148;font-weight:650;padding:1.2rem 1rem;border-radius:.6rem}
summary:hover,details[open]>summary{background:#e0f2ef}
.scroll{overflow:auto;scrollbar-color:#598581 #eef4f1;margin-block:1rem}
table{background:#fff;width:100%;border-collapse:collapse;text-align:right;font-size:.91rem}
caption{text-align:left;padding:.65rem 0;background:white;font-size:1rem;font-weight:700}
td,th{padding:.58rem .8rem;border-bottom:1px solid #d9e1dd;white-space:nowrap}
thead th{background:#edf2f7;color:#354a60}
tr>:first-child{text-align:left}
tbody tr:hover{background:#eff8f6}
@media(max-width:42rem){
 h1{font-size:1.55rem;margin-top:1rem} h2{font-size:1.25rem}
 nav{gap:.35rem;font-size:.82rem}
 nav a{padding:.55rem .65rem}
 .mast{padding-block:.7rem}.mast .kind{font-size:.8rem}
 .brand{font-size:1rem;gap:.45rem}
 main>section{padding:1rem;margin-top:1.1rem} td,th{padding:.45rem .55rem}
 .case-readout{padding:.85rem}
}
@media screen and (max-width:48rem){
 body :is(.mast span,.mast .kind,nav,code,table,.note,footer,.bars,.pan-hint,
 .case-readout dt,.case-factor small,.case-log small){font-size:max(.95rem,15px)}
}
@media(prefers-reduced-motion:no-preference){html{scroll-behavior:smooth}}
@media print{
 header,.skip,nav,footer{display:none}
 html{font-size:11pt;color:#000;background:#fff}
 code,table{font-size:13px}
 summary{padding:.55rem 1rem;min-height:0}
 main{width:100%}h1,h2,h3,caption,summary{break-after:avoid}
 .scroll{overflow:visible} tr,figure{break-inside:avoid}
 td,th{padding:.25rem;white-space:normal}table{table-layout:fixed}
 details::details-content{content-visibility:visible}
}
"""


def page(
    title: str, section: str, navigation: list[tuple[str, str]], body: str, *, extra_css: str = ""
) -> str:
    """Wrap trusted renderer markup. All labels are text, never markup or URLs."""
    links = "".join(
        f'<a href="#{escape(anchor)}">{escape(label)}</a>' for anchor, label in navigation
    )
    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline';
 base-uri 'none'; form-action 'none'">
<title>{escape(title)} · MotorClaimLab</title><style>{_STYLE}{extra_css}</style></head>
<body><a class="skip" href="#main">본문 바로가기</a>
<header><div class="mast"><div class="brand">
<svg viewBox="0 0 36 36" width="33" height="33" aria-hidden="true">
<path fill="#69edcf" d="M0 30 9 6h6l3 11 7-11h6l5 24h-7l-3-14-10 15-5-14-5 13Z"/>
</svg><span>MotorClaim<b>Lab</b></span></div>
<span class="kind">{escape(section)}</span></div></header>
<nav aria-label="보고서 목차">{links}</nav>
<main id="main"><h1>{escape(title)}</h1>{body}</main>
<footer><a href="#main">본문 처음으로</a> · MotorClaimLab v2 · 교육용 오프라인 연구</footer>
</body></html>
"""
