#!/usr/bin/env python3
"""大盤事實資料：程式負責所有數字，AI 只負責推理。

  python3 tools/market_facts.py backfill [--days 62]   一次性回補每日事實檔（約 15 分鐘，每個官方端點間隔 3 秒）
  python3 tools/market_facts.py daily [--date YYYYMMDD] 收集指定交易日（預設今天）；官方尚未公布的欄位留 null，絕不估算
  python3 tools/market_facts.py summarize               由事實檔產生 docs/market-facts.json（多週期比較、技術指標、結構、預警回測）

資料來源（官方優先）：證交所 BFI82U／MI_MARGN／MI_INDEX／MI_5MINS_HIST／FMTQIK／MI_QFIIS／TWT93U、櫃買 tradingIndex、
期交所 futContractsDateDown；國際市場用 Yahoo（非官方，標示來源）。只用標準函式庫。"""
import argparse, csv, datetime as dt, io, json, math, re, ssl, statistics, sys, time, urllib.parse, urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parent.parent
HIST = REPO / 'docs' / 'analysis-history'
FACTS = HIST / 'facts'
TWSE = 'https://www.twse.com.tw/rwd/zh/'
TPEX = 'https://www.tpex.org.tw/www/zh-tw/'
TPE = ZoneInfo('Asia/Taipei')
CTX = ssl.create_default_context()
CTX.verify_flags &= ~getattr(ssl, 'VERIFY_X509_STRICT', 0)   # 政府網站憑證缺欄位；仍驗簽章與主機名
_last = {}


def fetch(url, data=None, enc='utf-8', gap=3.0, tries=3):
    host = urllib.parse.urlparse(url).netloc
    for a in range(tries):
        wait = gap - (time.time() - _last.get(host, 0))
        if wait > 0: time.sleep(wait)
        _last[host] = time.time()
        try:
            req = urllib.request.Request(url, data=data, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=60, context=CTX) as r: return r.read().decode(enc, 'replace')
        except Exception:
            if a == tries - 1: raise
            time.sleep(5 * (a + 1))


num = lambda s: float(str(s).replace(',', ''))
def iso(s):   # '115/12/23' → '2026-12-23'
    y, m, d = s.strip().split('/'); return f'{int(y) + 1911}-{int(m):02d}-{int(d):02d}'
def jget(url, **kw): return json.loads(fetch(url, **kw))
def twse(path):
    j = jget(TWSE + path)
    if j.get('stat') != 'OK': raise ValueError(f'證交所 {path.split("?")[0]}：{j.get("stat")}')
    return j
def rjson(p, default=None):
    return json.loads(p.read_text()) if p.exists() else default
def wjson(p, obj, indent=None):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=indent, separators=None if indent else (',', ':')))
def sign_of(html): return -1 if 'green' in html else 1 if 'red' in html else 0
COMMON = re.compile(r'^[1-9]\d{3}$')   # 4 位數普通股（排除 ETF、權證、特別股）


# ───────── 加權指數日 K（開高低收＋成交金額）─────────
def refresh_taiex_ohlc(months):
    p = HIST / 'taiex_ohlc.json'; cur = rjson(p, {})
    for ym in months:
        try:
            j = twse(f'TAIEX/MI_5MINS_HIST?date={ym}01&response=json'); k = twse(f'afterTrading/FMTQIK?date={ym}01&response=json')
        except ValueError:
            continue
        tv = {iso(r[0]): num(r[2]) / 1e8 for r in k['data']}
        for r in j['data']:
            d = iso(r[0]); cur[d] = [num(r[1]), num(r[2]), num(r[3]), num(r[4]), round(tv.get(d, 0.0), 2)]
    wjson(p, dict(sorted(cur.items())))
    return cur


# ───────── 單日事實 ─────────
sectors_on = lambda v: bool(v)


