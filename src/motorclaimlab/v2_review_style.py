"""Paired interval and review evidence, extending the offline monitoring theme."""

REVIEW_STYLE = """
.topbar{padding:6px 0}
.change-value{display:flex;align-items:baseline;flex-wrap:wrap;gap:4px 18px;margin:8px 0 18px}
.change-value b{font-size:clamp(36px,3.8vw,58px);line-height:1.2;letter-spacing:-.03em}
.change-value span{font-size:14px;color:#c0e7f0}
.change-value .icon{margin-inline:4px;color:var(--mint)}
.interval{display:grid;align-content:center;flex:1;font-size:13px;color:#c6dbe8}
.interval figcaption,.chart-key{display:flex;flex-wrap:wrap;align-items:center;gap:6px 14px}
.interval figcaption{justify-content:space-between;border-top:1px solid #395569;padding-top:17px}
.interval strong{color:white;font-size:15px;font-weight:650}
.ruler{position:relative;height:58px;margin:14px 0 16px}
.ruler i,.ruler::before,.whisker::after{position:absolute;display:block}
.ruler::before,.whisker::after{content:"";width:100%;top:50%;border-top:1px solid #6b8698}
.guard,.origin{inset:0 0 0 var(--threshold);border-left:2px solid #ffab84;background:#593f39}
.origin{left:var(--zero);border-left:1px dashed #c1dbec;background:none}
.whisker{height:28px;top:15px;border-inline:2px solid var(--mint)}
.whisker::after{border-width:3px;border-color:var(--mint);margin-top:-1px}
.estimate{width:16px;height:16px;top:50%;transform:translate(-50%,-50%);
 background:var(--mint);border:2px solid #123148;border-radius:50%}
.chart-key{gap:8px 20px;font-size:13px}
.limit-finding{margin-top:14px;color:#e2f5ff;font-size:14px;font-weight:600}
.chart-key span{display:inline-flex;align-items:center;gap:7px}
.chart-key span::before{content:"";width:9px;height:9px;border-radius:50%;background:var(--mint)}
.chart-key span+span::before{width:0;height:14px;background:none;border-radius:0;
 border-left:1px dashed #c1dbec}
.chart-key span:last-child::before{border-left:2px solid #ffab84}
.allocation{display:flex;flex-direction:column;justify-content:space-between;gap:23px;
 padding:23px 26px}
.allocation .row{flex-wrap:wrap}
.allocation h2{font-size:17px}
.allocation strong,.load-item span{font-size:14px;font-weight:500;color:var(--sub)}
.load-item b{font-size:17px}
.measure{display:flex;position:relative;background:#edf2f6;height:12px;margin-top:10px}
.measure i{background:#69849b}
.measure i+i{background:#d95828}
.measure::after{content:"";position:absolute;inset:-4px 0 -4px var(--quota);
 border-left:2px solid var(--ink)}
.load-item+.load-item i:first-child{background:#008772}
.quota-note{font-size:14px;font-weight:650;padding:11px;border-radius:8px;text-align:center}
.quota-note .icon{margin-right:7px}
.over{background:#fff0e8;color:#ab3719}
.within,.ok{color:#006957;background:#dcf6ed}
.ok{padding:4px 10px;border-radius:6px;font-size:13px}
.rules ul,.trail{list-style:none;margin:0;padding:0}
.rules li,.columns{display:grid;grid-template-columns:1fr 1.65fr 2.1fr 80px;
 align-items:center;gap:16px;padding:14px 12px;font-size:14px}
.rules li+li{border-top:1px solid #e6ebf1}
.rules li:hover{background:#f8fafc}
.columns{color:var(--sub);background:#f5f8fb;padding-block:10px;
 border-radius:6px;font-weight:600;font-size:13px}
.columns :last-child,.rules .flag{justify-self:end}
.rules small,.trail p{font-size:13px;color:var(--sub)}
.rules details p{max-width:75ch}
.trail{display:grid;grid-template-columns:repeat(3,1fr);gap:28px}
.trail li{padding:5px 0 5px 18px;border-left:3px solid #cddde8;line-height:1.6;font-size:15px}
.trail li:last-child{border-color:var(--aqua)}
.trail p,.limits p{margin-top:6px}
.delay{margin-top:22px}
.delay p{max-width:75ch;font-size:14px}
.delay p+p{margin-top:10px}
.delay .by{gap:24px;flex-wrap:wrap}
.delay .go{text-decoration:underline;text-underline-offset:3px}
.limits{margin-top:28px;font-size:14px;color:var(--sub)}
.limits h2{font-size:16px;color:var(--ink)}
@media screen{
 .rules:has(#failed-only:checked) .passed{display:none}
 aside h2,.side-end,.sample,.toggle,footer,.flag{font-size:13px}
 .toggle label,footer a{display:inline-flex;align-items:center;justify-content:center}
 .toggle input:checked+label{box-shadow:inset 0 0 0 2px var(--aqua)}
 .toggle input:focus-visible+label{outline-offset:3px}
 a,summary,.toggle label{min-height:44pt;min-width:44pt}
 details{padding:0}
 summary{padding:1.1rem 0}
 details[open]{padding-bottom:1rem}
 footer{align-items:center;flex-wrap:wrap}
}
@media(max-width:1199px){
 .allocation{padding:20px}
 .rules li,.columns{font-size:13px;gap:10px;grid-template-columns:1fr 1.6fr 1.8fr 74px}
}
@media(max-width:830px){
 .allocation{gap:17px}
 .chart-key{font-size:13px}
 .trail{gap:15px}
}
@media screen and (max-width:768px){
 body :is(aside a,.topbar a,.sample,.go,.heading p,.heading .dates,.heading .flag,
 .chart h2,.change-value span,.chart-key,.interval figcaption,.limit-finding,
 .load-item span,.allocation strong,.quota-note,.toggle label,.columns,.rules li,
 .rules small,.rules .flag,.ok,.trail p,details p,.limits,footer){font-size:15px}
 .rules .row{flex-wrap:wrap}
}
@media(max-width:675px){
 h1{font-size:23px}
 .logo{min-height:44pt}
 aside .source{top:0}
 aside nav{grid-template-columns:repeat(3,1fr)}
 aside a[href$=".html"]{grid-column:span 1}
 .allocation{padding:17px}
 .chart-key{gap:8px 14px}
 .columns{display:none}
 .rules li{grid-template-columns:1fr auto;padding:14px 0;gap:4px 8px}
 .rules li b{font-size:15px}
 .rules li .flag{grid-row:1;grid-column:2}
 .rules li span:not(.flag),.rules li small{grid-column:1/-1}
 .rules li small::before{content:"조건 · "}
 .trail{grid-template-columns:1fr;gap:20px}
 .trail li{padding-block:0}
}
@media print{
 :focus-visible{outline:none}
 @page{size:A4;margin:10mm 11mm}
 html{font-size:10pt;line-height:1.4}
 .flag,.limit-finding,.rules li,.columns,.rules summary,details p,.limits,.delay p{font-size:13px}
 .limit-finding{margin-top:5px}
 .hero{grid-template-columns:1.8fr 1fr;gap:10px}
 .heading{margin:0 0 10px;flex-direction:row;align-items:center}
 .allocation,.chart,.sheet{padding:10px}
 .chart-key{gap:6px 12px}
 .allocation{gap:9px}
 .change-value{margin:4px 0}
 .change-value b{font-size:26px}
 .interval figcaption{padding-top:5px}
 .ruler{margin:5px 0}
 .sheet .row{margin-bottom:6px}
 .rules li,.columns{padding:5px 7px;gap:7px;grid-template-columns:1fr 1.9fr 2.2fr 72px}
 .rules .flag{padding-block:2px}
 details{padding:7px 0 0}
 summary{list-style:none}
 .rules details p,.delay p{max-width:none;margin-top:4px;line-height:1.4}
 .trail{gap:12px}
 .trail li{font-size:14px;padding:2px 0 2px 10px;line-height:1.4}
 .limits,.delay{margin-top:10px}
}
"""
