"""Phone-friendly web page for a scan `view`: stat tiles, a ranked bar chart and cards with trend lines."""
from html import escape as esc

CSS = """
*{box-sizing:border-box}
body{margin:0;background:var(--page)}
.viz-root{color-scheme:light;--page:#f6f6f6;--surface-1:#ffffff;--text-primary:#191919;--text-secondary:#666666;
--grid:#e6e6e6;--series-1:#257de0;--good:#0aac23;--critical:#dc3c3d;--neutral:#9c9c9c;
font:15px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--text-primary);background:var(--page);
max-width:760px;margin:0 auto;padding:16px 12px 40px}
@media (prefers-color-scheme:dark){.viz-root{color-scheme:dark;--page:#101010;--surface-1:#191919;--text-primary:#efefef;
--text-secondary:#9c9c9c;--grid:#2e2e2e;--series-1:#338ced;--critical:#eb6263;--neutral:#777777}}
h1{font-size:22px;margin:0 0 2px}h2{font-size:16px;margin:0 0 4px}
.sub,.note{color:var(--text-secondary);font-size:13px;margin:0}
.badge{display:inline-block;border:1px solid var(--grid);border-radius:999px;padding:1px 8px;font-size:12px;margin-left:6px;
color:var(--text-secondary);vertical-align:middle}
.card{background:var(--surface-1);border-radius:12px;padding:14px 12px;margin-top:12px}
.tiles{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-top:12px}
.tile{background:var(--surface-1);border-radius:12px;padding:10px 12px}
.tile b{display:block;font-size:24px;font-weight:600;line-height:1.2}
.tile span{font-size:12px;color:var(--text-secondary)}
.bars{margin-top:10px}
.bar-row{display:grid;grid-template-columns:52px 1fr;align-items:center;gap:6px;padding:3px 0;border-radius:6px;cursor:pointer}
.bar-row:focus-visible{outline:2px solid var(--series-1);outline-offset:1px}
.bar-row .t{font-weight:600;font-size:13px}
.track{display:flex;align-items:center;gap:6px;min-width:0}
.bar{height:16px;min-width:2px;background:var(--series-1);border-radius:0 4px 4px 0;flex:0 0 auto}
.track .v{font-size:12px;font-variant-numeric:tabular-nums;white-space:nowrap}
.rows{margin-top:6px}
.row{display:grid;grid-template-columns:22px minmax(0,1fr) 96px;gap:8px;align-items:center;padding:10px 0;border-top:1px solid var(--grid)}
.row:first-child{border-top:0}
.row .n{color:var(--text-secondary);font-size:12px;font-variant-numeric:tabular-nums}
.row .name{font-size:12px;color:var(--text-secondary);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.row .tk{font-weight:600}
.row .nums{font-size:12px;color:var(--text-secondary);font-variant-numeric:tabular-nums;margin-top:2px}
.row .nums b{color:var(--text-primary);font-weight:600}
.act{display:inline-flex;align-items:center;gap:5px;font-size:12px;font-weight:600;margin-top:4px}
.act i{width:8px;height:8px;border-radius:50%;background:var(--neutral);display:inline-block}
.act.buy i{background:var(--good)}.act.sell i{background:var(--critical)}.act.hold i{background:var(--series-1)}
.spark{display:block}.spark polyline{fill:none;stroke:var(--series-1);stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
.spark circle{fill:var(--series-1);stroke:var(--surface-1);stroke-width:2}
.side{text-align:right}.side .p{font-size:13px;font-variant-numeric:tabular-nums}
#tip{position:fixed;z-index:9;pointer-events:none;background:var(--text-primary);color:var(--surface-1);border-radius:8px;
padding:8px 10px;font-size:12px;line-height:1.5;max-width:260px;display:none;white-space:pre-line}
"""

JS = """
(function(){
  var tip=document.getElementById('tip');
  function show(el){
    tip.textContent=el.getAttribute('data-tip');tip.style.display='block';
    var r=el.getBoundingClientRect(),w=tip.offsetWidth,h=tip.offsetHeight;
    var x=Math.min(Math.max(8,r.left+60),window.innerWidth-w-8);
    var y=r.bottom+6;if(y+h>window.innerHeight-8)y=Math.max(8,r.top-h-6);
    tip.style.left=x+'px';tip.style.top=y+'px';
  }
  function hide(){tip.style.display='none'}
  document.querySelectorAll('.bar-row').forEach(function(el){
    el.addEventListener('pointerenter',function(){show(el)});
    el.addEventListener('pointerleave',hide);
    el.addEventListener('focus',function(){show(el)});
    el.addEventListener('blur',hide);
    el.addEventListener('click',function(e){e.stopPropagation();show(el)});
  });
  document.addEventListener('click',hide);
  window.addEventListener('scroll',hide,{passive:true});
})();
"""

ACT_CLASS = {"КУПИ": "buy", "ПРОДАЙ": "sell", "ДРЪЖ": "hold"}


