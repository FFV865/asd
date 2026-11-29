# -*- coding: utf-8 -*-
"""
双模式数据源。
FREE  （免费档）：公开 RSS / 公开行情页，0 配置 0 费用，随时可能被限流或改版。
PAID  （稳定档）：填了 API Key 才启用，走商业接口，稳定不断流。
上层只调 get_news() / get_quotes()，不关心当前是哪一档。
"""
import os, re, json, time, hashlib, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta

CST = timezone(timedelta(hours=8))
CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache')
os.makedirs(CACHE, exist_ok=True)

H = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36',
    'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
}

# ============ Key 读取：环境变量 或 config.json，都没有就是纯免费模式 ============
def _load_keys():
    cfg = {}
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'config.json')
    if os.path.exists(p):
        try:
            cfg = json.load(open(p, encoding='utf-8'))
        except Exception:
            cfg = {}
    def g(k):
        return (os.environ.get(k) or cfg.get(k) or '').strip()
    return {
        'juhe':      g('JUHE_KEY'),       # 聚合数据 财经新闻
        'itick':     g('ITICK_KEY'),      # iTick 外汇/贵金属/原油
        'tinyshare': g('TINYSHARE_KEY'),  # 天行数据 外汇
        'llm_key':   g('LLM_KEY'),        # 大模型（OpenAI 兼容）
        'llm_base':  g('LLM_BASE') or 'https://api.openai.com/v1',
        'llm_model': g('LLM_MODEL') or 'gpt-4o-mini',
    }

KEYS = _load_keys()

def mode():
    """当前生效档位：有哪些 Key 就开哪些能力，返回 dict 给前端显示徽标"""
    return {
        'news':  'PAID' if KEYS['juhe'] else 'FREE',
        'quote': 'PAID' if (KEYS['itick'] or KEYS['tinyshare']) else 'FREE',
        'llm':   'PAID' if KEYS['llm_key'] else 'FREE',
    }


def _get(url, timeout=18, referer=None, retries=1, raw=False):
    h = dict(H)
    if referer:
        h['Referer'] = referer
    last = None
    for _ in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=timeout, context=_ctx()) as r:
                b = r.read()
                if raw:
                    return b
                for enc in ('utf-8', 'gbk', 'gb18030'):
                    try:
                        return b.decode(enc)
                    except Exception:
                        continue
                return b.decode('utf-8', 'ignore')
        except Exception as e:
            last = e
            time.sleep(1.2)
    raise last


def _ctx():
    import ssl
    c = ssl.create_default_context()
    c.check_hostname = False
    c.verify_mode = ssl.CERT_NONE
    return c


def _strip(t):
    import html
    t = re.sub(r'<!\[CDATA\[(.*?)\]\]>', r'\1', t, flags=re.S)
    t = re.sub(r'<[^>]+>', '', t)
    return html.unescape(t).strip()


# ==================== 免费档：公开源（经实测可直连） ====================
# 注意：新浪/华尔街见闻/CNBC/Yahoo/Investing 等 RSS 在多数服务器出口会被 403，
# 只有下面这些官方站与政务接口稳定可直连，所以免费档以它们为主。
def _parse_rss(txt, limit=40):
    out = []
    items = re.findall(r'<item>(.*?)</item>', txt, re.S) or re.findall(r'<entry>(.*?)</entry>', txt, re.S)
    for it in items[:limit]:
        def one(tag):
            m = re.search(r'<%s[^>]*>(.*?)</%s>' % (tag, tag), it, re.S)
            return _strip(m.group(1)) if m else ''
        title = one('title')
        if not title:
            continue
        link = one('link')
        if not link:
            m = re.search(r'<link[^>]*href="([^"]+)"', it)
            link = m.group(1) if m else ''
        out.append({'title': title, 'link': link,
                    'summary': _strip(one('description') or one('summary'))[:400],
                    'pub': one('pubDate') or one('updated') or one('published')})
    return out


