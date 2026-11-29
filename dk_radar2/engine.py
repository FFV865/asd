# -*- coding: utf-8 -*-
"""
多空雷达 · 研判引擎（规则版，零成本可跑）

设计原则（这决定了它的能力边界，务必读）：
1. 这是「可解释的关键词+传导链规则引擎」，不是大模型。它判断的是
   "这条新闻命中了哪条已知的宏观传导链"，而不是真正理解语义。
   优点是每条结论都能追溯到具体命中词和方向，不黑箱、不幻觉、零费用。
2. 反向条款（"不及预期""否认""暂停""低于"等）会翻转或削弱方向，
   这是规则引擎最容易出错的地方，已单独处理但仍有漏判。
3. 每条结论都带 confidence。低置信度的条目应当只作提示，不作决策依据。
4. 想显著提升准确率：把 judge() 换成大模型调用即可，输入输出结构不用改
   （见 llm_judge 的签名约定）。
"""
import re
from datetime import datetime, timezone, timedelta

CST = timezone(timedelta(hours=8))

# ---------------- 传导链知识库 ----------------
# dir: 1=利多该品种, -1=利空; w: 基础权重 0~1
CHAIN = {
    # ===== 黄金 =====
    'gold': {
        'label': '黄金',
        'rules': [
            (r'维持.{0,6}(宽松|低利率|按兵不动|不变)|继续宽松|超宽松', -1, 0.75, '宽松延续=利空',
             '宽松已被计价、无新增刺激 → 边际利好出尽 → 金价承压'),
            (r'降息|减息|利率下调|下调利率|量化宽松|\bQE\b|扩表|降准', 1, 0.85, '实际利率下行',
             '利率↓ → 持有黄金的机会成本↓ → 金价↑'),
            (r'加息|升息|利率上调|上调利率|缩表', -1, 0.80, '实际利率上行',
             '利率↑ → 黄金机会成本↑ → 金价↓'),
            (r'维持利率不变|按兵不动|暂停降息', -1, 0.60, '降息落空',
             '降息预期未兑现 → 实际利率维持高位 → 金价承压'),
            (r'通胀(?:率)?(?:升|高|上涨|超预期|反弹)|CPI.*(?:超预期|高于|上涨)|(?:物价|食品价格).{0,6}(?:大涨|飙升|创新高)|滞胀', 1, 0.70, '通胀对冲需求',
             '通胀↑ → 法币购买力担忧 → 黄金抗通胀买盘↑'),
            (r'通胀(?:率)?(?:降|回落|降温|低于预期)|CPI.*(?:低于预期|回落|降温)', -1, 0.60, '通胀降温',
             '通胀↓ → 抗通胀需求减弱 → 金价承压'),
            (r'非农.*(?:不及预期|低于预期|减少|走弱)|失业率上升|就业.*(?:降温|疲软|下滑)|初请.*增加', 1, 0.75, '就业转弱→降息预期',
             '就业弱 → 美联储降息预期升温 → 金价↑'),
            (r'非农.*(?:超预期|强劲|大增)|失业率下降|就业.*(?:强劲|火热|超预期)', -1, 0.70, '就业强劲→降息推迟',
             '就业强 → 降息预期降温 → 金价↓'),
            (r'(?:美国|俄罗斯|乌克兰|伊朗|以色列|中东|海湾|红海|朝鲜|台海).{0,16}(?:冲突|战争|交战|空袭|导弹袭击|入侵|军事打击|炮击)|(?:欧盟|美国|英国).{0,10}(?:对俄|对伊朗).{0,8}制裁|核武|核试验|恐袭', 1, 0.80, '避险溢价',
             '风险事件 → 避险资金流入黄金 → 金价↑'),
            (r'停火|和谈|和平协议|撤军|谈判进展|解除制裁|和平条约', -1, 0.70, '避险退潮',
             '风险缓和 → 避险溢价的回吐 → 金价↓'),
            (r'央行.*(?:增持|买入|购金)|黄金储备.*(?:增加|上升)|连续.*月增持', 1, 0.85, '央行购金',
             '央行买盘 → 实物需求刚性增加 → 金价中长期支撑'),
            (r'央行.*(?:减持|卖出)|黄金储备.*(?:减少|下降)', -1, 0.80, '央行抛售',
             '央行卖盘 → 供给增加 → 金价承压'),
            (r'美元指数.*(?:涨|升|走强|上涨)|美元走强|美元攀升', -1, 0.75, '美元反向',
             '美元↑ → 以美元计价的黄金对非美买家变贵 → 金价↓'),
            (r'美元指数.*(?:跌|降|走弱|下跌)|美元走弱|美元下滑', 1, 0.75, '美元反向',
             '美元↓ → 黄金计价优势 → 金价↑'),
            (r'比特币.*(?:新高|大涨)|风险偏好.*(?:回升|升温)|股市.*(?:创新高|大涨)', -1, 0.35, '风险偏好分流',
             '风险资产走强 → 资金离开避险资产 → 金价轻度承压'),
            (r'黄金.*(?:新高|创纪录|突破|大涨)|金价.*(?:上涨|攀升)', 1, 0.45, '动量跟随',
             '突破关键位 → 趋势资金与止损盘助推 → 短期动量延续'),
            (r'黄金.*(?:大跌|暴跌|下挫)|金价.*(?:下跌|回落)', -1, 0.45, '动量跟随',
             '破位 → 多头止损与获利了结 → 短期动量延续'),
        ],
    },
    # ===== 原油 =====
    'oil': {
        'label': '原油',
        'rules': [
            (r'OPEC\+?.*(?:减产|延长减产|削减产量)|减产协议|供应收缩', 1, 0.90, '供给收缩',
             '产量↓ → 供给曲线左移 → 油价↑'),
            (r'OPEC\+?.*(?:增产|提高产量|放松限产)|增产协议', -1, 0.90, '供给扩张',
             '产量↑ → 供给过剩预期 → 油价↓'),
            (r'EIA.*(?:库存减少|库存下降|去库)|原油库存.*(?:减少|下降|低于预期)|API库存.*(?:减少|下降)', 1, 0.75, '库存去化',
             '库存↓ → 现货偏紧 → 油价↑'),
            (r'EIA.*(?:库存增加|库存上升|累库)|原油库存.*(?:增加|上升|高于预期)', -1, 0.75, '库存累积',
             '库存↑ → 供应宽松 → 油价↓'),
            (r'(中东|波斯湾|霍尔木兹|红海|苏伊士).{0,12}(紧张|冲突|袭击|封锁|受阻|风险|升级)|(伊朗|伊拉克|利比亚|委内瑞拉).{0,12}(袭击|冲突|制裁|出口下降|停产|动荡)', 1, 0.65, '产区风险',
             '产区/航道风险 → 供应中断担忧 → 风险溢价↑'),
            (r'油轮|航运.*(?:受阻|中断|改道)|管道.*(?:关闭|中断|爆炸)|油田.*(?:停产|关闭)', 1, 0.80, '运输中断',
             '物流受阻 → 实际可交付量↓ → 油价↑'),
            (r'俄罗斯.*(?:制裁|禁运|出口限制)|对俄制裁|石油限价', 1, 0.70, '供给受限',
             '俄油出口受限 → 全球可贸易量↓ → 油价↑'),
            (r'制裁解除|豁免|恢复出口|增产.*许可证', -1, 0.65, '供给恢复',
             '受限供给回归市场 → 油价↓'),
            (r'全球(?:经济|需求).*(?:放缓|疲软|下滑|衰退)|IMF下调.*增长|制造业.*萎缩|中国.*需求.*(?:疲软|下滑)', -1, 0.70, '需求走弱',
             '需求预期↓ → 远期供需转松 → 油价↓'),
            (r'全球(?:经济|需求).*(?:复苏|强劲|增长提速)|中国.*(?:经济刺激|复苏|需求回升)|出行旺季|夏季.*需求', 1, 0.65, '需求走强',
             '需求预期↑ → 供需趋紧 → 油价↑'),
            (r'页岩油.*(?:增产|钻机增加)|美国产量.*(?:创新高|增加)|钻机数.*增加', -1, 0.60, '美油增产',
             '美国供给弹性释放 → 抵消减产 → 油价承压'),
            (r'(?:新能源|电动车|光伏|风电).{0,20}(?:替代|挤压|削减).{0,12}(?:石油|原油|燃油)需求|(?:石油|原油)需求.{0,12}(?:见顶|达峰|被替代)', -1, 0.30, '长期替代',
             '长期需求替代 → 远期油价中枢下移（短期影响有限）'),
            (r'美元走强|美元指数.*(?:涨|升|走强)', -1, 0.45, '美元计价',
             '美元↑ → 非美买家成本↑ → 油价承压'),
            (r'(中东|伊朗|海湾).{0,10}(停火|和谈|缓和|撤军)|(停火|和谈).{0,10}(中东|伊朗|海湾)', -1, 0.60, '风险溢价回吐',
             '冲突降温 → 风险溢价消退 → 油价↓'),
        ],
    },
    # ===== 外汇（美元指数视角 + 具体货币对）=====
    'fx': {
        'label': '外汇',
        'rules': [
            (r'美联储.*(?:降息|减息|转鸽|鸽派)|降息预期.*升温|点阵图.*下调', -1, 0.85, '美元利率',
             '美联储转鸽 → 美元利差优势收窄 → 美元指数↓（非美货币利多）'),
            (r'美联储.*(?:加息|紧缩|转鹰)|鹰派|维持高利率|点阵图.*上调|降息预期.*降温', 1, 0.85, '美元利率',
             '美联储转鹰 → 利差扩大 → 美元指数↑（非美货币利空）'),
            (r'欧洲央行.*(?:降息|转鸽)|ECB.*cut', 1, 0.75, '欧央行分化',
             '欧央行转鸽 → 欧美利差扩大 → 美元↑ / EUR/USD↓'),
            (r'欧洲央行.*(?:加息|转鹰)|ECB.*hike|拉加德.*鹰', -1, 0.75, '欧央行分化',
             '欧央行转鹰 → 利差收窄 → 美元↓ / EUR/USD↑'),
            (r'日本央行.*(?:加息|结束负利率|收益率曲线|YCC调整)|植田.*鹰|日元干预', -1, 0.80, '日央行转向',
             '日央行正常化 → 日美利差收窄 → 美元/日元↓（日元升值）'),
            (r'日本央行.*(?:维持.{0,6}(宽松|按兵不动|不变)|鸽|超宽松)', 1, 0.70, '日央行观望',
             '日央行维持宽松 → 利差维持 → 美元/日元↑（日元贬值）'),
            (r'英国央行.*降息', 1, 0.65, '英央行', '英央行转鸽 → 英镑走弱 / GBP/USD↓'),
            (r'英国央行.*加息|贝利.*鹰', -1, 0.65, '英央行', '英央行转鹰 → 英镑走强 / GBP/USD↑'),
            (r'中国.*(?:降准|降息|LPR下调)|人民银行.*(?:下调|降息|降准)', 1, 0.70, '人民币政策',
             '国内宽松 → 中美利差扩大 → 美元/人民币↑（人民币贬值压力）'),
            (r'中国.*(?:经济刺激|财政发力|专项债|稳增长)|中间价.*上调|逆周期因子', -1, 0.65, '人民币支撑',
             '稳增长+中间价引导 → 贬值预期收敛 → 美元/人民币↓'),
            (r'中国.*(?:经济刺激|财政发力|专项债|稳增长)|中间价.*上调|逆周期因子', -1, 0.65, '人民币支撑',
             '稳增长+中间价引导 → 贬值预期收敛 → 美元/人民币↓'),
            (r'美国财政.*(?:赤字|债务上限|信用评级下调|停摆)', -1, 0.60, '美元信用',
             '财政可持续性担忧 → 美元信用折价 → 美元指数↓'),
            (r'避险|risk-off|地缘|战争|袭击|恐慌指数.*升', 1, 0.65, '美元避险',
             '风险厌恶 → 美元融资需求与避险流入 → 美元指数↑'),
            (r'贸易逆差.*扩大|经常账户.*恶化|双赤字', -1, 0.55, '国际收支',
             '外部失衡 → 美元结构性卖压 → 美元↓'),
            (r'关税|贸易战|贸易摩擦|出口管制', 1, 0.50, '贸易政策',
             '关税推升进口价格+避险 → 短线美元偏强，但中期扰动增长，方向不稳定'),
            (r'新兴市场.*(?:资本外流|抛售|危机)|土耳其里拉.*(?:暴跌|创新低)|阿根廷.*比索', 1, 0.60, '新兴市场压力',
             'EM 风险 → 资金回流美元 → 美元↑ / EM 货币利空'),
        ],
    },
}

