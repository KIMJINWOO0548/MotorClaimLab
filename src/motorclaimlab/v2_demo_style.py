"""Offline styles for the synthetic research overview and comparison controls."""

STYLE = """
*{box-sizing:border-box}
:root{--bg:#f3f6fa;--nav:#101f31;--ink:#142638;--sub:#52677b;--line:#dee5ed;--aqua:#007765;
 --mint:#68f2d2;--hot:#b54220;--side:218px;--pad:clamp(22px,3.25vw,56px);--radius:16px}
html{font:100%/1.5 "Segoe UI",system-ui,"Malgun Gothic",sans-serif;background:var(--bg);
 color:var(--ink);font-variant-numeric:tabular-nums;word-break:keep-all;overflow-wrap:anywhere}
body,h1,h2,h3,p,figure,fieldset{margin:0}
a{color:inherit;text-decoration:none}
a:hover{color:var(--aqua)}
:focus-visible{outline:3px solid #e56327;outline-offset:4px}
::selection{background:#a4eadc;color:#063733}
[id]{scroll-margin-top:24px}
.icon{flex:none;vertical-align:middle;width:1.24em;height:1.24em}
.sr,.skip:not(:focus),input[type=radio]{position:absolute;width:1px;height:1px;padding:0;
 overflow:hidden;clip-path:inset(50%);white-space:nowrap}
.skip:focus{position:fixed;left:12px;top:12px;background:#fff;padding:12px;z-index:9}
aside{display:flex;flex-direction:column;position:fixed;inset:0 auto 0 0;width:var(--side);
 color:#d5dfe9;background:var(--nav);overflow-y:auto;z-index:2}
.logo{display:flex;align-items:center;gap:10px;font:700 18px/1.15 "Segoe UI",system-ui,sans-serif;
 letter-spacing:-.6px;padding:30px 20px 24px;color:white}
.logo svg{width:33px;height:33px;flex:none}
.logo b{color:var(--mint)}
aside nav{padding:0 13px}
aside h2{font-size:12px;letter-spacing:.06em;color:#a4b6c9;margin:28px 15px 12px;font-weight:650}
aside a{display:flex;gap:14px;align-items:center;padding:13px 15px;border-radius:9px;
 margin:4px 0;font-weight:600;font-size:14px;letter-spacing:-.02em}
aside a:hover{background:#213448;color:white}
aside a .icon{font-size:16px}
aside .arrow{margin-left:auto;font-size:14px}
body:not(:has(main :target,main section:focus-within)) .home,
body:has(#trend:focus-within) a.history,body:has(#policies:focus-within) a.strategy,
body:has(#drift:focus-within) a.inputs,body:has(#limits:focus-within) a.source,
body:not(:has(section:focus-within)):has(#trend:target) a.history,
body:not(:has(section:focus-within)):has(#policies:target) a.strategy,
body:not(:has(section:focus-within)):has(#drift:target) a.inputs,
body:not(:has(section:focus-within)):has(#limits:target) a.source{
 background:#204649;color:#7dffe0}
body:has(.hero:focus-within) a.home{background:#204649;color:#7dffe0}
.side-end{margin-top:auto;padding-top:32px;color:#a7b9ca;font-size:12px}
.road{display:block;width:100%;height:auto}
.side-end p{padding:17px 24px 26px;line-height:1.8}
.side-end b{display:block;color:#e2eaf1;font-size:13px}
main{margin-left:var(--side)}
.inside{max-width:1500px;margin:auto;padding:0 var(--pad)}
.topbar{background:#fff;padding-block:6px;border-bottom:1px solid var(--line)}
.topbar .inside,.row,.by,.actions{display:flex;align-items:center;
 justify-content:space-between;gap:12px}
.topbar .inside{min-height:50px;color:var(--sub);font-size:13px}
.by,.actions{justify-content:flex-start;gap:9px}
.by strong{color:#243a52}
.actions{flex-wrap:wrap}
.sample{display:inline-flex;align-items:center;gap:6px;font-weight:650;font-size:12px;
 padding:5px 10px;border-radius:6px;background:#edf2f7;color:#43566a}
.topbar a,.go{display:inline-flex;align-items:center;gap:6px;font-weight:650}
.topbar a{padding:9px 0 9px 12px}
.heading{margin:31px 0 23px}
h1,h2,h3{line-height:1.32;letter-spacing:-.045em}
h1{font-size:clamp(26px,2.25vw,36px)}
h2{font-size:19px}
h3{font-size:16px}
.heading .by{flex-wrap:wrap;gap:13px}
.heading p,.muted{color:var(--sub);font-size:14px;margin-top:7px}
.dates{font-size:13px;font-weight:600;color:#394e61;display:flex;gap:8px;align-items:center}
.dates .icon{font-size:16px}
.flag{display:inline-flex;gap:6px;align-items:center;padding:5px 10px;border-radius:20px;
 font-size:12px;line-height:1.4;font-weight:700;white-space:nowrap}
.flag:before{content:"";width:6px;height:6px;border-radius:50%;background:currentColor}
.flag.s0{color:#006957;background:#dcf6ed}
.flag.s1{color:#885006;background:#fff1cc}
.flag.s2{color:#ab3719;background:#ffebe4}
.hero{display:grid;grid-template-columns:minmax(0,1.84fr) minmax(300px,1fr);gap:20px}
.panel{min-width:0;background:#fff;border:1px solid var(--line);border-radius:var(--radius);
 box-shadow:0 3px 6px #142e4604,0 1px 2px #142e4605;overflow:hidden}
.chart,.load{padding:23px 26px}
.chart{color:#f6fcff;background:#123148;border-color:#123148;
 display:flex;flex-direction:column;position:relative}
.chart h2{color:#e4f0f8;font-size:16px;font-weight:600;letter-spacing:-.02em}
.toggle{display:inline-flex;padding:3px;background:#eef2f6;border-radius:9px;gap:2px;font-size:12px;
 font-weight:650;color:#536478;flex:none}
.toggle label{padding:6px 12px;cursor:pointer;border-radius:6px;line-height:1.55}
.toggle label:hover{background:#dae7ec;color:#123148}
.toggle input:checked+label{color:#123148;background:#fff;box-shadow:0 1px 3px #112b4421}
.toggle input:focus-visible+label{outline:3px solid #df642c;outline-offset:2px}
.chart .toggle{background:#0b2235;color:#c7d9e6}
.chart .toggle label:hover{background:#33546a;color:#fff}
.chart .toggle input:checked+label{color:var(--mint);background:#295069}
.amount{display:flex;align-items:baseline;gap:13px;line-height:1.22;margin-top:7px;flex-wrap:wrap}
.amount b{font-size:clamp(35px,3.5vw,52px);letter-spacing:-.045em;line-height:1.2}
.amount span{font-weight:600;font-size:14px;color:#ffb49b}
.plot{position:relative;margin:32px 18px 26px 45px;flex:1;min-height:147px}
.plot svg{width:100%;height:100%;position:absolute;inset:0;overflow:visible}
.tick,.point,.xtick{position:absolute;white-space:nowrap;font-size:12px;color:#b7cbdb}
.fill{position:absolute;inset:0;background:linear-gradient(#48efcd66,#48efcd03)}
.tick{right:calc(100% + 14px);transform:translateY(-50%);line-height:1}
.xtick{top:calc(100% + 12px);transform:translateX(-50%)}
.point{font-weight:650;color:#fff;font-size:13px;transform:translate(-50%,-188%);line-height:1}
.plot svg+.xtick+.mark+.point{transform:translate(-13%,-188%)}
.point.last{color:var(--mint)}
.mark{position:absolute;transform:translate(-50%,-50%);width:10px;height:10px;background:#123148;
 border:2.5px solid var(--mint);border-radius:50%}
.mark.last{background:var(--mint);box-shadow:0 0 0 6px #6bf2ce26}
.chart .axis-note{font-size:12px;margin-top:17px;color:#bed1de}
.alt,.chart:has(#change:checked) .primary,#policies:has(#reviews:checked) .primary,
#drift .p1,#drift .p2{display:none}
.chart:has(#change:checked) .alt,#policies:has(#reviews:checked) .alt{display:block}
.chart .primary,.chart .alt{flex:1;flex-direction:column}
.chart .primary,.chart:has(#change:checked) .alt{display:flex}
.load{display:flex;flex-direction:column;align-items:stretch}
.load h2{font-size:17px}
.go{font-size:13px;color:var(--aqua);padding:5px 0}
.go:hover{text-decoration:underline}
.dial{position:relative;width:min(242px,97%);margin:20px auto 11px}
.dial svg{display:block;width:100%}
.dial strong,.dial small{position:absolute;left:0;right:0;text-align:center}
.dial strong{font-size:clamp(31px,2.65vw,43px);letter-spacing:-.05em;bottom:20%}
.dial small{bottom:5%;color:var(--sub);font-weight:600;font-size:12px}
.volumes{text-align:center;font-size:14px;font-weight:600}
.volumes span{color:#627587}
.volumes span:after{content:" → ";white-space:pre;margin-inline:7px}
.excess{display:flex;align-items:center;justify-content:center;gap:8px;background:#fff0e9;
 padding:10px;border-radius:8px;color:#a83b19;font-size:14px;margin-top:auto;font-weight:600}
.excess.ok{background:#e2f6ef;color:var(--aqua)}
.load .muted{text-align:center;font-size:12px;margin:5px 0 16px}
.sheet{margin-top:22px;padding:22px 25px}
.sheet .row{margin-bottom:16px}
table{width:100%;border-collapse:collapse;font-size:14px;text-align:right}
th,td{padding:15px 10px;border-bottom:1px solid #e6ebf1}
th{font-weight:650;text-align:left}
thead th{font-size:12px;font-weight:600;color:var(--sub);background:#f5f8fb;text-align:right;
 border-bottom:0;padding-block:11px}
thead th:first-child{text-align:left;border-radius:6px 0 0 6px}
thead th:last-child{border-radius:0 6px 6px 0}
tbody tr:last-child>*{border:0}
tbody tr:hover{background:#f8fafc}
td a,th a{display:inline-flex;align-items:center;gap:7px}
th a:hover{text-decoration:underline}
td strong{font-size:15px;font-weight:700}
td small,th small{font-size:12px;color:var(--sub);font-weight:400}
th small{margin-left:13px}
td small{display:block;margin-top:4px}
td.rise{color:var(--hot);font-weight:650}
td .arrow{margin-left:8px;color:#718198}
.track{position:relative;width:100%;height:22px;min-width:110px}
.track>*{position:absolute;top:50%;transform:translateY(-50%)}
.track i{height:5px;background:#7dd6c4;border-radius:4px}
.track b{background:#087664;border-radius:50%;width:10px;height:10px;margin-left:-5px}
.track span{height:22px;border-left:1px dashed #66788b}
td.rise+.interval i{background:#ffb18e}
td.rise+.interval b{background:#c24d28}
.sheet .muted{font-size:13px}
#trend p.muted{padding:14px 10px 1px;border-top:1px solid var(--line);margin-top:0}
#trend .row .muted{margin:0}
#trend .muted .icon{margin-right:6px}
#policies .selected{background:#ecf9f5}
#policies .selected th{color:var(--aqua)}
.meter{display:inline-block;width:100%;height:9px;background:#e8eef5;border-radius:4px;position:relative}
.meter i{display:block;border-radius:4px;height:100%;background:#7194ac}
.meter.over i{background:#d86b40}
.selected .meter i{background:var(--aqua)}
.meter b{position:absolute;border-left:2px solid #963b1e;height:17px;top:-4px}
#drift:has(#p1:checked) .p1,#drift:has(#p2:checked) .p2{display:block}
#drift:has(#p1:checked) .p3,#drift:has(#p2:checked) .p3{display:none}
#drift tbody :is(td,th){padding-block:9px}
details{border-top:1px solid var(--line);padding:.9rem 0}
summary{cursor:pointer;font-weight:650;color:#28485b}
details p{color:#506274;font-size:14px;margin-top:8px;max-width:80ch;line-height:1.8}
#limits h2{margin-bottom:16px}
footer{font-size:12px;color:var(--sub);padding:22px 0 36px;display:flex;
 justify-content:space-between;gap:8px}
@media(prefers-reduced-motion:no-preference){
 html{scroll-behavior:smooth}a,label{transition:color .14s,background-color .14s}
}
@media(max-width:1199px){
 :root{--side:192px;--pad:23px}
 .logo{font-size:16px;gap:7px;padding-inline:16px}
 aside a{padding-inline:11px;gap:10px}
 .chart,.load,.sheet{padding:20px}
 .hero{gap:16px}
 th small{display:block;margin-left:0}
}
@media(max-width:1020px){
 :root{--side:0px}
 aside{position:static;width:auto;flex-direction:row;align-items:center;justify-content:space-between;
 padding-inline:var(--pad);gap:12px;flex-wrap:wrap}
 .side-end,aside h2,.topbar .by,aside a .icon{display:none}
 .logo{padding:12px 0}
 aside nav{display:flex;gap:6px;padding:0;flex-wrap:wrap}
 aside a{padding:8px;font-size:13px}
 .topbar .inside{min-height:44px;justify-content:end}
 .heading{margin:20px 0}
}
@media(max-width:830px){
 .hero{grid-template-columns:1fr}
 .load{display:grid;grid-template-columns:1fr 1fr;align-items:center;column-gap:15px}
 .load .row{grid-column:1/-1}.load .dial{grid-row:2/5;margin-bottom:0}
 .volumes{align-self:end}.load .muted{margin-bottom:2px}.excess{margin-top:4px;align-self:start}
 .sheet{margin-top:16px}
 .heading{align-items:start;flex-direction:column}
 .plot{min-height:145px}
}
@media(max-width:675px){
 :root{--pad:16px;--radius:13px}
 aside{position:relative;gap:0;padding-bottom:8px}
 aside nav{width:100%;display:grid;grid-template-columns:repeat(4,1fr);gap:3px}
 aside a{margin:0;padding:10px 3px;font-size:12px;justify-content:center}
 aside .source{position:absolute;top:10px;right:16px;padding-inline:6px}
 aside a[href$=".html"]{grid-column:span 2;color:#99e4d4}
 .topbar{display:none}
 .heading .by{gap:8px}
 h1{font-size:23px}.heading p{font-size:13px}
 .heading .dates{font-size:12px}
 .hero,.by{gap:12px}
 .chart,.load,.sheet{padding:17px}
 .chart h2{font-size:14px}.chart .row{gap:6px;flex-wrap:wrap}
 .toggle label{padding:6px 9px}
 .plot{min-height:125px;margin:30px 18px 22px 33px}
 .point,.xtick,.tick{font-size:12px}
 .tick{right:calc(100% + 8px)}
 .amount b{font-size:34px}
 .amount span{font-size:12px}
 .dial strong{font-size:clamp(24px,6vw,32px)}
 .sheet h2,.load h2{font-size:17px}
 .load .dial{margin-top:12px}
 .load .volumes span{display:block;font-size:12px}
 .load .volumes span:after{display:none}
 .load .volumes{font-size:13px}
 .load .muted{font-size:12px}
 .excess{font-size:12px;padding:6px;gap:4px}
 .sheet .row{align-items:flex-start;flex-wrap:wrap;margin-bottom:10px}
 .flag{font-size:12px;padding-inline:7px}
 .interval,thead th.interval,td.ticks{display:none}
 th,td{padding:12px 4px;font-size:12px}
 td strong{font-size:13px}
 th small,td small{font-size:12px}
 #trend table,#trend tbody,#trend tr{display:block}
 #trend tr{display:grid;grid-template-columns:auto auto 1fr;gap:9px 8px;align-items:center;
 border-top:1px solid var(--line);padding-block:12px}
 #trend thead{display:none}
 #trend th,#trend td{padding:0;border:0}
 #trend td:last-child{grid-row:1;grid-column:3}
 #trend td:last-child .arrow{margin-left:0}
 #trend th{grid-column:1/3}
 #trend th small{display:inline;margin-left:7px}
 #trend .number:before{content:"비용 ";color:var(--sub)}
 #trend .number{justify-self:start}
 #trend td small{margin:0}
 #trend p.muted{padding-inline:0}
 .sheet .muted{font-size:12px}
 .load .dial small{display:none}
 td .meter{height:7px}
 footer{flex-wrap:wrap}
}
@media(max-width:390px){
 .load{column-gap:6px}.dial strong{font-size:21px}.load .dial small{display:none}
 .dial strong{bottom:-3%}.load .dial{margin:0}.excess .icon{display:none}
 .chart h2{font-size:13px}.chart{padding:14px}.chart .row{gap:4px}
 .heading .flag{padding:4px 6px;font-size:12px}
 .toggle label{font-size:12px;padding-inline:6px}
 .sheet{padding:14px}.point{font-size:12px}
 .load{padding:14px}.excess{font-size:12px;text-align:center;text-wrap:balance}
 h1{font-size:21px}.heading .by{gap:5px}
 th,td{padding-inline:2px}
 #trend tr{gap:9px 4px}
}
@media print{
 :root{--side:0;--pad:0}
 html{background:white;font-size:10pt;print-color-adjust:exact}
 aside,.topbar,footer,.toggle,.go{display:none}
 caption.sr{position:static;clip-path:none;width:auto;height:auto}
 .panel{break-inside:avoid}
 .sheet{margin-top:12px}
 details::details-content{content-visibility:visible}
}
"""
