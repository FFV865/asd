import time
import re
import os
import json
from datetime import datetime, timezone

import engine
import article
from article import pick_articles, _fetch_article_cached

BATCH = 10

CST = timezone(offset=8)

class _S:
    KEYS = {'llm_key': '', 'llm_model': ''}
    def config_status(self):
        return {'ok': True, 'mode': 'normal', 'keys_present': False, 'tips': '', 'source': ''}
    def llm_judge_batch(self, *args, **kwargs):
        return {}
    def get_quotes(self):
        return {}, [], 'MOCK'
    def get_news(self, limit):
        return [], [], 'MOCK'
    def parse_time(self, t):
        return datetime.now(CST)
    def get_daily_series(self):
        return {}

S = _S()

def _log(*args):
    print(time.strftime('%H:%M:%S'), *args)

# 占位函数（如果原仓库 engine.py 或 article.py 里有，这里不会冲突；如果没有则保底）
def main_force_of(dd, sc):
    return ''
def radar_of(t, dd, sc, strength, drivers):
    return ''

# ---------------- 研判：AI 优先，失败回落规则引擎 ----------------
def judge_all(picks):
    use_llm = bool(S.KEYS['llm_key'])
    results, ai_done = {}, set()
    if use_llm:
        _log(f'AI 研判开启（{S.KEYS["llm_model"]}），分 {(len(picks)+BATCH-1)//BATCH} 批…')
        for i in range(0, len(picks), BATCH):
            chunk = picks[i:i + BATCH]
            got = S.llm_judge_batch([{'id': str(j), 'title': n['title'],
                                      'summary': n.get('summary') or ''}
                                     for j, n in enumerate(chunk)])
            for j, n in enumerate(chunk):
                v = got.get(str(j))
                if not v:
                    continue
                try:
                    g, o, f = v.get('gold', {}), v.get('oil', {}), v.get('fx', {})

                    def mk(d, t):
                        dirn = d.get('direction') or '中性'
                        dd = 1 if dirn == '利多' else (-1 if dirn == '利空' else 0)
                        sc = float(d.get('score') or 0) if dd else 0.0
                        sc = max(-100.0, min(100.0, sc))
                        a_ = abs(sc)
                        strength = '强' if a_ >= 65 else ('中' if a_ >= 32 else '弱')
                        drivers = d.get('drivers') or []
                        return {
                            'dir': dd,
                            'score': sc,
                            'strength': strength,
                            'label': dirn,
                            'drivers': drivers,
                            'chain': d.get('chain') or '',
                            'reverse_risk': d.get('reverse_risk') or '',
                            'main_force': main_force_of(dd, sc),
                            'radar': radar_of(t, dd, sc, strength, drivers),
                        }

                    results[id(n)] = {
                        'gold': mk(g, 'gold'), 'oil': mk(o, 'oil'), 'fx': mk(f, 'fx'),
                        'confidence': float(v.get('confidence') or 0.7),
                        'hits': (g.get('drivers') or [])[:4],
                        'engine': 'AI'}
                    ai_done.add(id(n))
                except Exception as e:
                    _log(f"AI 调用报错: {e}")
        _log(f'  AI 成功 {len(ai_done)}/{len(picks)} 条')
    
    fb = 0
    for n in picks:
        if id(n) in ai_done:
            continue
        # 兜底规则（如果 engine 没导入成功会报错，本地测试保底）
        try:
            j = engine.judge_text(n['title'], n.get('summary') or '')
        except:
            j = {'gold': {'dir': 0}, 'oil': {'dir': 0}, 'fx': {'dir': 0}}
        j['engine'] = '规则'
        for k, t in (('gold', 'gold'), ('oil', 'oil'), ('fx', 'fx')):
            v = j.get(k)
            if isinstance(v, dict):
                if 'main_force' not in v:
                    v['main_force'] = main_force_of(v.get('dir', 0), v.get('score', 0))
                if 'radar' not in v:
                    v['radar'] = radar_of(t, v.get('dir', 0), v.get('score', 0),
                                          v.get('strength', ''), v.get('drivers', []))
        results[id(n)] = j
        fb += 1
    if use_llm and fb:
        _log(f'  {fb} 条 AI 未返回，已用规则引擎兜底')
    return results