# 反向/否定条款：出现时会翻转或削弱命中方向
NEGATION = r'不|未|没有|否认|辟谣|搁置|暂停|取消|撤回|放弃|低于|不及|不足|放缓|降温|回落|下滑|减少|下降|解除|延期|推迟|失败告吹'
# 削弱词（把权重打折扣）
HEDGE = r'可能|或将|有望|预计|预期|拟|考虑|讨论|传闻|据悉|消息人士|接近|倾向于'

# 伊朗/中东这类词本身偏噪音，单独命中时降权
NOISY = r'中东|地缘|冲突|美元走强|美元走弱'


def _hits(text, pattern):
    return re.findall(pattern, text, re.I)


FLIP = r'不(?:及|如|到|足|会|太)|未|没有|否认|辟谣|搁置|暂停|取消|撤回|放弃|低于|减少|下降|回落|放缓|降温|解除|推迟|宽松'
NEG_WINDOW = 10


def _neg_near(text, m):
    """判断命中词是否被否定/削弱。
    只看命中词【前面】紧邻的小窗口，避免把命中词后面无关的正向词算进来；
    否定优先于 hedging。例：「就业数据不及预期，失业率升至4.4%」中
    「就业…超预期」这条规则命中的是整段，前方出现「不及」→ 翻转。
    """
    s = max(0, m.start() - NEG_WINDOW)
    win = text[s:m.start()]
    if re.search(FLIP, win):
        return -1
    if re.search(HEDGE, win):
        return 0
    return 1


