# -*- coding: utf-8 -*-
"""正文抓取：定位正文容器后取 <p>，避免推荐位/导航污染关键词。"""
import re, html
from sources import _get, _strip


def _strip(t):
    t = re.sub(r'<!\[CDATA\[(.*?)\]\]>', r'\1', t, flags=re.S)
    t = re.sub(r'<[^>]+>', '', t)
    return html.unescape(t).strip()


def _parse_rss(txt, limit=40):
    items = []
    for m in re.finditer(r'<item>(.*?)</item>', txt, re.S):
        b = m.group(1)
        ti = re.search(r'<title>(.*?)</title>', b, re.S)
        li = re.search(r'<link>(.*?)</link>', b, re.S)
        de = re.search(r'<description>(.*?)</description>', b, re.S)
        dt = re.search(r'<pubDate>(.*?)</pubDate>', b, re.S)
        if not ti:
            continue
        items.append({
            'title': _strip(ti.group(1))[:200],
            'link': _strip(li.group(1)) if li else '',
            'summary': _strip(de.group(1))[:600] if de else '',
            'pub': _strip(dt.group(1)) if dt else '',
        })
        if len(items) >= limit:
            break
    return items


RSS = [
    ('美联储', 'https://www.federalreserve.gov/feeds/press_all.xml', 'en'),
    ('欧洲央行', 'https://www.ecb.europa.eu/rss/press.html', 'en'),
    ('美国能源署EIA', 'https://www.eia.gov/pressroom/pressreleases.xml', 'en'),
    ('中新网财经', 'https://www.chinanews.com.cn/rss/finance.xml', 'zh'),
]
CCTV_API = 'https://news.cctv.com/2019/07/gaiban/cmsdatainterface/page/'
CCTV_CH = [('央视要闻', 'news'), ('央视国际', 'world'), ('央视国内', 'china'), ('央视科技', 'tech')]


NOISE = (r'发射|卫星|神舟|航天|火箭|足球|篮球|奥运|演唱会|电影|电视剧|recipe|菜谱|旅游|景区|宠物|'
         r'熊猫|野生动|考古|墓葬|文物|书法|节气|养生|护肤|减肥|高考|中考|幼儿园|婚礼|寻人|走失|火灾|车祸')
def fetch_news(limit_per=25):
    out, errs = [], []
    for name, url, lang in RSS:
        try:
            for it in _parse_rss(_get(url, timeout=20), limit_per):
                if re.search(NOISE, it['title']):
                    continue
                it['source'], it['lang'] = name, lang
                out.append(it)
        except Exception as e:
            errs.append(f'{name}: {type(e).__name__}')
    for name, ch in CCTV_CH:
        try:
            txt = _get(f'{CCTV_API}{ch}_1.jsonp', timeout=18)
            for m in re.finditer(r'\{"brief":"(.*?)".*?"focus_date":"(.*?)".*?"id":"(.*?)".*?"title":"(.*?)","image2"', txt, re.S):
                brief, date, nid, title = m.groups()
                if re.search(NOISE, title):
                    continue
                out.append({
                    'title': title.encode().decode('unicode_escape') if '\\u' in title else title,
                    'link': f'https://news.cctv.com/2026/11/27/{nid}.shtml',
                    'summary': (brief.encode().decode('unicode_escape') if '\\u' in brief else brief)[:600],
                    'pub': date, 'source': name, 'lang': 'zh',
                })
                if len([x for x in out if x['source'] == name]) >= limit_per:
                    break
        except Exception as e:
            errs.append(f'{name}: {type(e).__name__}')
    return out, errs


def fetch_article(url, timeout=15, maxlen=3000, title_hint=''):
    """抓正文。策略：先定位正文容器，再取其中 <p>；容器定位失败才退回整页 <p>。
    很多站点整页 <p> 里混着导航/推荐位，直接全取会引入无关关键词造成误判。"""
    try:
        t = _get(url, timeout=timeout, retries=0)
    except Exception:
        return ''
    t = re.sub(r'<script.*?</script>|<style.*?</style>|<nav.*?</nav>|<noscript.*?</noscript>', '', t, flags=re.S)
    CONTAINERS = [
        r'<div[^>]*id="content_area"[^>]*>(.*?)</div>\s*(?:<div|</main>)',
        r'<article[^>]*>(.*?)</article>',
        r'<div[^>]*class="[^"]*(?:article[_-]?content|post[_-]?content|entry[_-]?content|content[_-]?body|story[_-]?body|text_area|art_body)[^"]*"[^>]*>(.*?)</div>\s*(?:<div|</main>)',
        r'<main[^>]*>(.*?)</main>',
    ]
    scope = None
    for pat in CONTAINERS:
        m = re.search(pat, t, re.S | re.I)
        if m and len(m.group(1)) > 200:
            scope = m.group(1)
            break
    if scope is None:
        scope = t
    ps = [_strip(p) for p in re.findall(r'<p[^>]*>(.*?)</p>', scope, re.S)]
    ps = [re.sub(r'\s+', ' ', p).strip() for p in ps]
    ps = [p for p in ps if len(p) > 30 and not re.match(r'^(Share|Print|Skip to|Sign up|Subscribe)', p, re.I)]
    # 中文按 2 字词切会命中太多常见词（"市场""中国"），导致第一段就被误判为正文开头。
    # 改为：中文取 3 字以上片段，且要求一段里命中 >=2 个不同词才算正文起点。
    raw = re.findall(r'[\u4e00-\u9fa5]{3,}|[A-Za-z]{5,}', title_hint or '')
    toks = [t for t in raw if t not in ('中国', '市场', '公司', '进行', '已经', '可以', '这个')]
    STOP = {'中国', '市场', '公司', '进行', '已经', '可以', '这个', '我们', '他们', '表示', '认为'}
    core = [t for t in toks if t not in STOP]
    picked, started = [], False
    for idx, p in enumerate(ps):
        low = p.lower()
        hit = sum(1 for k in core if k.lower() in low)
        if not started:
            # 起点判定：命中 2 个以上标题词，或命中 1 个长词（>=5字/>=8字母）
            strong = any(len(k) >= 5 and k.lower() in low for k in core)
            if hit >= 2 or (strong and hit >= 1):
                started = True
            elif len(ps) > 3 and idx > 3:
                break                      # 前几段都对不上，说明这页没有对应正文，别硬凑
        if started:
            picked.append(p)
            if sum(len(x) for x in picked) > maxlen:
                break
        elif picked:
            break
    if not picked:
        return ''                          # 宁可没正文，也不要抓到整页推荐位污染研判
    return re.sub(r'\s+', ' ', ' '.join(picked))[:maxlen]