def pct(x):
    return f"{x * 100:+.1f}%"


def sparkline(values, w=96, h=30, pad=5):
    """Small 6-month price line with a dot on the latest close."""
    if not values or len(values) < 2:
        return ""
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1.0
    pts = [(pad + i * (w - 2 * pad) / (len(values) - 1), h - pad - (v - lo) * (h - 2 * pad) / span)
           for i, v in enumerate(values)]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    return (f'<svg class="spark" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" '
            f'aria-label="Цена за 6 месеца: от {values[0]:.2f} до {values[-1]:.2f}">'
            f'<polyline points="{line}"/><circle cx="{pts[-1][0]:.1f}" cy="{pts[-1][1]:.1f}" r="4"/></svg>')


def act(label):
    return f'<span class="act {ACT_CLASS.get(label, "")}"><i></i>{esc(label)}</span>'


def render(v):
    """Complete HTML document for a scan view."""
    top_val = max([r["r6"] for r in v["leaders"]] + [1e-9])
    bars, rows = [], []
    for r in v["leaders"]:
        tip = (f"{r['symbol']} · {r['name']}\nЦена: {r['close']:.2f} USD\n1 м.: {pct(r['r1'])}   3 м.: {pct(r['r3'])}   "
               f"6 м.: {pct(r['r6'])}\nТренд: {r['age']} дни\nДействие: {r['label']}")
        width = max(0.0, r["r6"]) / top_val * 100
        bars.append(f'<div class="bar-row" tabindex="0" data-tip="{esc(tip)}"><span class="t">{esc(r["symbol"])}</span>'
                    f'<span class="track"><span class="bar" style="width:calc((100% - 62px) * {width / 100:.4f})"></span>'
                    f'<span class="v">{pct(r["r6"])}</span></span></div>')
        rows.append(f'<div class="row"><span class="n">{r["rank"]}</span><div><div><span class="tk">{esc(r["symbol"])}</span></div>'
                    f'<div class="name">{esc(r["name"])} · {esc(r["sector"])}</div>'
                    f'<div class="nums">1 м. {pct(r["r1"])} · 3 м. {pct(r["r3"])} · 6 м. <b>{pct(r["r6"])}</b></div>{act(r["label"])}</div>'
                    f'<div class="side">{sparkline(r["spark"])}<div class="p">{r["close"]:.2f} USD</div></div></div>')
    if v["holdings"]:
        own = []
        for h in v["holdings"]:
            r = h["row"]
            detail = (f'<div class="nums">6 м. <b>{pct(r["r6"])}</b> · място {h["rank"] or "-"}</div>' if r else "")
            side = (f'{sparkline(r["spark"])}<div class="p">{r["close"]:.2f} USD</div>' if r else '<div class="p">няма данни</div>')
            own.append(f'<div class="row"><span class="n"></span><div><div><span class="tk">{esc(h["symbol"])}</span></div>'
                       f'<div class="name">{esc(h["reason"])}</div>{detail}{act(h["action"])}</div><div class="side">{side}</div></div>')
        holdings = f'<div class="rows">{"".join(own)}</div>'
    else:
        holdings = (f'<p class="note">Файлът holdings.txt е празен, затова първите {v["top"]} са отбелязани с КУПИ. '
                    'Впиши притежаваните тикери, за да получаваш ДРЪЖ и ПРОДАЙ.</p>')
    badge = "на живо, предварително" if v["live"] else "по затворени свещи"
    return f"""<!DOCTYPE html>
<html lang="bg"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Скенер на акции</title><style>{CSS}</style></head>
<body><div class="viz-root">
<h1>Скенер на акции</h1>
<p class="sub">{esc(v["when"])}<span class="badge">{badge}</span></p>
<div class="tiles">
<div class="tile"><b>{v["scanned"]}</b><span>сканирани акции</span></div>
<div class="tile"><b>{v["uptrend"]}</b><span>във възходящ тренд</span></div>
<div class="tile"><b>{v["failed"]}</b><span>незаредени</span></div>
</div>
<div class="card"><h2>Ръст за 6 месеца: първите {v["exit_rank"]}</h2>
<p class="note">Само акции във възходящ тренд. Докосни ред за подробности.</p>
<div class="bars">{"".join(bars)}</div></div>
<div class="card"><h2>Класиране и действие</h2>
<p class="note">Държиш до {v["top"]} акции; продаваш, когато акция излезе от първите {v["exit_rank"]} или трендът ѝ се обърне.
Линията е цената за последните 6 месеца.</p>
<div class="rows">{"".join(rows)}</div></div>
<div class="card"><h2>Твоите акции</h2>{holdings}</div>
<p class="note" style="margin-top:14px">Не е инвестиционен съвет. Класирането е само по цени (S&amp;P 500, данни от Yahoo Finance).
В backtest за 2017–2026 г. това правило не изпревари индекса.</p>
<div id="tip" role="tooltip"></div></div><script>{JS}</script></body></html>
"""