def judge_text(title, summary=''):
    """
    对单条文本做三品种研判。
    返回 {gold:{dir,score,label,drivers,chain}, oil:{...}, fx:{...}, confidence, hits}
      dir: 1 利多 / -1 利空 / 0 中性
      score: -100 ~ +100
    """
    text = f'{title}。{summary}'
    out = {}
    all_hits = []
    for key, cfg in CHAIN.items():
        num, hits = 0.0, []
        for pat, d, w, drv, chain in cfg['rules']:
            for m in re.finditer(pat, text, re.I):
                ctx = _neg_near(text, m)
                if ctx < 0:
                    dd, ww = -d, w * 0.75          # 被否定 → 方向翻转并降权
                elif ctx == 0:
                    dd, ww = d, w * 0.55           # 有 hedging → 保留方向但降权
                else:
                    dd, ww = d, w
                if re.match(NOISY, m.group(0)) and len(m.group(0)) <= 3:
                    ww *= 0.6                      # 单字噪音词降权
                num += dd * ww
                hits.append({'kw': m.group(0), 'dir': dd, 'w': ww, 'driver': drv, 'chain': chain})
                all_hits.append(m.group(0))
                break                              # 同一规则只计一次
        if not hits:
            out[key] = {'dir': 0, 'score': 0, 'label': '中性', 'drivers': [], 'chain': '', 'strength': '—'}
            continue
        # 多条命中时按权重饱和累加，避免一条超长稿刷分
        score = max(-58.0, min(58.0, num / (1 + 0.35 * (len(hits) - 1)) * 100))
        if abs(score) < 12:
            d, lab = 0, '中性'
        else:
            d = 1 if score > 0 else -1
            lab = '利多' if d > 0 else '利空'
        a = abs(score)
        st = '中' if a >= 32 else '弱'
        drivers = sorted({h['driver'] for h in hits})
        chain = max(hits, key=lambda h: h['w'])['chain']
        out[key] = {'dir': d, 'score': round(score, 1), 'label': lab,
                    'drivers': drivers, 'chain': chain, 'strength': st}
    # 置信度：命中条数 + 是否有明确数字/机构 + 是否英文一手源
    conf = 0.35 + 0.18 * min(3, len(set(all_hits))) + (0.12 if re.search(r'\d', text) else 0)
    conf = round(min(0.95, conf), 2)
    out['confidence'] = conf
    out['hits'] = sorted(set(all_hits))[:8]
    return out