# 国内可直连的免费源（不需要境外网络）。逐个独立容错，挂掉不影响其它源。
FREE_RSS_CN = [
    ('中新网财经',   'https://www.chinanews.com.cn/rss/finance.xml',   'zh'),
    ('中新网产经',   'https://www.chinanews.com.cn/rss/cj.xml',        'zh'),
    ('新浪财经',     'https://rss.sina.com.cn/roll/finance/hot_roll.xml', 'zh'),
    ('新浪环球',     'https://rss.sina.com.cn/roll/hotroll_news.xml',  'zh'),
    ('凤凰财经',     'https://finance.ifeng.com/rss/index.shtml',      'zh'),
    ('和讯股票',     'https://rss.hexun.com/rss_stock.aspx',           'zh'),
    ('和讯宏观',     'https://rss.hexun.com/rss_macro.aspx',           'zh'),
    ('华尔街见闻',   'https://dedalus.wallstreetcn.com/open-api/rss/home', 'zh'),
]
# 境外官方源（需要能访问境外网络；不通会自动跳过，不影响国内源）
FREE_RSS = [
    ('美联储',       'https://www.federalreserve.gov/feeds/press_all.xml', 'en'),
    ('欧洲央行',      'https://www.ecb.europa.eu/rss/press.html',           'en'),
    ('美国能源署EIA', 'https://www.eia.gov/pressroom/pressreleases.xml',    'en'),
    ('OPEC公告',     'https://www.opec.org/opec_web/en/press_room_rss.xml', 'en'),
    ('美国财政部',    'https://home.treasury.gov/rss/press-releases.xml',   'en'),
    ('路透商业',      'https://feeds.reuters.com/reuters/businessNews',     'en'),
    ('CNBC市场',     'https://www.cnbc.com/id/100003114/device/rss/rss.html', 'en'),
    ('FXStreet',    'https://www.fxstreet.com/rss/news',                  'en'),
    ('OilPrice',    'https://oilprice.com/rss/main',                      'en'),
    ('Kitco黄金',    'https://www.kitco.com/rss/kitco-news.xml',           'en'),
]
CCTV_API = 'https://news.cctv.com/2019/07/gaiban/cmsdatainterface/page/'
CCTV_CH = [('央视要闻', 'news'), ('央视国际', 'world'), ('央视国内', 'china'), ('央视科技', 'tech')]

NOISE = (r'发射|卫星|神舟|航天|火箭|足球|篮球|奥运|演唱会|电影|电视剧|菜谱|旅游|景区|宠物|'
         r'熊猫|野生动|考古|墓葬|文物|书法|节气|养生|护肤|减肥|高考|中考|幼儿园|婚礼|寻人|走失')


MAX_AGE_H = 72.0     # 只研判 3 天内的新闻；官方源偶尔会翻出旧稿，不过滤会污染当日情绪

def _too_old(n):
    t = parse_time(n.get('pub'))
    if not t:
        return False                # 解析不出时间就保留，交给排序靠后处理
    if t.tzinfo is None:
        t = t.replace(tzinfo=CST)
    return (datetime.now(CST) - t).total_seconds() > MAX_AGE_H * 3600


def _fetch_one(src, per, out, errs):
    """抓单个 RSS 源，异常只记日志不抛出——一个源挂掉不能拖垮整轮采集"""
    name, url, lang = src
    try:
        items = _parse_rss(_get(url, timeout=15, retries=0), per)
        n = 0
        for it in items:
            if re.search(NOISE, it['title']):
                continue
            it['source'], it['lang'] = name, lang
            if _too_old(it):
                continue
            out.append(it)
            n += 1
        return name
    except Exception as e:
        errs.append(f'{name}:{type(e).__name__}')
        return None


