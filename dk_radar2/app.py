import time
import re

class _S:
    KEYS = {'llm_key': ''}
    def config_status(self):
        return {'ok': True}
    def llm_judge_patch(self, *args, **kwargs):
        return None

S = _S()

# ---------------- 研判：AI 优先，失败回落规则引擎 ----------------
def judge_all(picks):
    use_llm = bool(S.KEYS['llm_key'])
    results, ai_done = {}, set()
    if use_llm:
        _log(f'AI 研判开启（{S.KEYS["llm_model"]}），分 { (len(picks)+BATCH-1)//BATCH } 批…')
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
                        # 方向符号与强度分离：中性一律 0 分，避免"中性但给30分"污染聚合
                        sc = float(d.get('score') or 0) if dd else 0.0
                        sc = max(-100.0, min(100.0, sc))
                        a_ = abs(sc)
                        strength = '强' if a_ >= 65 else ('中' if a_ >= 32 else '弱')
                        drivers = d.get('drivers') or []
                        return {
                            'dir': dd,
                            'score': sc,
                            # 保留细粒度强度，前端能区分 40 分和 70 分
                            'strength': strength,
                            'label': dirn,
                            'drivers': drivers,
                            'chain': d.get('chain') or '',
                            'reverse_risk': d.get('reverse_risk') or '',
                            # 新增：主力偏向 + 异动雷达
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
    # 未覆盖的（未开 AI / AI 失败）走本地规则引擎
    fb = 0
    for n in picks:
        if id(n) in ai_done:
            continue
        j = engine.judge_text(n['title'], n.get('summary') or '')
        j['engine'] = '规则'
        # 规则结果补齐主力偏向 / 雷达字段，保持与 AI 分支结构一致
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

    # 全库按标题去重
    seen, uniq = set(), []
    for n in news:
        k = re.sub(r'\s+', '', n['title'])[:30]
        if k in seen:
            continue
        seen.add(k)
        uniq.append(n)
    news = uniq

    picks = pick_articles(news)
    _log(f'入选 {len(picks)} 条，抓正文（8 并发）…')
    from concurrent.futures import ThreadPoolExecutor
    def _one(n):
        try:
            return id(n), _fetch_article_cached(n.get('link'), n['title'])
        except Exception:
            return id(n), ''
    bodies = {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        for i, (k, b) in enumerate(ex.map(_one, picks), 1):
            bodies[k] = b
            if i % 15 == 0:
                _log(f'  正文 {i}/{len(picks)}')
    for n in picks:
        b = bodies.get(id(n))
        if b:
            n['summary'] = ((n.get('summary') or '') + ' ' + b)[:2500]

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

    agg = engine.aggregate(js, ctx_quotes=quotes)

    # 新闻卡片
    cards = []
    for n in picks:
        j = jmap.get(id(n))
        if not j:
            continue
        t = S.parse_time(n.get('pub'))
        cards.append({
            'title': n['title'], 'source': n['source'], 'lang': n.get('lang', 'zh'),
            'link': n.get('link', ''),
            'time': t.astimezone(CST).strftime('%m-%d %H:%M') if t else '',
            'summary': (n.get('summary') or '')[:300],
            'gold': j['gold'], 'oil': j['oil'], 'fx': j['fx'],
            'confidence': j.get('confidence', 0.5),
            'hits': j.get('hits', [])[:6], 'engine': j.get('engine', '规则'),
        })
    def _fresh(c):          # 48 小时内的新闻算新鲜
        try:
            t = datetime.strptime(c['time'], '%m-%d %H:%M').replace(year=datetime.now(CST).year, tzinfo=CST)
            return (datetime.now(CST) - t).total_seconds() <= 172800
        except Exception:
            return True
    def _rank(c):
        return (not _fresh(c), c['time'][:5], -(abs(c['gold']['score']) + abs(c['oil']['score']) + abs(c['fx']['score'])))
    cards.sort(key=_rank)
    #                       新→旧        时间倒序        同时间按三品种影响强度

    # 外汇表格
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
    out = os.path.join(ROOT, 'data.json')
    json.dump(data, open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    render(data)
    _log(f'完成 {time.time()-t0:.1f}s -> data.json / 多空雷达-双模.html')
    for k in ('gold', 'oil', 'fx'):
        a = agg[k]
        _log(f"  {k:5s} {a['label']}{a.get('level','')} 分{a['score']} n={a['n']} "
             f"多{a.get('bull',0):.1f}/空{a.get('bear',0):.1f}")
    return data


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
            # 只有美元直盘能判断美元强弱；交叉盘（如EURGBP）不含美元，不乱贴标签
            if code in aim:
                usd_bear = chg > 0
            elif code.startswith('USD'):
                usd_bear = chg < 0
            else:
                usd_bear = None
            if abs(chg) > 15:      # 日频汇率单日不可能±15%，说明源数据串了品种
                continue
            # 新增：外汇行的主力偏向与简易雷达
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
    tpl = open(os.path.join(ROOT, 'template.html'), encoding='utf-8').read()
    html = tpl.replace('/*__DATA__*/', 'const DATA = ' + json.dumps(d, ensure_ascii=False) + ';')
    open(os.path.join(ROOT, '多空雷达-双模.html'), 'w', encoding='utf-8').write(html)


if __name__ == '__main__':
    build()
