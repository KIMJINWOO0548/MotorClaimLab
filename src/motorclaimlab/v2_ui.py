"""Shared, network-free reading layout for locally generated research reports."""

from html import escape

_STYLE = """
*{box-sizing:border-box}
html{font:100%/1.65 system-ui,"Malgun Gothic",sans-serif;color:#152e32;background:#f7f8f5;
 font-variant-numeric:tabular-nums;word-break:keep-all;overflow-wrap:anywhere}
body,figure{margin:0}
::selection{background:#b6e6df;color:#073f46}
main,.mast,nav,footer{width:min(74rem,92%);margin-inline:auto}
header{background:#073f46;color:#fff}
.mast,.brand,nav{display:flex;align-items:center;flex-wrap:wrap}
.mast{justify-content:space-between;gap:.4rem 1.5rem;padding-block:1rem}
.brand{font-weight:750;letter-spacing:-.02em;font-size:1.18rem;gap:.65rem}
.mast span{color:#ceece7;font-size:.92rem}
nav{gap:.25rem 1.4rem;font-weight:650;margin-block:.5rem}
nav a{padding:.6rem 0;text-decoration:none;border-bottom:2px solid transparent}
nav a:hover{border-color:currentColor}
a{color:#00635e;text-underline-offset:.21em;text-decoration-thickness:.09em}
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
.warning{background:#ffede3;color:#873013;padding:.65rem 1rem;font-weight:650}
section,footer{margin-top:2.25rem;padding-block:1.35rem .5rem;border-top:1px solid #b3c6c3}
footer{padding-bottom:3rem}
[id]{scroll-margin-top:1rem}
section:target>h2{text-decoration:underline;text-decoration-color:#168678;text-underline-offset:.3em}
code{font:.9em/1.5 ui-monospace,Consolas,monospace;overflow-wrap:anywhere}
details{margin:.8rem 0;background:#fff;border:1px solid #c8d4d1}
details>*:not(summary){margin-inline:1rem}
details>:last-child:not(summary){margin-bottom:1rem}
summary{cursor:pointer;color:#073f46;font-weight:650;padding:1rem}
summary:hover,details[open]>summary{background:#e0f2ef}
.scroll{overflow:auto;scrollbar-color:#598581 #eef4f1;margin-block:1rem}
table{background:#fff;width:100%;border-collapse:collapse;text-align:right;font-size:.91rem}
caption{text-align:left;padding:.65rem 0;background:#f7f8f5;font-size:1rem;font-weight:700}
td,th{padding:.58rem .8rem;border-bottom:1px solid #d9e1dd;white-space:nowrap}
thead th{background:#e5efed;color:#294a4a}
tr>:first-child{text-align:left}
tbody tr:hover{background:#eff8f6}
@media(max-width:42rem){
 h1{font-size:1.55rem;margin-top:1rem} h2{font-size:1.25rem}
 nav{column-gap:1rem;font-size:.92rem}
 .mast{padding-block:.7rem}.mast span{font-size:.85rem}
 section{margin-top:1.7rem} td,th{padding:.45rem .55rem}
}
@media print{
 header,.skip,nav,footer{display:none}
 html{font-size:10pt;color:#000;background:#fff}
 main{width:100%}h1,h2,h3,caption,summary{break-after:avoid}
 .scroll{overflow:visible} tr,figure{break-inside:avoid}
 td,th{padding:.25rem;white-space:normal}table{font-size:8pt;table-layout:fixed}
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
<svg viewBox="0 0 34 28" width="34" height="28" fill="none" aria-hidden="true">
<path d="M2 25V14M11 25V9M20 25V13M29 25V3" stroke="#84ded0" stroke-width="4"/>
<path d="M1 8L10 3L19 7L28 1" stroke="white" stroke-width="2"/>
</svg>MotorClaimLab</div><span>{escape(section)}</span></div></header>
<nav aria-label="보고서 목차">{links}</nav>
<main id="main"><h1>{escape(title)}</h1>{body}</main>
<footer><a href="#main">본문 처음으로</a> · MotorClaimLab v2 · 교육용 오프라인 연구</footer>
</body></html>
"""