def collect_day(day, heavy=True, sectors=True, oi_map=None, conc=None):
    """day: YYYY-MM-DD。每個來源各自 try，失敗或尚未公布就記進 missing，絕不估算。"""
    conc = heavy if conc is None else conc
    ymd = day.replace('-', ''); f = {'date': day, 'collected_at': dt.datetime.now(TPE).strftime('%Y-%m-%d %H:%M'), 'missing': {}, 'sources': {}}
    def part(name, fn):
        try: f[name] = fn()
        except Exception as e:
            f[name] = None; f['missing'][name] = str(e)[:80]
    def flows():
        j = twse(f'fund/BFI82U?type=day&dayDate={ymd}&response=json')
        if j.get('date') and j['date'] != ymd: raise ValueError('三大法人資料日期不符')
        r = {x[0]: num(x[3]) / 1e8 for x in j['data']}
        return {'foreign': round(r['外資及陸資(不含外資自營商)'], 2), 'trust': round(r['投信'], 2), 'dealer': round(r['自營商(自行買賣)'] + r['自營商(避險)'], 2), 'total': round(r['合計'], 2)}
    def margin():
        j = twse(f'marginTrading/MI_MARGN?date={ymd}&selectType=MS&response=json')
        if j.get('date') != ymd: raise ValueError('融資資料日期不符')
        out = {}
        for t in j['tables']:
            for r in t.get('data') or []:
                if r[0] == '融資金額(仟元)': out['balance'] = round(num(r[5]) / 1e5, 2); out['change'] = round((num(r[5]) - num(r[4])) / 1e5, 2)
                if r[0] == '融券(張)': out['short_lots'] = int(num(r[5]))
        if 'balance' not in out: raise ValueError('融資金額尚未公布')
        return out
    def tx_oi():
        if oi_map is not None:
            if day not in oi_map: raise ValueError('期交所尚未公布')
            return oi_map[day]
        d = f'{day[:4]}/{day[5:7]}/{day[8:]}'
        body = urllib.parse.urlencode({'queryStartDate': d, 'queryEndDate': d, 'commodityId': 'TXF'}).encode()
        rows = [r for r in csv.DictReader(io.StringIO(fetch('https://www.taifex.com.tw/cht/3/futContractsDateDown', body, 'cp950'))) if r['身份別'].startswith('外資')]
        if not rows: raise ValueError('期交所尚未公布')
        return int(rows[0]['多空未平倉口數淨額'])
    def market():
        mi = twse(f'afterTrading/MI_INDEX?date={ymd}&type=ALLBUT0999&response=json')
        if mi.get('date') != ymd: raise ValueError('MI_INDEX 日期不符')
        br, closes, rets = {}, {}, []
        for t in mi['tables']:
            title = t.get('title') or ''
            if '漲跌證券' in title:
                for r in t['data']:
                    m = re.match(r'([\d,]+)(?:\(([\d,]+)\))?', r[2])
                    k = {'上漲': 'up', '下跌': 'down', '持平': 'flat'}.get(r[0][:2])
                    if k and m:
                        br[k] = int(num(m.group(1)))
                        if m.group(2): br['limit_' + k] = int(num(m.group(2)))
            if '每日收盤行情' in title:
                ic, isg, idf = t['fields'].index('收盤價'), t['fields'].index('漲跌(+/-)'), t['fields'].index('漲跌價差')
                for r in t['data']:
                    if not COMMON.match(r[0]) or r[ic] in ('--', ''): continue
                    c = num(r[ic]); d = sign_of(r[isg]) * num(r[idf]); closes[r[0]] = c
                    if c - d > 0: rets.append(d / (c - d) * 100)
        if not closes: raise ValueError('全市場收盤行情尚未公布')
        br['ew_return_pct'] = round(sum(rets) / len(rets), 3); br['ew_median_pct'] = round(statistics.median(rets), 3); br['n_stocks'] = len(rets)
        return br, closes
    def sectors_fn():
        j = twse(f'afterTrading/MI_INDEX?date={ymd}&type=IND&response=json')
        if j.get('date') != ymd: raise ValueError('類股指數日期不符')
        want = ['發行量加權股價指數', '未含金融指數', '未含電子指數', '未含金融電子指數', '臺灣50指數', '臺灣中型100指數', '小型股300指數', '寶島股價指數',
                '電子工業類指數', '半導體類指數', '電腦及週邊設備類指數', '光電類指數', '通信網路類指數', '電子零組件類指數', '金融保險類指數', '航運類指數', '鋼鐵類指數', '塑膠類指數', '建材營造類指數', '生技醫療類指數', '汽車類指數']
        rows = {r[0]: r for r in j['tables'][0]['data']}
        def numo(s):
            try: return num(s)
            except ValueError: return None   # '--'＝該指數當天沒資料，略過這一個，不連累其他
        return {n: {'close': numo(rows[n][1]), 'pct': numo(rows[n][4])} for n in want if n in rows and numo(rows[n][1]) is not None and numo(rows[n][4]) is not None}
    part('flows', flows); part('margin', margin); part('tx_foreign_oi', tx_oi)
    if sectors_on(sectors): part('sectors', sectors_fn)
    else: f['sectors'] = None   # 久遠歷史不抓類股指數（回測用不到），不算缺漏
    closes = {}
    try:
        f['breadth'], closes = market()
    except Exception as e:
        f['breadth'] = None; f['missing']['breadth'] = str(e)[:80]
    ohlc = rjson(HIST / 'taiex_ohlc.json', {})
    f['taiex'] = {'open': ohlc[day][0], 'high': ohlc[day][1], 'low': ohlc[day][2], 'close': ohlc[day][3], 'turnover': ohlc[day][4]} if day in ohlc else None
    if f['taiex'] is None: f['missing']['taiex'] = '加權指數日K尚未公布'
    if conc:
        def inst_conc():
            j = twse(f'fund/T86?date={ymd}&selectType=ALL&response=json')
            if j.get('date') != ymd: raise ValueError('法人個股買賣超日期不符')
            if not closes: raise ValueError('缺收盤價')
            net, fo = {}, {}
            for r in j['data']:
                c = r[0].strip()
                if COMMON.match(c) and c in closes: net[c] = num(r[18]) * closes[c] / 1e8; fo[c] = num(r[4]) * closes[c] / 1e8
            pos = sorted((v for v in net.values() if v > 0), reverse=True); neg = sorted((-v for v in net.values() if v < 0), reverse=True)
            sp, sn = sum(pos), sum(neg)
            return {'n_net_buy': len(pos), 'n_net_sell': len(neg), 'gross_buy': round(sp, 1), 'gross_sell': round(sn, 1),
                    'top10_buy_share_pct': round(sum(pos[:10]) / sp * 100, 1) if sp else None, 'top10_sell_share_pct': round(sum(neg[:10]) / sn * 100, 1) if sn else None,
                    'foreign_tsmc_net': round(fo.get('2330', 0.0), 1), 'note': '三大法人個股買賣超（億元，普通股）；只是法人買賣集中程度的輔助觀察，不可直接等同大戶或散戶動向'}
        part('inst_concentration', inst_conc)
    if heavy:
        def sbl():
            j = twse(f'marginTrading/TWT93U?date={ymd}&response=json')
            if j.get('date') != ymd: raise ValueError('借券資料日期不符')
            tot = sum(num(r[6]) for r in j['data']); prev = sum(num(r[2]) for r in j['data'])
            return {'balance_shares': int(tot), 'change_shares': int(tot - prev)}
        part('sbl', sbl)
        def foreign_hold():
            j = twse(f'fund/MI_QFIIS?date={ymd}&selectType=ALLBUT0999&response=json')
            if j.get('date') != ymd: raise ValueError('外資持股日期不符')
            if not closes: raise ValueError('缺收盤價，無法計算市值占比')
            i_iss, i_for = j['fields'].index('發行股數'), j['fields'].index('全體外資及陸資持有股數')
            cap = fcap = 0.0; c2330 = 0.0
            for r in j['data']:
                if not COMMON.match(r[0]) or r[0] not in closes: continue
                v = num(r[i_iss]) * closes[r[0]]; cap += v; fcap += num(r[i_for]) * closes[r[0]]
                if r[0] == '2330': c2330 = v
            return {'foreign_value_ratio_pct': round(fcap / cap * 100, 3), 'w2330_pct': round(c2330 / cap * 100, 2), 'market_cap_trillion': round(cap / 1e12, 2)}
        part('foreign_hold', foreign_hold)
        def otc():
            d = f'{day[:4]}/{day[5:7]}/{day[8:]}'
            row = [r for r in jget(f'{TPEX}afterTrading/tradingIndex?date={d}&response=json')['tables'][0]['data'] if iso(r[0]) == day]
            if not row: raise ValueError('櫃買沒有這一天資料')
            c, ch = num(row[0][4]), num(row[0][5]); return {'close': c, 'pct': round(ch / (c - ch) * 100, 3)}
        part('otc', otc)
        f['2330'] = closes.get('2330')
    f['sources'] = {'flows': '證交所 BFI82U', 'margin': '證交所 MI_MARGN', 'tx_foreign_oi': '期交所 futContractsDateDown', 'breadth/sectors': '證交所 MI_INDEX', 'taiex': '證交所 MI_5MINS_HIST+FMTQIK',
                    'sbl': '證交所 TWT93U（信用額度總量管制餘額＝借券賣出餘額加總）', 'foreign_hold': '證交所 MI_QFIIS（4 位數普通股，市值加權）', 'otc': '櫃買 tradingIndex'}
    return f, closes


