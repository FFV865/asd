# -*- coding: utf-8 -*-
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sources as S

print('=== 1. sources 有哪些属性 ===')
print([x for x in dir(S) if not x.startswith('_')])

print('\n=== 2. KEYS 是否存在 ===')
print('has KEYS:', hasattr(S, 'KEYS'))
if hasattr(S, 'KEYS'):
    print('KEYS =', {k: ('***' if 'key' in k.lower() else v) for k, v in S.KEYS.items()})

print('\n=== 3. get_quotes 返回的 key ===')
try:
    q, e, src = S.get_quotes()
    print('src =', src, '| errs =', e)
    print('共', len(q), '个，key 列表：')
    print(list(q.keys()))
    print('\n前 3 个样本：')
    for k, v in list(q.items())[:3]:
        print(' ', k, '->', v)
except Exception as ex:
    print('get_quotes 报错:', repr(ex))

print('\n=== 4. data.json 现状 ===')
p = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data.json')
if os.path.exists(p):
    d = json.load(open(p, encoding='utf-8'))
    print('news 条数 =', len(d.get('news') or []))
    print('fx   条数 =', len(d.get('fx') or []))
    print('spot 条数 =', len(d.get('spot') or []))
    print('agg.gold =', json.dumps((d.get('agg') or {}).get('gold'), ensure_ascii=False))
    print('stats =', d.get('stats'))
else:
    print('data.json 不存在，先跑 python app.py')