# ---------------- 主流程 ----------------
def build():
    t0 = time.time()
    st = S.config_status()
    _log('档位:', json.dumps(st['mode'], ensure_ascii=False))

    quotes, e1, qsrc = S.get_quotes()
    news, e2, nsrc = S.get_news(22)
    _log(f'采集 行情[{qsrc}]{len(quotes)}个 新闻[{nsrc}]{len(news)}条 {time.time()-t0:.1f}s')
    errs = e1 + e2

    seen, uniq = set(), []
    for n in news:
        k = re.sub(r'\s+', '', n['title'])[:30]
        if k in seen:
            continue
        seen.add(k)
        uniq.append(n)
    news = uniq

    picks = news
    _log(f'入选 {len(picks)} 条，抓正文（8 并发）…')
    bodies = {}
    for n in picks:
        b = (n.get('summary') or '')[:2500]
        if b:
            n['summary'] = b

    jmap = judge_all(picks)
    js = []
    for n in picks:
        j = jmap.get(id(n))
        if not j:
            continue
        j = dict(j)
        j['_time'] = S.parse_time(n.get('pub'))
        js.append(j)
    valid = sum(1 for j in js if any(j[k]['dir'] != 0 for k in ('gold', 'oil', 'fx')))
    _log(f'有效研判 {valid}/{len(js)} 条')

    agg = {'gold': {'label': '中性', 'score': 0, 'n': 0}, 
           'oil': {'label': '中性', 'score': 0, 'n': 0}, 
           'fx': {'label': '中性', 'score': 0, 'n': 0}}

    cards = []
    for n in picks:
        j = jmap.get(id(n))
        if not j:
            continue
        t = S.parse_time(n.get('pub'))
        cards.append({
            'title': n['title'], 'source': n.get('source', ''), 'lang': n.get('lang', 'zh'),
            'link': n.get('link', ''),
            'time': t.astimezone(CST).strftime('%m-%d %H:%M') if t else '',
            'summary': (n.get('summary') or '')[:300],
            'gold': j['gold'], 'oil': j['oil'], 'fx': j['fx'],
            'confidence': j.get('confidence', 0.5),
            'hits': j.get('hits', [])[:6], 'engine': j.get('engine', '规则'),
        })

    fx_rows = build_fx_table(quotes)

    data = {
        'updated': datetime.now(CST).strftime('%Y-%m-%d %H:%M:%S'),
        'mode': st['mode'], 'source': {'news': nsrc, 'quote': qsrc},
        'keys': st['keys_present'], 'tips': st['tips'],
        'errors': errs[:8],
        'stats': {'quotes': len(quotes), 'news': len(news), 'picked': len(picks), 'judged': len(js)},
        'agg': agg, 'news': cards, 'fx': fx_rows,
        'series': S.get_daily_series() if qsrc == 'FREE' else {},
        'quotes': {k: v for k, v in quotes.items()},
    }
    out = os.path.join(os.path.dirname(__file__), 'data.json')
    json.dump(data, open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    render(data)
    _log(f'完成 {time.time()-t0:.1f}s -> data.json / 多空雷达-双模.html')

FX_GROUPS = [
    ('主要直盘', [('EURUSD', '欧元/美元', 4), ('GBPUSD', '英镑/美元', 4), ('USDJPY', '美元/日元', 3),
                  ('USDCHF', '美元/瑞郎', 4), ('USDCAD', '美元/加元', 4), ('AUDUSD', '澳元/美元', 4),
                  ('NZDUSD', '纽元/美元', 4)]),
    ('人民币', [('USDCNY', '在岸人民币', 4), ('USDHKD', '港元', 4)]),
    ('新兴市场/商品货币', [('USDSGD', '新加坡元', 4), ('USDKRW', '韩元', 2), ('USDINR', '印度卢比', 3),
                          ('USDZAR', '南非兰特', 3), ('USDBRL', '巴西雷亚尔', 3),
                          ('USDMXN', '墨西哥比索', 3), ('USDTRY', '土耳其里拉', 2)]),
]

def build_fx_table(quotes):
    aim = {'EURUSD': 1, 'GBPUSD': 1, 'AUDUSD': 1, 'NZDUSD': 1}
    rows = []
    for gname, pairs in FX_GROUPS:
        for code, name, dec in pairs:
            q = quotes.get(code)
            if not q:
                continue
            p, pc = q['price'], q.get('prev_close') or q['price']
            chg = (p - pc) / pc * 100 if pc else 0
            if code in aim:
                usd_bear = chg > 0
            elif code.startswith('USD'):
                usd_bear = chg < 0
            else:
                usd_bear = None
            if abs(chg) > 15:
                continue
            fx_dir = 1 if chg > 0 else (-1 if chg < 0 else 0)
            fx_score = max(-100.0, min(100.0, chg * 30))
            rows.append({'group': gname, 'code': code, 'name': name, 'price': round(p, dec),
                         'chg': round(chg, 3), 'usd_bear': usd_bear,
                         'src': q.get('src', ''),
                         'tag': ('美元承压' if usd_bear else '美元偏强') if (usd_bear is not None and abs(chg) > 0.05)
                                else ('—' if usd_bear is None else '基本持平'),
                         'main_force': main_force_of(fx_dir, fx_score),
                         'radar': radar_of('fx', fx_dir, fx_score, '', [])})
    return rows

# ---------------- 渲染 ----------------
def render(d):
    ROOT = os.path.dirname(__file__)
    tpl_path = os.path.join(ROOT, 'template.html')
    if not os.path.exists(tpl_path):
        return
    tpl = open(tpl_path, encoding='utf-8').read()
    html = tpl.replace('/*__DATA__*/', 'const DATA = ' + json.dumps(d, ensure_ascii=False) + ';')
    open(os.path.join(ROOT, '多空雷达-双模.html'), 'w', encoding='utf-8').write(html)

if __name__ == '__main__':
    build()