def update_closes(day, closes):
    """滾動保存最近 70 個交易日的全市場收盤價（供計算站上月線／季線比例、創新高新低家數）。"""
    p = HIST / 'closes_70d.json'; c = rjson(p, {'dates': [], 'closes': {}})
    if day in c['dates']:
        i = c['dates'].index(day)
        for code in list(c['closes']): c['closes'][code][i] = closes.get(code)
        for code, v in closes.items():
            if code not in c['closes']: c['closes'][code] = [None] * len(c['dates']); c['closes'][code][i] = v
    else:
        c['dates'].append(day)
        for code in set(c['closes']) | set(closes): c['closes'].setdefault(code, [None] * (len(c['dates']) - 1)).append(closes.get(code))
    if len(c['dates']) > 70:
        n = len(c['dates']) - 70; c['dates'] = c['dates'][n:]; c['closes'] = {k: v[n:] for k, v in c['closes'].items() if any(x is not None for x in v[n:])}
    wjson(p, c)


def store_metrics():
    c = rjson(HIST / 'closes_70d.json')
    if not c or len(c['dates']) < 21: return None
    def pct_above(n):
        tot = ab = 0
        for code, v in c['closes'].items():
            w = v[-n:]
            if len(v) >= n and all(x is not None for x in w): tot += 1; ab += v[-1] > sum(w) / n
        return round(ab / tot * 100, 1) if tot else None
    nh = nl = tot = 0
    for code, v in c['closes'].items():
        w = v[-20:]
        if len(v) >= 20 and all(x is not None for x in w): tot += 1; nh += v[-1] >= max(w); nl += v[-1] <= min(w)
    return {'pct_above_ma20': pct_above(20), 'pct_above_ma60': pct_above(60) if len(c['dates']) >= 60 else None, 'new_20d_high': nh, 'new_20d_low': nl}


def enrich_breadth(f):
    m = store_metrics()
    if m and f.get('breadth'): f['breadth'].update(m)
    return f