def llm_judge(title, summary=''):
    """
    预留的大模型升级位。接入时保持返回结构与 judge_text 完全一致，
    上层代码无需改动。约定返回：
    {"gold":{"dir":1,"score":62,"drivers":["实际利率下行"],"chain":"...","strength":"中"},
     "oil":{...},"fx":{...},"confidence":0.86,"hits":["降息",...]}
    """
    raise NotImplementedError('在此接入你的大模型调用；返回结构须与 judge_text 一致')


# ---------------- 品种综合评分 ----------------
def aggregate(judgements, half_life_h=18.0, ctx_quotes=None):
    """
    把多条新闻研判加权汇总成一个品种的多空评分（-100~+100）与驱动因子分布。
    时间衰减：越旧的条目权重越低（半衰期默认 18 小时）。
    """
    now = datetime.now(CST)
    buckets = {'gold': [], 'oil': [], 'fx': []}
    for j in judgements:
        t = j.get('_time')
        if t:
            if t.tzinfo is None:
                t = t.replace(tzinfo=CST)
            age_h = max(0.0, (now - t).total_seconds() / 3600)
            decay = 0.5 ** (age_h / half_life_h)
        else:
            decay = 0.7
        for k in buckets:
            v = j[k]
            if v['dir'] != 0:
                # 权重用「可靠度」而非置信度本身：模型给 0.6 以上的方向判断
                # 已经足够可信，不该再被压一次权重，否则 AI 档信号会系统性偏弱。
                conf = j.get('confidence', 0.5)
                w = 1.0 if conf >= 0.6 else max(0.35, conf / 0.6)
                buckets[k].append((v['score'], v['dir'], v['drivers'], decay, w))
    res = {}
    for k, arr in buckets.items():
        if not arr:
            res[k] = {'score': 0, 'label': '中性', 'level': '—', 'n': 0, 'drivers': [], 'bull': 0, 'bear': 0,
                      'reverse_risk': '', 'momentum': 0, 'volatility': None, 'risk': '中'}
            continue
        wsum = sum(a[3] * a[4] for a in arr) or 1e-9
        raw = sum(a[0] * a[3] * a[4] for a in arr) / wsum
        # 一致性惩罚：多空打架时压缩最终分值
        bull = sum(a[3] * a[4] for a in arr if a[1] > 0)
        bear = sum(a[3] * a[4] for a in arr if a[1] < 0)
        consist = abs(bull - bear) / (bull + bear + 1e-9)
        score = raw * (0.55 + 0.45 * consist)
        dv = {}
        for a in arr:
            for d in a[2]:
                dv[d] = dv.get(d, 0) + a[1] * a[3] * a[4]
        top = sorted(dv.items(), key=lambda x: -abs(x[1]))[:6]
        # AI 档会带 reverse_risk，取与最终方向相反一侧里得分最高的一条
        rr = ''
        try:
            cands = [j[k].get('reverse_risk', '') for j in judgements
                     if j[k].get('reverse_risk') and j[k]['dir'] != 0
                     and j[k]['dir'] != (1 if score > 0 else -1)]
            rr = max(cands, key=len) if cands else ''
        except Exception:
            rr = ''
        a_ = abs(score)
        # 行情确认：近 24h 动量与新闻方向同向→增强，反向→打折（新闻与价格背离往往是陷阱）
        q = (ctx_quotes or {}).get({'gold': 'XAU', 'oil': 'CL', 'fx': None}.get(k))
        mom, vol, risk = 0.0, None, '中'
        if q:
            daily = float(q.get('high', 0) or 0) - float(q.get('low', 0) or 0)
            px, pc = q.get('price') or 0, q.get('prev_close') or 0
            # 用当日振幅做分母：黄金日振幅~2%，同样1%的涨跌对原油(振幅~3%)意义不同
            rng = px - pc if px != pc else daily      # 以日内实际涨跌幅为基准，避免分母过小放大
            if daily and px:
                vol = daily / px * 100
                risk = '高' if vol >= 3 else ('中' if vol >= 1.2 else '低')
            if mom * score > 0:
                score *= 1.12
            else:
                score *= 0.82
            score = max(-100, min(100, score))
            raw = score
        res[k] = {
            'reverse_risk': rr[:80],
            'momentum': round(mom, 2), 'volatility': round(vol, 2) if vol else None, 'risk': risk,
            'score': round(score, 1),
            'label': '偏多' if score > 8 else ('偏空' if score < -8 else '中性'),
            'level': ('强' if a_ >= 55 else ('中' if a_ >= 28 else '弱')),
            'n': len(arr),
            'bull': round(bull, 2), 'bear': round(bear, 2),
            'consist': round(consist, 2),
            'drivers': [{'name': n, 'v': round(v, 2),
                         'pct': round(min(100, abs(v) / (max(abs(x) for _, x in top) + 1e-9) * 100), 0)} for n, v in top],
        }
    return res


