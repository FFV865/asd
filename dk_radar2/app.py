# -*- coding: utf-8 -*-
import time
import re
import os
import json
from datetime import datetime, timezone, timedelta

# 真实数据源：sources.py 里是模块级函数，直接当 S 用
import sources as S

try:
    import engine
except Exception as _e:
    engine = None
    print('engine 导入失败:', _e)

BATCH = 10
CST = timezone(timedelta(hours=8))


def _log(*args):
    print(time.strftime('%H:%M:%S'), *args)


# ---------------- 异动雷达：主力偏向 / 等级 / 资金炸弹 / 多空占比 ----------------
def main_force_of(dd, sc):
    """主力偏向：方向 + 强度 → 资金动向标签"""
    try:
        dd = int(dd)
    except Exception:
        dd = 0
    try:
        a = abs(float(sc or 0))
    except Exception:
        a = 0.0
    if dd > 0:
        if a >= 65:
            return '主力强多'
        if a >= 32:
            return '主力偏多'
        return '主力小幅流入'
    if dd < 0:
        if a >= 65:
            return '主力强空'
        if a >= 32:
            return '主力偏空'
        return '主力小幅流出'
    return '主力观望'


def radar_of(kind, dd, sc, strength, drivers):
    """异动雷达：S/A/普通 等级 + 资金炸弹 + 多空占比"""
    try:
        sc = float(sc or 0)
    except Exception:
        sc = 0.0
    sc = max(-100.0, min(100.0, sc))
    a = abs(sc)
    level = 'S' if a >= 65 else ('A' if a >= 32 else '普通')
    bomb = a >= 80
    long_pct = round(max(0.0, min(100.0, 50 + sc / 2)), 1)
    short_pct = round(100 - long_pct, 1)
    if not strength:
        strength = '强' if a >= 65 else ('中' if a >= 32 else '弱')
    if not isinstance(drivers, list):
        drivers = []
    return {
        'level': level,
        'bomb': bomb,
        'long_pct': long_pct,
        'short_pct': short_pct,
        'strength': strength,
        'drivers': drivers[:4],
        'text': f'{level}级异动 · 多{long_pct}% / 空{short_pct}%' + (' · 资金炸弹' if bomb else ''),
    }


def _norm_side(v, kind=''):
    """把任意来源（AI / 规则引擎 / 空）的单品种结果规范化成前端完整结构"""
    if not isinstance(v, dict):
        v = {}
    dd = v.get('dir')
    if dd is None:
        dirn = v.get('direction') or v.get('label') or '中性'
        dd = 1 if dirn == '利多' else (-1 if dirn == '利空' else 0)
    try:
        dd = int(dd)
    except Exception:
        dd = 0
    dd = 1 if dd > 0 else (-1 if dd < 0 else 0)
    try:
        sc = float(v.get('score') or 0)
    except Exception:
        sc = 0.0
    if dd == 0:
        sc = 0.0
    sc = max(-100.0, min(100.0, sc))
    a = abs(sc)
    strength = v.get('strength') or ('强' if a >= 65 else ('中' if a >= 32 else '弱'))
    label = v.get('label') or ('利多' if dd > 0 else ('利空' if dd < 0 else '中性'))
    drivers = v.get('drivers') or []
    if not isinstance(drivers, list):
        drivers = []
    return {
        'dir': dd,
        'score': sc,
        'strength': strength,
        'label': label,
        'drivers': drivers,
        'chain': v.get('chain') or '',
        'reverse_risk': v.get('reverse_risk') or '',
        'main_force': v.get('main_force') or main_force_of(dd, sc),
        'radar': v.get('radar') or radar_of(kind, dd, sc, strength, drivers),
    }