def _news_free(per=16):
    """免费档：国内源 + 境外官方源并发抓取。
    返回 (新闻列表, 错误列表, 本轮成功源名列表)。国内源不通多半是网络环境，
    境外源不通多半是不在境内网络——两者互不影响。"""
    import threading
    out, errs, ok_src = [], [], []
    lock = threading.Lock()

    def run(src):
        got = _fetch_one(src, per, out, errs)
        with lock:
            if got:
                ok_src.append(got)

    threads = [threading.Thread(target=run, args=(s,), daemon=True)
               for s in (FREE_RSS_CN + FREE_RSS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=25)

    # 央视接口（独立格式，非 RSS）
    for name, ch in CCTV_CH:
        try:
            txt = _get(f'{CCTV_API}{ch}_1.jsonp', timeout=15, retries=0)
            cnt = 0
            for m in re.finditer(r'\{"brief":"(.*?)".*?"focus_date":"(.*?)".*?"id":"(.*?)".*?"title":"(.*?)","image2"', txt, re.S):
                brief, date, nid, title = m.groups()
                title = title.encode().decode('unicode_escape') if '\\u' in title else title
                brief = brief.encode().decode('unicode_escape') if '\\u' in brief else brief
                if re.search(NOISE, title):
                    continue
                out.append({'title': title,
                            'link': f'https://news.cctv.com/{date[:4]}/{date[5:7]}/{date[8:10]}/{nid}.shtml',
                            'summary': brief[:600], 'pub': date,
                            'source': name, 'lang': 'zh'})
                cnt += 1
            if cnt:
                ok_src.append(name)
        except Exception as e:
            errs.append(f'{name}:{type(e).__name__}')
    return out, errs, ok_src


# ==================== 付费档：新闻 API ====================
def _news_paid(per=25):
    """聚合数据 财经新闻 https://www.juhe.cn/docs/api/id/136"""
    out, errs = [], []
    try:
        u = ('http://apis.juhe.cn/fapig/finance_news/query'
             f'?key={KEYS["juhe"]}&dtype=json&page_size={per * 2}')
        d = json.loads(_get(u, timeout=20))
        lst = (d.get('result') or {}).get('data') or d.get('result') or []
        if isinstance(lst, dict):
            lst = lst.get('list', [])
        for it in lst:
            out.append({'title': it.get('title') or it.get('name') or '',
                        'link': it.get('url') or it.get('link') or '',
                        'summary': _strip(it.get('content') or it.get('desc') or '')[:400],
                        'pub': it.get('date') or it.get('time') or '',
                        'source': it.get('author_name') or '聚合财经', 'lang': 'zh'})
    except Exception as e:
        errs.append(f'聚合新闻:{type(e).__name__}')
    return out, errs


# ==================== 行情：公开页（免费） ====================
TENCENT = {'XAU': 'hf_XAU', 'XAG': 'hf_XAG', 'CL': 'hf_CL', 'OIL': 'hf_OIL',
           'EURUSD': 'hf_EUR', 'GBPUSD': 'hf_GBP', 'USDJPY': 'hf_JPY',
           'AUDUSD': 'hf_AUD', 'USDCHF': 'hf_CHF', 'USDCAD': 'hf_CAD', 'NZDUSD': 'hf_NZD'}


_FX_CACHE = {}


def _fx_day(days_ago=0):
    """公开汇率数据（jsdelivr 托管的 currency-api，每日更新）。
    免费、无需 Key、覆盖 16 币种；缺点是一天一更，做日内信号不够细。"""
    from datetime import date, timedelta
    if days_ago in _FX_CACHE:
        return _FX_CACHE[days_ago]
    d = (date.today() - timedelta(days=days_ago)).isoformat()
    url = ('https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@%s'
           '/v1/currencies/usd.json' % ('latest' if days_ago == 0 else d))
    j = json.loads(_get(url, timeout=18))
    u = j.get('usd') or {}
    _FX_CACHE[days_ago] = u
    return u


def _quotes_free():
    q, errs = {}, []
    # 1) 贵金属 / 原油：新浪外盘（免费，实时）
    try:
        SAFE = {'hf_XAU': ('XAU', '黄金'), 'hf_XAG': ('XAG', '白银'),
                'hf_CL': ('CL', '原油'), 'hf_OIL': ('OIL', '布伦特')}
        t = _get('https://hq.sinajs.cn/list=' + ','.join(SAFE), timeout=15,
                 referer='https://finance.sina.com.cn')
        for line in t.split(';'):
            m = re.search(r'hq_str_(\w+)="([^"]*)"', line)
            if not m:
                continue
            key, expect = SAFE.get(m.group(1), (None, None))
            body = m.group(2).split(',')
            if not key or len(body) < 9 or not body[0]:
                continue
            nm = body[13] if len(body) > 13 else ''
            if expect not in nm:          # 接口改名/串品种时宁可丢弃
                errs.append(f'{key}名称不符({nm[:10]})，已丢弃')
                continue
            try:
                price = float(body[0])
                idx = 7 if body[7] else 8  # 原油的昨结算在 [8]
                prev = float(body[idx]) or price
                q[key] = {'price': price, 'prev_close': prev,
                          'high': float(body[4] or price), 'low': float(body[5] or price),
                          'time': body[6], 'src': '新浪外盘'}
            except (ValueError, IndexError):
                continue
    except Exception as e:
        errs.append(f'新浪行情:{type(e).__name__}')
    # 金银隔日对比：公开汇率里的黄金是日频，用它对冲"昨收=当日开盘"导致涨跌偏小的问题
    try:
        g, gp = _fx_day(0).get('xau'), _fx_day(2).get('xau')
        if g and gp and 'XAU' in q:
            q['XAU']['prev_close'] = 1 / gp
    except Exception:
        pass
    # 2) 外汇 + 人民币 + 新兴市场：公开汇率（日频，取前一日算涨跌）
    try:
        cur, prev = _fx_day(0), _fx_day(2)   # latest 与 T-1 是同一天，故用 T-2 才有变化
        MAP = {'EURUSD': ('eur', 1), 'GBPUSD': ('gbp', 1), 'USDJPY': ('jpy', 0),
               'USDCHF': ('chf', 0), 'USDCAD': ('cad', 0), 'AUDUSD': ('aud', 1),
               'NZDUSD': ('nzd', 1), 'USDCNY': ('cny', 0), 'USDHKD': ('hkd', 0),
               'USDSGD': ('sgd', 0), 'USD KRW': ('krw', 0), 'USDINR': ('inr', 0),
               'USDZAR': ('zar', 0), 'USDTRY': ('try', 0), 'USDBRL': ('brl', 0),
               'USDMXN': ('mxn', 0)}
        for pair, (k, inv) in MAP.items():
            pair = pair.replace(' ', '')
            v, pv = cur.get(k), prev.get(k)
            if not v:
                continue
            p = (1 / v) if inv else v
            pp = (1 / pv) if (pv and inv) else pv
            q.setdefault(pair, {'price': p, 'prev_close': pp or p,
                                'high': max(p, pp or p), 'low': min(p, pp or p),
                                'time': cur.get('date', ''), 'src': '公开汇率(日频)'})
        g, gp = cur.get('xau'), prev.get('xau')
        if g:
            q.setdefault('XAU_DAILY', {'price': 1 / g, 'prev_close': 1 / (gp or g),
                                       'high': 1 / g, 'low': 1 / g, 'src': '公开汇率(日频)'})
    except Exception as e:
        errs.append(f'公开汇率:{type(e).__name__}')
    return q, errs


def get_daily_series():
    """免费档的近 5 日汇率序列，供前端画迷你走势"""
    out = {}
    for i in range(4, -1, -1):
        try:
            u = _fx_day(i)
        except Exception:
            continue
        for pair, (k, inv) in (('EURUSD', ('eur', 1)), ('USDJPY', ('jpy', 0)),
                               ('USDCNY', ('cny', 0)), ('GBPUSD', ('gbp', 1))):
            v = u.get(k)
            if v:
                out.setdefault(pair, []).append(round((1 / v) if inv else v, 4))
    return out


# ==================== 行情：付费 API ====================
def _quotes_paid():
    q, errs = {}, []
    if KEYS['itick']:
        try:
            sym = 'EUR/USD,GBP/USD,USD/JPY,AUD/USD,USD/CHF,USD/CAD,NZD/USD,XAU/USD,XAG/USD,WTI'
            u = ('https://api.itick.org/forex/tick?symbols=' + urllib.parse.quote(sym) +
                 '&isKline=false&klineType=&interval=1m')
            req = urllib.request.Request(u, headers={'token': KEYS['itick'], 'Accept': 'application/json'})
            with urllib.request.urlopen(req, timeout=20, context=_ctx()) as r:
                d = json.loads(r.read().decode())
            for it in (d.get('data') or []):
                s = (it.get('s') or '').replace('/', '')
                mp = {'EURUSD': 'EURUSD', 'GBPUSD': 'GBPUSD', 'USDJPY': 'USDJPY', 'AUDUSD': 'AUDUSD',
                      'USDCHF': 'USDCHF', 'USDCAD': 'USDCAD', 'NZDUSD': 'NZDUSD',
                      'XAUUSD': 'XAU', 'XAGUSD': 'XAG', 'WTI': 'CL'}
                k = mp.get(s)
                if k and it.get('price'):
                    p = float(it['price'])
                    q[k] = {'price': p, 'prev_close': float(it.get('close') or p),
                            'high': float(it.get('high') or p), 'low': float(it.get('low') or p)}
        except Exception as e:
            errs.append(f'iTick:{type(e).__name__}')
    if KEYS['tinyshare'] and 'EURUSD' not in q:
        try:
            u = f'https://api.tianapi.com/forex/index?key={KEYS["tinyshare"]}'
            d = json.loads(_get(u, timeout=20))
            for it in (d.get('newslist') or []):
                code = (it.get('code') or '').upper()
                if code in TENCENT and it.get('price'):
                    p = float(it['price'])
                    q[code] = {'price': p, 'prev_close': p, 'high': p, 'low': p}
        except Exception as e:
            errs.append(f'天行:{type(e).__name__}')
    return q, errs


# ==================== 大模型研判（付费档，可选） ====================
_last_llm_error = [None]  # 记录最近一次失败原因，供前端提示
LLM_PROMPT = """你是覆盖外汇、黄金、原油的宏观分析师。只依据给定新闻文本判断，禁止引入文本之外的信息或臆测。
每条新闻都要对【黄金XAU】【原油CL】【外汇FX】三者分别给出判断。
字段约定：
- direction: "利多" | "利空" | "中性"（无明确方向必须填"中性"）
- score: -100~100 的整数，利多为正、利空为负；单条新闻绝对值不要超过 60
- drivers: 最多 2 个驱动因子短语（如"避险溢价""降息预期"）
- chain: 传导链一句话，不超过 30 字
- reverse_risk: 这条判断可能失效的原因，一句话，不超过 30 字
- confidence: 0~1 的小数，文本信息不足时给低分

外汇FX 指美元整体强弱：美元走弱=利多，美元走强=利空。
标"中性"时 score 必须为 0。不要推测，不要补充背景。

返回 JSON，最外层用新闻编号 "1","2","3"... 作键，每个值内固定含 gold/oil/fx 三组：
{"1":{"gold":{"direction":"利多","score":35,"drivers":["避险溢价"],"chain":"地缘冲突升温→避险资金流入黄金","reverse_risk":"若迅速停火溢价回吐","confidence":0.72},
      "oil":{"direction":"中性","score":0,"drivers":[],"chain":"","reverse_risk":"","confidence":0.5},
      "fx":{"direction":"利空","score":-20,"drivers":["美元避险"],"chain":"避险需求推升美元","reverse_risk":"风险缓和后回落","confidence":0.6}},
 "2":{...}}
"""


def _clean_one(v):
    """校验并规整单条模型的三品种返回；结构不对就返回 None，让上层用规则引擎兜底"""
    if not isinstance(v, dict):
        return None
    out = {}
    for k in ('gold', 'oil', 'fx'):
        d = v.get(k) or {}
        if not isinstance(d, dict):
            d = {}
        dirn = d.get('direction')
        dirn = dirn if dirn in ('利多', '利空', '中性') else '中性'
        try:
            sc = float(d.get('score') or 0)
        except (TypeError, ValueError):
            sc = 0.0
        sc = max(-100.0, min(100.0, sc))
        if dirn == '中性':
            sc = 0.0
        drv = d.get('drivers') or []
        if not isinstance(drv, list):
            drv = []
        drv = [str(x)[:24] for x in drv if str(x).strip()][:2]
        try:
            conf = float(d.get('confidence') or 0.5)
        except (TypeError, ValueError):
            conf = 0.5
        out[k] = {
            'direction': dirn, 'score': sc, 'drivers': drv,
            'chain': str(d.get('chain') or '')[:60],
            'reverse_risk': str(d.get('reverse_risk') or '')[:60],
            'confidence': max(0.0, min(1.0, conf)),
        }
    whole = v.get('confidence')
    try:
        out['confidence'] = max(0.0, min(1.0, float(whole))) if whole is not None else             sum(out[k]['confidence'] for k in ('gold', 'oil', 'fx')) / 3
    except (TypeError, ValueError):
        out['confidence'] = 0.5
    return out


def llm_judge_batch(items):
    """items: [{'id','title','summary'}] → {'id': {...}}。
    网络错、Key 错、返回不合法 JSON 都返回 {}，上层自动降级到规则引擎，绝不让整轮采集失败。"""
    if not KEYS['llm_key'] or not items:
        return {}
    blocks = []
    for i, it in enumerate(items, 1):
        blocks.append(f'[{i}] 标题：{it["title"]}\n正文：{(it.get("summary") or "")[:1200]}')
    payload = {
        'model': KEYS['llm_model'],
        'temperature': 0.1,
        'messages': [{'role': 'system', 'content': LLM_PROMPT},
                     {'role': 'user', 'content': '\n\n'.join(blocks)}],
    }
    # 只有确认支持 response_format 的端点才加，避免第三方兼容网关直接 400
    if 'openai.com' in KEYS['llm_base'] or 'dashscope' in KEYS['llm_base'] or 'moonshot' in KEYS['llm_base']:
        payload['response_format'] = {'type': 'json_object'}
    body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    try:
        req = urllib.request.Request(KEYS['llm_base'].rstrip('/') + '/chat/completions',
                                     data=body, method='POST',
                                     headers={'Authorization': 'Bearer ' + KEYS['llm_key'],
                                              'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=90, context=_ctx()) as r:
            d = json.loads(r.read().decode())
        txt = d['choices'][0]['message']['content']
        m = re.search(r'\{.*\}', txt, re.S)      # 容忍模型包裹 ```json 或前后废话
        if not m:
            return {}
        arr = json.loads(m.group(0))
        if not isinstance(arr, dict):
            return {}
    except Exception as e:
        _last_llm_error[0] = f'{type(e).__name__}'
        return {}

    out = {}
    for it in items:                                # 按编号逐条取
        c = _clean_one(arr.get(str(it['id'])))
        if c:
            out[it['id']] = c
    # 模型若只返回一组总判（忘了按编号），且只有一条新闻时才套用，避免张冠李戴
    if not out and len(items) == 1:
        c = _clean_one(arr)
        if c:
            out[items[0]['id']] = c
    return out


# ==================== 对外统一入口 ====================
def get_news(per=16):
    """返回 (新闻列表, 错误列表, 来源标签)。标签里带上本轮成功的源名，方便排查断流。"""
    src = mode()['news']
    if src == 'PAID':
        n, e = _news_paid(per)
        if len(n) >= 8:
            return n, e, src
        free, e2, ok = _news_free(per)
        return n + free, e + e2, 'PAID+FREE兜底'
    n, e, ok = _news_free(per)
    return n, e, ('FREE:' + '/'.join(ok[:6])) if ok else 'FREE:全部失败' 


def get_quotes():
    src = mode()['quote']
    if src == 'PAID':
        q, e = _quotes_paid()
        if len(q) >= 5:
            return q, e, src
        fq, e2 = _quotes_free()
        fq.update(q)
        return fq, e + e2, 'PAID+FREE兜底'
    q, e = _quotes_free()
    return q, e, src


def config_status():
    """给前端设置面板显示：哪些能力已升级、缺哪个 Key"""
    m = mode()
    tips = []
    if not KEYS['juhe']:
        tips.append('新闻：免费公开源（中新/新浪/凤凰/和讯/华尔街见闻/央视 + 美联储/欧央行/EIA 等官方源）→ 填 JUHE_KEY 升级商业 7×24 快讯，更稳更全')
    if not (KEYS['itick'] or KEYS['tinyshare']):
        tips.append('行情：免费公开页（低频）→ 填 ITICK_KEY 升级实时源')
    if not KEYS['llm_key']:
        tips.append('研判：本地规则引擎（0 成本）→ 填 LLM_KEY 升级 AI 语义研判')
    return {'mode': m, 'tips': tips, 'keys_present': {k: bool(v) for k, v in KEYS.items() if k != 'llm_base'}}


def parse_time(s):
    """把各源的时间字符串统一成带 CST 时区的 datetime"""
    if not s:
        return None
    s = s.strip()
    fmts = ['%a, %d %b %Y %H:%M:%S %z', '%a, %d %b %Y %H:%M:%S %Z',
            '%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S%z', '%Y/%m/%d %H:%M:%S',
            '%Y-%m-%dT%H:%M:%SZ', '%Y-%m-%d',
            '%Y年%m月%d日 %H:%M', '%Y年%m月%d日',       # 日本央行等日文源
            '%d.%m.%Y %H:%M', '%d/%m/%Y %H:%M']         # 欧洲部分源
    for f in fmts:
        try:
            d = datetime.strptime(s, f)
            return d if d.tzinfo else d.replace(tzinfo=CST)
        except ValueError:
            continue
    m = re.search(r'(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})', s)
    if m:
        return datetime(*map(int, m.groups()), tzinfo=CST)
    return None