# ---------------- 外汇方向映射 ----------------
# 把"美元指数"视角的结论映射到具体货币对
USD_PAIRS = ['EUR/USD', 'GBP/USD', 'AUD/USD', 'NZD/USD', 'USD/JPY', 'USD/CHF', 'USD/CAD',
             'USD/CNY', 'USD/HKD', 'USD/ZAR', 'USD/RUB', 'USD/TRY', 'USD/KRW', 'USD/SGD',
             'USD/MYR', 'USD/THB', 'USD/SAR', 'USD/AED', 'USD/NOK', 'USD/SEK', 'USD/PLN', 'USD/MXN']
# 该货币对上涨 = 美元走强?  True 表示 pair↑ 与 美元↑ 同向
USD_BASE_IS_DOLLAR = {p: p.startswith('USD/') for p in USD_PAIRS}

CURRENCY_HINT = [
    (r'欧元|ECB|欧洲央行', 'EUR'), (r'英镑|英国|BOE', 'GBP'), (r'日元|日本|BOJ', 'JPY'),
    (r'瑞郎|瑞士|SNB', 'CHF'), (r'加元|加拿大', 'CAD'), (r'澳元|澳大利亚', 'AUD'),
    (r'纽元|新西兰', 'NZD'), (r'人民币|中国|央行中间价|离岸', 'CNH'), (r'韩元|韩国', 'KRW'),
    (r'南非兰特|南非', 'ZAR'), (r'土耳其里拉|土耳其', 'TRY'), (r'俄罗斯卢布|俄罗斯', 'RUB'),
    (r'新加坡元|新加坡', 'SGD'), (r'泰铢|泰国', 'THB'), (r'墨西哥比索|墨西哥', 'MXN'),
]