def tx_oi_map(start, end):
    """一次抓一個月的台指期外資淨未平倉（期交所可指定區間），回傳 {YYYY-MM-DD: 口數}。"""
    out = {}; a, b = dt.date.fromisoformat(start), dt.date.fromisoformat(end); m = dt.date(a.year, a.month, 1)
    while m <= b:
        last = (m.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
        last = min(last, b)
        body = urllib.parse.urlencode({'queryStartDate': f'{m:%Y/%m/%d}', 'queryEndDate': f'{last:%Y/%m/%d}', 'commodityId': 'TXF'}).encode()
        rows = list(csv.DictReader(io.StringIO(fetch('https://www.taifex.com.tw/cht/3/futContractsDateDown', body, 'cp950'))))
        if not rows or '身份別' not in rows[0]: print('期交所該月無資料或格式不同，略過：', f'{m:%Y-%m}', flush=True)
        for r in rows:
            if r.get('身份別', '').startswith('外資') and r.get('多空未平倉口數淨額'): out[r['日期'].replace('/', '-')] = int(r['多空未平倉口數淨額'])
        m = (m.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    return out


# ───────── 國際市場（Yahoo，非官方）─────────
GLOBAL = {'^GSPC': 'S&P500', '^IXIC': 'NASDAQ', '^SOX': '費城半導體', '^KS11': '韓國KOSPI', '^N225': '日經225', 'DX-Y.NYB': '美元指數', '^TNX': '美債10年殖利率(%)', 'TWD=X': '美元兌新台幣'}
def update_global():
    """國際市場日K（Yahoo，非官方）。只保留「已收盤」的日K：交易所當地時間 17:00 前的當日那根是盤中即時價，剔除；
    收盤價缺漏（None）的日子略過，並以 stale 旗標標示「最後一根落後於預期交易日」（也可能是休市），資料落後時不得當成最新值使用。"""
    out = {}; now = dt.datetime.now(dt.timezone.utc)
    for sym, name in GLOBAL.items():
        try:
            r = jget(f'https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range=2y&interval=1d', gap=1.0)['chart']['result'][0]
            z = ZoneInfo(r['meta'].get('exchangeTimezoneName') or 'UTC'); loc = now.astimezone(z); ser = {}
            for ts, c in zip(r['timestamp'], r['indicators']['quote'][0]['close']):
                if c is not None: ser[dt.datetime.fromtimestamp(ts, z).strftime('%Y-%m-%d')] = round(c, 4)
            if ser and max(ser) == loc.strftime('%Y-%m-%d') and loc.hour < 17: ser.pop(max(ser))   # 盤中即時價，不是收盤
            exp = loc.date() if loc.hour >= 17 else loc.date() - dt.timedelta(days=1)
            while exp.weekday() >= 5: exp -= dt.timedelta(days=1)
            last = max(ser) if ser else None
            out[sym] = {'name': name, 'series': sorted(ser.items())[-320:], 'source': 'Yahoo（非官方）', 'last_complete': last,
                        'stale': bool(last and last < exp.isoformat()), 'expected_last': exp.isoformat()}
        except Exception as e:
            out[sym] = {'name': name, 'series': [], 'error': str(e)[:60], 'source': 'Yahoo（非官方）'}
    wjson(HIST / 'global_series.json', out)
    return out


def refresh_otc(months):
    """櫃買指數日收盤（櫃買中心官方，一次抓一個月）。存 docs/analysis-history/otc_index.json {日期: 收盤}。"""
    p = HIST / 'otc_index.json'; cur = rjson(p, {})
    for ym in months:
        try:
            j = jget(f'{TPEX}afterTrading/tradingIndex?date={ym[:4]}/{ym[4:]}/01&response=json')['tables'][0]
            for r in j.get('data') or []: cur[iso(r[0])] = num(r[4])
        except Exception:
            continue
    wjson(p, dict(sorted(cur.items()))); return cur


# ───────── 指標計算 ─────────
def sma(x, n): return sum(x[-n:]) / n if len(x) >= n else None
def ema(x, n):
    k = 2 / (n + 1); e = x[0]; out = [e]
    for v in x[1:]: e = v * k + e * (1 - k); out.append(e)
    return out
def rsi(closes, n=14):
    if len(closes) <= n: return None
    g = [max(closes[i] - closes[i - 1], 0) for i in range(1, len(closes))]; l = [max(closes[i - 1] - closes[i], 0) for i in range(1, len(closes))]
    ag, al = sum(g[:n]) / n, sum(l[:n]) / n
    for i in range(n, len(g)): ag = (ag * (n - 1) + g[i]) / n; al = (al * (n - 1) + l[i]) / n
    return 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
def kd(h, l, c, n=9):
    k = d = 50.0
    for i in range(len(c)):
        lo, hi = min(l[max(0, i - n + 1):i + 1]), max(h[max(0, i - n + 1):i + 1])
        rsv = 50.0 if hi == lo else (c[i] - lo) / (hi - lo) * 100; k = 2 / 3 * k + rsv / 3; d = 2 / 3 * d + k / 3
    return k, d
def macd(c):
    if len(c) < 35: return None
    m = [a - b for a, b in zip(ema(c, 12), ema(c, 26))]; s = ema(m, 9); return m[-1], s[-1], m[-1] - s[-1]
def boll(c, n=20, k=2):
    if len(c) < n: return None
    w = c[-n:]; mid = sum(w) / n; sd = math.sqrt(sum((v - mid) ** 2 for v in w) / n); return mid - k * sd, mid, mid + k * sd


def technical(ohlc):
    days = sorted(ohlc); o = [ohlc[d][0] for d in days]; h = [ohlc[d][1] for d in days]; l = [ohlc[d][2] for d in days]; c = [ohlc[d][3] for d in days]; tv = [ohlc[d][4] for d in days]
    last = c[-1]; out = {'asof': days[-1], 'close': last, 'n_days': len(days)}
    out['returns_pct'] = {f'{n}d': round((last / c[-1 - n] - 1) * 100, 2) for n in (1, 5, 10, 20, 60) if len(c) > n}
    hh = max(h[-120:]); out['high_120d'] = hh; out['drawdown_from_120d_high_pct'] = round((last / hh - 1) * 100, 2)
    out['ma'] = {}
    for n in (5, 10, 20, 60, 120, 240):
        m = sma(c, n)
        out['ma'][f'ma{n}'] = None if m is None else {'value': round(m, 2), 'close_vs_ma_pct': round((last / m - 1) * 100, 2), 'slope_5d_pct': (round((m / sma(c[:-5], n) - 1) * 100, 2) if len(c) >= n + 5 else None)}
    b = boll(c); out['bollinger20'] = None if not b else {'lower': round(b[0], 2), 'mid': round(b[1], 2), 'upper': round(b[2], 2), 'pct_b': round((last - b[0]) / (b[2] - b[0]) * 100, 1)}
    out['rsi14'] = None if rsi(c) is None else round(rsi(c), 1)
    k, d = kd(h, l, c); out['kd9'] = {'k': round(k, 1), 'd': round(d, 1)}
    m = macd(c); out['macd'] = None if not m else {'dif': round(m[0], 1), 'signal': round(m[1], 1), 'hist': round(m[2], 1)}
    out['turnover'] = {'today': tv[-1], 'avg5': round(sum(tv[-5:]) / 5, 1), 'avg20': round(sum(tv[-20:]) / 20, 1), 'ratio_vs_avg5': round(tv[-1] / (sum(tv[-5:]) / 5), 2), 'ratio_vs_avg20': round(tv[-1] / (sum(tv[-20:]) / 20), 2)}
    out['swing'] = {'high_20d': max(h[-20:]), 'low_20d': min(l[-20:]), 'high_60d': max(h[-60:]), 'low_60d': min(l[-60:]), 'prev_20d_low_excluding_today': min(l[-21:-1])}
    ma = {n: sma(c, n) for n in (5, 10, 20, 60)}
    arr = None
    if all(ma.values()): arr = '多頭排列' if ma[5] > ma[10] > ma[20] > ma[60] else '空頭排列' if ma[5] < ma[10] < ma[20] < ma[60] else '均線糾結／混合'
    # 型態旗標（定義見 definitions）
    down = 0
    for i in range(len(c) - 1, 0, -1):
        if c[i] < c[i - 1]: down += 1
        else: break
    black = 0
    for i in range(len(c) - 1, -1, -1):
        if c[i] < o[i]: black += 1
        else: break
    m20 = [sma(c[:i + 1], 20) for i in range(len(c))]
    below = 0
    for i in range(len(c) - 1, -1, -1):
        if m20[i] is not None and c[i] < m20[i]: below += 1
        else: break
    near_high = last >= max(h[-60:]) * 0.97
    ret = (last / c[-2] - 1) * 100; body = abs(c[-1] - o[-1]); upper = h[-1] - max(o[-1], c[-1])
    out['patterns'] = {'ma_alignment': arr, 'consecutive_down_days': down, 'consecutive_black_candles': black, 'days_below_ma20': below,
                       'price_up_volume_up': ret > 0 and tv[-1] > tv[-2], 'price_up_volume_down': ret > 0 and tv[-1] < tv[-2], 'price_down_volume_up': ret < 0 and tv[-1] > tv[-2],
                       'high_volume_stall': near_high and tv[-1] > 1.5 * (sum(tv[-20:]) / 20) and abs(ret) < 0.3,
                       'high_long_upper_shadow': near_high and upper > 1.5 * max(body, 1) and upper / last > 0.008,
                       'broke_prev_20d_low': last < min(l[-21:-1]), 'near_60d_high': near_high}
    out['definitions'] = {'黑K': '收盤<開盤', '連續下跌天數': '連續收盤低於前一日', '高檔': '收盤在 60 日最高價的 97% 以上', '爆量': '成交金額>20 日均額 1.5 倍', '長上影': '上影線>1.5×實體且>收盤價 0.8%',
                          '布林': '20 日、2 倍母體標準差', 'RSI': '14 日 Wilder', 'KD': '9,3,3（初值 50）', 'MACD': '12,26,9'}
    return out


def backtest_warnings(ohlc):
    """預警規則回測：訊號日起 5 個交易日內，最低價是否跌破訊號日收盤 3%（命中）。同時揭露誤報與漏報。"""
    days = sorted(ohlc); o = [ohlc[d][0] for d in days]; h = [ohlc[d][1] for d in days]; l = [ohlc[d][2] for d in days]; c = [ohlc[d][3] for d in days]; tv = [ohlc[d][4] for d in days]
    N = len(c); H, TH = 5, 0.03
    def rules(i):
        r = {}
        m20 = sma(c[:i + 1], 20); m20p = sma(c[:i], 20)
        r['跌破月線'] = bool(m20 and m20p and c[i] < m20 and c[i - 1] >= m20p)
        r['連續3日收跌'] = i >= 3 and c[i] < c[i - 1] < c[i - 2] < c[i - 3]
        r['創20日新高但量縮'] = i >= 20 and c[i] >= max(c[i - 19:i + 1]) and tv[i] < sum(tv[i - 4:i + 1]) / 5
        near = i >= 60 and c[i] >= max(h[i - 59:i + 1]) * 0.97
        body = abs(c[i] - o[i]); up = h[i] - max(o[i], c[i])
        r['高檔爆量長上影'] = bool(near and i >= 20 and tv[i] > 1.5 * sum(tv[i - 19:i + 1]) / 20 and up > 1.5 * max(body, 1) and up / c[i] > 0.008)
        r['跌破前20日最低'] = i >= 21 and c[i] < min(l[i - 20:i])
        return r
    names = ['跌破月線', '連續3日收跌', '創20日新高但量縮', '高檔爆量長上影', '跌破前20日最低']
    sig = {n: [] for n in names}; any_sig = [False] * N; start = 60
    for i in range(start, N - H):
        rr = rules(i)
        for n in names:
            if rr[n]: sig[n].append(i); any_sig[i] = True
    dd = [min(l[i + 1:i + 1 + H]) <= c[i] * (1 - TH) for i in range(N - H)]
    base = sum(dd[start:]) / max(1, len(dd[start:]))
    res = {'window': f'{days[start]} ～ {days[N - H - 1]}', 'n_days': N - H - start, 'rule_definition': f'訊號日起 {H} 個交易日內最低價跌破訊號日收盤 {int(TH * 100)}% 視為「命中」；其餘為「誤報」', 'base_rate_pct': round(base * 100, 1), 'rules': {}}
    for n in names:
        s = sig[n]; hit = sum(dd[i] for i in s)
        res['rules'][n] = {'n_signals': len(s), 'hits': hit, 'hit_rate_pct': round(hit / len(s) * 100, 1) if s else None, 'false_alarm_rate_pct': round((1 - hit / len(s)) * 100, 1) if s else None}
    events = [i for i in range(start, N - H) if dd[i] and (i == start or not dd[i - 1])]   # 每波回檔的第一個訊號日當作一次事件
    missed = [i for i in events if not any(any_sig[j] for j in range(max(start, i - 3), i + 1))]
    res['drawdown_events'] = {'n_events': len(events), 'n_missed_by_all_rules': len(missed), 'miss_rate_pct': round(len(missed) / len(events) * 100, 1) if events else None}
    res['caveat'] = '樣本期間有限（約 8～9 個月且包含單一大型回檔），命中率只供參考，不是預測機率；各規則可能有重疊。'
    return res


def calendar_flags(day):
    d = dt.date.fromisoformat(day); flags = []
    third_wed = [x for x in range(15, 22) if dt.date(d.year, d.month, x).weekday() == 2][0]
    third_fri = [x for x in range(15, 22) if dt.date(d.year, d.month, x).weekday() == 4][0]
    if d.day == third_wed: flags.append('台指期／選擇權月結算日（第 3 個週三）')
    elif d.weekday() == 2: flags.append('週三（台指選擇權週結算日）')
    if d.month in (3, 6, 9, 12) and d.day == third_fri: flags.append('FTSE 與台灣50指數季度調整生效日（第 3 個週五收盤）')
    nxt = d + dt.timedelta(days=1)
    last_bd = d.month in (2, 5, 8, 11) and (d.weekday() < 5 and (nxt.month != d.month or (d.weekday() == 4 and (d + dt.timedelta(days=3)).month != d.month)))
    if last_bd: flags.append('MSCI 指數調整生效日（2/5/8/11 月最後一個營業日）')
    if d.month in (3, 6, 9, 12) and d.day >= 24: flags.append('季底作帳期（季底前後）')
    if d.month == 12 and d.day >= 15: flags.append('年底作帳與結算期（12 月中下旬）')
    if d.month in (6, 7, 8, 9): flags.append('除權息旺季（多數公司 6～9 月除息，需留意指數除息點數影響）')
    return flags


# ───────── 摘要 ─────────
def window_stats(series, ns=(1, 5, 10, 20, 60), mode='sum'):
    """series: 按日期升序的數值（None 略過）。sum：期間合計；delta：期間變化（用於餘額）。"""
    out = {}
    for n in ns:
        w = [v for v in series[-n:] if v is not None]
        if len(w) < min(n, len(series)) or not w: out[f'{n}d'] = None; continue
        out[f'{n}d'] = {'value': round(sum(w), 2) if mode == 'sum' else round(series[-1] - series[-n - 1], 2) if len(series) > n and series[-n - 1] is not None else None, 'n_available': len(w), 'complete': len(series) >= n}
    return out


def summarize():
    ohlc = rjson(HIST / 'taiex_ohlc.json', {}); days = sorted(p.stem for p in FACTS.glob('*.json'))
    F = [rjson(FACTS / f'{d}.json') for d in days]; last = F[-1] if F else None
    out = {'schema': 1, 'generated_at': dt.datetime.now(TPE).strftime('%Y-%m-%d %H:%M'), 'facts_days': len(days), 'facts_range': [days[0], days[-1]] if days else None,
           'note': '所有數字由程式從官方資料計算；null＝官方尚未公布或查不到，不估算。n_available＜視窗天數表示事實檔天數不足。'}
    out['technical'] = technical(ohlc) if len(ohlc) > 30 else None
    out['calendar_flags'] = calendar_flags(days[-1]) if days else []
    get = lambda key, sub: [((f.get(key) or {}).get(sub) if f.get(key) else None) for f in F]
    fl = {k: get('flows', k) for k in ('foreign', 'trust', 'dealer', 'total')}
    out['flows'] = {'unit': '億元，買超為正', 'today': {k: v[-1] for k, v in fl.items()}, 'windows': {k: window_stats(v) for k, v in fl.items()}}
    mb = get('margin', 'balance'); oi = [f.get('tx_foreign_oi') for f in F]; tvv = [(f.get('taiex') or {}).get('turnover') for f in F]
    out['margin_balance'] = {'unit': '億元', 'today': mb[-1] if mb else None, 'change_windows': window_stats(mb, mode='delta')}
    out['tx_foreign_oi'] = {'unit': '口，淨空為負', 'today': oi[-1] if oi else None, 'change_windows': window_stats(oi, mode='delta')}
    out['turnover'] = {'unit': '億元', 'today': tvv[-1] if tvv else None, 'avg_windows': {f'{n}d': (round(sum(v for v in tvv[-n:] if v) / len([v for v in tvv[-n:] if v]), 1) if len([v for v in tvv[-n:] if v]) else None) for n in (5, 10, 20, 60)}}
    sb = get('sbl', 'balance_shares'); out['sbl'] = {'unit': '股（信用額度總量管制餘額加總）', 'today': sb[-1] if sb else None, 'change_windows': window_stats([None if v is None else v / 1e8 for v in sb], mode='delta'), 'change_unit': '億股'}
    fh = get('foreign_hold', 'foreign_value_ratio_pct'); out['foreign_hold_ratio_pct'] = {'today': fh[-1] if fh else None, 'change_windows': window_stats(fh, mode='delta'), 'note': '上市 4 位數普通股，以市值加權；不含 ETF'}
    # 六種資金情境旗標（程式只判斷是否成立並給數字；原因與意涵交給分析）
    if last and last.get('flows') and last.get('taiex'):
        tpct = out['technical']['returns_pct'].get('1d') if out['technical'] else None
        fo, tot = last['flows']['foreign'], last['flows']['total']; oi_d = (oi[-1] - oi[-2]) if len(oi) > 1 and oi[-1] is not None and oi[-2] is not None else None
        mch = (last.get('margin') or {}).get('change')
        out['flow_scenarios'] = {
            '外資買現貨且增加期貨空單': {'active': bool(fo > 0 and oi_d is not None and oi_d < 0), 'foreign_spot': fo, 'tx_oi_change': oi_d},
            '外資賣現貨且回補期貨空單': {'active': bool(fo < 0 and oi_d is not None and oi_d > 0), 'foreign_spot': fo, 'tx_oi_change': oi_d},
            '股價上漲但法人合計賣超': {'active': bool(tpct is not None and tpct > 0 and tot < 0), 'taiex_1d_pct': tpct, 'institutions_total': tot},
            '股價下跌但法人合計買超': {'active': bool(tpct is not None and tpct < 0 and tot > 0), 'taiex_1d_pct': tpct, 'institutions_total': tot},
            '股價上漲但融資增加': {'active': bool(tpct is not None and tpct > 0 and mch is not None and mch > 0), 'taiex_1d_pct': tpct, 'margin_change': mch},
            '股價創高但大戶持股下降': {'active': None, 'note': '大戶持股比例為集保週資料且為個股級，本程式未取得，資料不足'}}
    # 市場結構
    st = {}
    if last and last.get('breadth'):
        b = last['breadth']; st['breadth_today'] = b
    cl = rjson(HIST / 'closes_70d.json')
    if cl and len(cl['dates']) >= 21:
        def pct_above(n):
            tot = ab = 0
            for code, v in cl['closes'].items():
                w = v[-n:]
                if len(v) >= n and all(x is not None for x in w) and v[-1] is not None: tot += 1; ab += v[-1] > sum(w) / n
            return {'pct': round(ab / tot * 100, 1) if tot else None, 'n_stocks': tot}
        st['pct_above_ma20'] = pct_above(20); st['pct_above_ma60'] = pct_above(60) if len(cl['dates']) >= 60 else None
        nh = nl = tot = 0
        for code, v in cl['closes'].items():
            w = v[-20:]
            if len(v) >= 20 and all(x is not None for x in w): tot += 1; nh += v[-1] >= max(w); nl += v[-1] <= min(w)
        st['new_20d_high'] = nh; st['new_20d_low'] = nl; st['n_for_highlow'] = tot
    sec = (last or {}).get('sectors') or {}
    if sec:
        g = lambda n: (sec.get(n) or {}).get('pct')
        st['sectors_today_pct'] = {n: v['pct'] for n, v in sec.items()}
        st['spreads_pct_points'] = {'加權−未含電子': None if None in (g('發行量加權股價指數'), g('未含電子指數')) else round(g('發行量加權股價指數') - g('未含電子指數'), 2),
                                    '臺灣50−中型100': None if None in (g('臺灣50指數'), g('臺灣中型100指數')) else round(g('臺灣50指數') - g('臺灣中型100指數'), 2),
                                    '加權−等權重平均漲跌': None if not (last.get('breadth')) else round(g('發行量加權股價指數') - last['breadth']['ew_return_pct'], 2)}
    if last and last.get('foreign_hold') and len(F) > 1 and F[-2].get('foreign_hold') and last.get('2330') and F[-2].get('2330'):
        w_prev = F[-2]['foreign_hold']['w2330_pct'] / 100; r = (last['2330'] / F[-2]['2330'] - 1) * 100; tp = out['technical']['returns_pct']['1d']
        st['tsmc'] = {'weight_prev_day_pct_estimate': round(w_prev * 100, 1), 'return_pct': round(r, 2), 'contribution_pct_points_estimate': round(w_prev * r, 2),
                      'taiex_ex_tsmc_return_pct_estimate': round((tp - w_prev * r) / (1 - w_prev), 2), 'method': '權重＝台積電發行股數×收盤價÷4位數普通股總市值（發行量加權，前一日）；扣除台積電報酬＝(加權報酬−權重×台積電報酬)÷(1−權重)。估計值，與官方指數權重可能有小差距'}
    if st:
        t = out['technical']['returns_pct'].get('1d') if out['technical'] else None; sp = st.get('spreads_pct_points', {})
        hint = None
        if t is not None and sp.get('加權−未含電子') is not None:
            if t < -1 and sp['加權−未含電子'] < -0.8: hint = '權值／電子股領跌（加權明顯弱於未含電子）'
            elif t < -1 and abs(sp['加權−未含電子']) <= 0.8 and (st.get('breadth_today') or {}).get('down', 0) > 2 * (st.get('breadth_today') or {}).get('up', 1): hint = '全面性下跌（跌家數遠多於漲家數，且未含電子也同步下跌）'
            elif t > 1 and sp['加權−未含電子'] > 0.8: hint = '權值／電子股帶動上漲'
            elif abs(t) <= 1: hint = '指數變動不大，需看內部輪動'
        st['structure_hint'] = {'text': hint, 'rule': '規則判斷僅供參考：|加權−未含電子|>0.8 個百分點＝電子權值主導；漲跌比>2 倍＝全面性。最終判斷由分析決定'}
    out['structure'] = st
    # 國際市場：以「台股最近第 N 個交易日」為共同起算日，比較累積報酬、近 5 日、距 120 日高點回撤
    g = rjson(HIST / 'global_series.json', {})
    if out['technical'] and g:
        tday = sorted(ohlc)[-61] if len(ohlc) > 61 else sorted(ohlc)[0]; tt = {'加權指數(台)': [(d, ohlc[d][3]) for d in sorted(ohlc)]}
        stale = {}
        for sym, v in g.items():
            if v.get('series'): tt[v['name']] = [tuple(x) for x in v['series']]; stale[v['name']] = (v.get('stale'), v.get('expected_last'))
        otc = rjson(HIST / 'otc_index.json', {})
        if len(otc) > 30: tt['櫃買指數(官方)'] = sorted(otc.items()); stale['櫃買指數(官方)'] = (False, None)
        rows = []
        for name, s in tt.items():
            base = next((x for x in s if x[0] >= tday), None)
            if not base or len(s) < 6: continue
            hi = max(x[1] for x in s[-120:]); lastv = s[-1]
            rows.append({'name': name, 'stale': bool(stale.get(name, (False,))[0]), 'expected_last': (stale.get(name) or (0, None))[1], 'asof': lastv[0], 'last': lastv[1], 'since_start_pct': round((lastv[1] / base[1] - 1) * 100, 2), 'chg5d_pct': round((lastv[1] / s[-6][1] - 1) * 100, 2),
                         'drawdown_from_120d_high_pct': round((lastv[1] / hi - 1) * 100, 2), 'chg1d_pct': round((lastv[1] / s[-2][1] - 1) * 100, 2)})
        out['global'] = {'common_start': tday, 'rows': rows, 'note': '共同起算日＝台股最近第 60 個交易日；國際市場資料來自 Yahoo（非官方），只含已收盤日K；各市場收盤日期不同（asof）；stale=true 表示最後一根日K落後於預期交易日（Yahoo 缺漏或休市），該列不可當成最新值，需另以新聞查證或寫資料不足；殖利率與匯率列的是水準變化百分比，不是 bp'}
    out['warning_backtest'] = backtest_warnings(ohlc) if len(ohlc) > 100 else None
    wjson(REPO / 'docs' / 'market-facts.json', out, indent=1)
    return out


def trading_days_back(n, until):
    """往回找 n 個證交所交易日（用 FMTQIK 逐月）。until: YYYY-MM-DD"""
    d = dt.date.fromisoformat(until); got = set(); m = dt.date(d.year, d.month, 1)
    for _ in range(40):
        try: j = twse(f'afterTrading/FMTQIK?date={m:%Y%m%d}&response=json'); got |= {iso(r[0]) for r in j['data']}
        except ValueError: pass
        if len([x for x in got if x <= until]) >= n: break
        m = (m - dt.timedelta(days=1)).replace(day=1)
    return sorted(x for x in got if x <= until)[-n:]


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('cmd', choices=['backfill', 'daily', 'summarize', 'global']); ap.add_argument('--days', type=int, default=62); ap.add_argument('--date')
    a = ap.parse_args(); FACTS.mkdir(parents=True, exist_ok=True)
    today = dt.datetime.now(TPE).strftime('%Y-%m-%d')
    if a.cmd == 'backfill':
        months = []; m = (dt.date.fromisoformat(today).replace(day=1))
        for _ in range(max(15, a.days // 19 + 4)): months.append(f'{m:%Y%m}'); m = (m - dt.timedelta(days=1)).replace(day=1)
        refresh_taiex_ohlc(sorted(months)); refresh_otc(sorted(months)); print('加權指數與櫃買指數日K完成', flush=True)
        ds = trading_days_back(a.days, today)
        oi = tx_oi_map(ds[0], ds[-1]); print('台指期外資未平倉完成', len(oi), '天', flush=True)
        wjson(HIST / 'closes_70d.json', {'dates': [], 'closes': {}})   # 從最舊的一天開始重建滾動收盤價庫（覆寫，不刪檔）
        for i, d in enumerate(ds):
            recent = i >= len(ds) - 62
            f, closes = collect_day(d, heavy=i >= len(ds) - 5, sectors=recent, oi_map=oi, conc=recent)
            if closes: update_closes(d, closes)
            enrich_breadth(f); wjson(FACTS / f'{d}.json', f)
            print(d, '完成' if not f['missing'] else f'缺：{list(f["missing"])}', flush=True)
        update_global(); summarize(); print('回補完成')
    elif a.cmd == 'daily':
        day = dt.datetime.strptime(a.date, '%Y%m%d').strftime('%Y-%m-%d') if a.date else today
        cur = dt.date.fromisoformat(day); mm = sorted({f'{cur:%Y%m}', f'{(cur.replace(day=1) - dt.timedelta(days=1)):%Y%m}'}); refresh_taiex_ohlc(mm); refresh_otc(mm)
        f, closes = collect_day(day, heavy=True)
        if closes: update_closes(day, closes)
        enrich_breadth(f); wjson(FACTS / f'{day}.json', f)
        update_global(); summarize(); print(day, '完成' if not f['missing'] else f'缺：{f["missing"]}')
    elif a.cmd == 'global': update_global()
    else: summarize()


if __name__ == '__main__':
    main()