# ---------------- 研判：AI 优先，失败回落规则引擎 ----------------
def judge_all(picks):
    use_llm = bool(S.KEYS.get('llm_key'))
    results, ai_done = {}, set()

    if use_llm:
        _log(f'AI 研判开启（{S.KEYS.get("llm_model")}），分 {(len(picks) + BATCH - 1) // BATCH} 批…')
        for i in range(0, len(picks), BATCH):
            chunk = picks[i:i + BATCH]
            try:
                got = S.llm_judge_batch([
                    {'id': str(j), 'title': n['title'], 'summary': n.get('summary') or ''}
                    for j, n in enumerate(chunk)
                ])
            except Exception as e:
                _log(f'AI 批次异常: {e}')
                got = {}
            for j, n in enumerate(chunk):
                v = got.get(str(j))
                if not v:
                    continue
                try:
                    g, o, f = v.get('gold', {}), v.get('oil', {}), v.get('fx', {})
                    results[id(n)] = {
                        'gold': _norm_side(g, 'gold'),
                        'oil': _norm_side(o, 'oil'),
                        'fx': _norm_side(f, 'fx'),
                        'confidence': float(v.get('confidence') or 0.7),
                        'hits': (g.get('drivers') or [])[:4],
                        'engine': 'AI',
                    }
                    ai_done.add(id(n))
                except Exception as e:
                    _log(f'AI 结果解析报错: {e}')
        _log(f'  AI 成功 {len(ai_done)}/{len(picks)} 条')

    fb = 0
    for n in picks:
        if id(n) in ai_done:
            continue
        raw = {}
        if engine is not None:
            try:
                raw = engine.judge_text(n['title'], n.get('summary') or '') or {}
            except Exception as e:
                _log(f'规则引擎异常: {e}')
                raw = {}
        j = {k: _norm_side(raw.get(k), k) for k in ('gold', 'oil', 'fx')}
        j['confidence'] = float(raw.get('confidence') or 0.5)
        j['hits'] = (j['gold'].get('drivers') or [])[:4]
        j['engine'] = '规则'
        results[id(n)] = j
        fb += 1
    if use_llm and fb:
        _log(f'  {fb} 条 AI 未返回，已用规则引擎兜底')
    return results


# ---------------- 主流程 ----------------
def build():
    t0 = time.time()
    st = S.config_status()
    _log('档位:', json.dumps(st.get('mode', {}), ensure_ascii=False))

    quotes, e1, qsrc = S.get_quotes()
    news, e2, nsrc = S.get_news(22)
    _log(f'采集 行情[{qsrc}]{len(quotes)}个 新闻[{nsrc}]{len(news)}条 {time.time() - t0:.1f}s')
    errs = list(e1) + list(e2)

    seen, uniq = set(), []
    for n in news:
        k = re.sub(r'\s+', '', n.get('title') or '')[:30]
        if not k or k in seen:
            continue
        seen.add(k)
        uniq.append(n)
    news = uniq

    picks = news
    _log(f'入选 {len(picks)} 条，抓正文（8 并发）…')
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

    # 聚合：按平均分给出三品种整体倾向
    agg = {}
    for k in ('gold', 'oil', 'fx'):
        scores = [j[k]['score'] for j in js]
        avg = (sum(scores) / len(scores)) if scores else 0.0
        avg = max(-100.0, min(100.0, avg))
        agg[k] = {
            'label': '利多' if avg >= 15 else ('利空' if avg <= -15 else '中性'),
            'score': round(avg, 1),
            'n': sum(1 for j in js if j[k]['dir'] != 0),
        }

    cards = []
    for n in picks:
        j = jmap.get(id(n))
        if not j:
            continue
        t = S.parse_time(n.get('pub'))
        cards.append({
            'title': n.get('title', ''),
            'source': n.get('source', ''),
            'lang': n.get('lang', 'zh'),
            'link': n.get('link', ''),
            'time': t.astimezone(CST).strftime('%m-%d %H:%M') if t else '',
            'summary': (n.get('summary') or '')[:300],
            'gold': j['gold'],
            'oil': j['oil'],
            'fx': j['fx'],
            'confidence': j.get('confidence', 0.5),
            'hits': j.get('hits', [])[:6],
            'engine': j.get('engine', '规则'),
        })

    fx_rows = build_fx_table(quotes)

    data = {
        'updated': datetime.now(CST).strftime('%Y-%m-%d %H:%M:%S'),
        'mode': st.get('mode', {}),
        'source': {'news': nsrc, 'quote': qsrc},
        'keys': st.get('keys_present', {}),
        'tips': st.get('tips', []),
        'errors': errs[:8],
        'stats': {
            'quotes': len(quotes),
            'news': len(news),
            'picked': len(picks),
            'judged': len(js),
        },
        'agg': agg,
        'news': cards,
        'fx': fx_rows,
        'series': S.get_daily_series() if qsrc == 'FREE' else {},
        'quotes': {k: v for k, v in quotes.items()},
    }
    out = os.path.join(os.path.dirname(__file__), 'data.json')
    json.dump(data, open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    render(data)
    _log(f'完成 {time.time() - t0:.1f}s -> data.json / 多空雷达-双模.html')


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
            p = q['price']
            pc = q.get('prev_close') or q['price']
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
            rows.append({
                'group': gname,
                'code': code,
                'name': name,
                'price': round(p, dec),
                'chg': round(chg, 3),
                'usd_bear': usd_bear,
                'src': q.get('src', ''),
                'tag': ('美元承压' if usd_bear else '美元偏强') if (usd_bear is not None and abs(chg) > 0.05) else ('—' if usd_bear is None else '基本持平'),
                'main_force': main_force_of(fx_dir, fx_score),
                'radar': radar_of('fx', fx_dir, fx_score, '', []),
            })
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