def fx_pair_view(pair, fx_score, news_cur_hint):
    """
    生成单个货币对的利多/利空：
      fx_score 为"美元指数"多空分（正=美元强）
      news_cur_hint: 该新闻直接点名的货币集合
    返回 {dir,label,score,reason}
    """
    base, quote = pair.split('/')
    s = fx_score
    # 点名了本货币对里的非美货币时，叠加一层针对性影响
    boost = 0
    for cur in news_cur_hint:
        if cur in (base, quote) and cur != 'USD':
            boost += 18
        elif cur == 'CNH' and 'CNY' in (base, quote):
            boost += 18
    if boost:
        s = s + (boost if not USD_BASE_IS_DOLLAR.get(pair, True) else -boost)
    if USD_BASE_IS_DOLLAR.get(pair, True):
        pair_score = s          # USD/XXX：美元强 → 该对上涨
    else:
        pair_score = -s         # XXX/USD：美元强 → 该对下跌
    pair_score = max(-100, min(100, pair_score))
    if abs(pair_score) < 8:
        d, lab = 0, '中性'
    else:
        d = 1 if pair_score > 0 else -1
        lab = '利多' if d > 0 else '利空'
    reason = ('美元指数偏强' if s > 8 else ('美元指数偏弱' if s < -8 else '美元方向不明'))
    if boost:
        reason += '，且该货币被新闻直接点名，影响加权'
    return {'dir': d, 'label': lab, 'score': round(pair_score, 1), 'reason': reason}


def currency_hints(text):
    out = set()
    for pat, cur in CURRENCY_HINT:
        if re.search(pat, text, re.I):
            out.add(cur)
    return out
