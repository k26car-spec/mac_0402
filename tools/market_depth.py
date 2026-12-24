#!/usr/bin/env python3
"""大盤深度分析的「數字層」（V2.0 第 19～22 項）：指數還原與市場廣度、反彈品質、估值、未來事件時間軸。

  python3 tools/market_depth.py backfill --days 250   回補每日個股資料（可中斷後續跑，已存在的日期會略過）
  python3 tools/market_depth.py daily [--date YYYYMMDD]  收集當天資料並重建 docs/market-depth.json
  python3 tools/market_depth.py build                 只用既有資料重建 docs/market-depth.json

分工：數字與規則判定由本程式算（證交所官方資料）；需要查證新聞、政策文件、供應鏈的推理由雲端 AI 做。
所有「分類」只是依規則的描述，未經回測與樣本外驗證，不得單獨提升正式風險警報等級；資料不足一律標「資料不足」，不推算。
"""
import argparse, datetime as dt, json, math, re, statistics, sys
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import market_facts as MF

REPO = Path(__file__).resolve().parent.parent
HIST = REPO / 'docs' / 'analysis-history'
DEPTH = HIST / 'depth'
OUT = REPO / 'docs' / 'market-depth.json'
TOPN = 60
COMMON = MF.COMMON


def rj(p, d=None): return json.loads(p.read_text()) if p.exists() else d


def _num(s):
    try: return float(str(s).replace(',', ''))
    except ValueError: return None


# ───────── 每日個股資料收集 ─────────
def collect_depth(day):
    ymd = day.replace('-', '')
    b = MF.twse(f'afterTrading/BWIBBU_d?date={ymd}&selectType=ALL&response=json')
    if b.get('date') != ymd: raise ValueError('本益比檔日期不符（官方尚未公布）')
    q = MF.twse(f'fund/MI_QFIIS?date={ymd}&selectType=ALLBUT0999&response=json')
    if q.get('date') != ymd: raise ValueError('外資持股檔日期不符（官方尚未公布）')
    i_iss = q['fields'].index('發行股數'); shares = {r[0]: _num(r[i_iss]) for r in q['data'] if COMMON.match(r[0])}
    f = b['fields']; ic, iy, ip, ib = f.index('收盤價'), f.index('殖利率(%)'), f.index('本益比'), f.index('股價淨值比')
    rows = []
    for r in b['data']:
        c = r[0]
        if not COMMON.match(c) or c not in shares or not shares[c]: continue
        close = _num(r[ic])
        if not close: continue
        rows.append({'code': c, 'name': r[1].strip(), 'shares': shares[c], 'close': close, 'cap': shares[c] * close, 'pe': _num(r[ip]), 'pb': _num(r[ib]), 'yld': _num(r[iy])})
    if len(rows) < 500: raise ValueError('個股筆數異常偏少')
    cap_total = sum(x['cap'] for x in rows)
    pe_rows = [x for x in rows if x['pe'] and x['pe'] > 0]; pb_rows = [x for x in rows if x['pb'] and x['pb'] > 0]; y_rows = [x for x in rows if x['yld'] is not None]
    cap_pe = sum(x['cap'] for x in pe_rows); earn = sum(x['cap'] / x['pe'] for x in pe_rows)
    cap_pb = sum(x['cap'] for x in pb_rows); book = sum(x['cap'] / x['pb'] for x in pb_rows)
    cap_y = sum(x['cap'] for x in y_rows); div = sum(x['cap'] * x['yld'] / 100 for x in y_rows)
    top = sorted(rows, key=lambda x: -x['cap'])[:TOPN]
    return {'date': day, 'n_stocks': len(rows), 'cap_total': round(cap_total), 'top': [[x['code'], x['name'], int(x['shares']), x['close']] for x in top],
            'val': {'pe': round(cap_pe / earn, 2) if earn else None, 'pb': round(cap_pb / book, 3) if book else None, 'yield_pct': round(div / cap_y * 100, 3) if cap_y else None,
                    'cap_pe': round(cap_pe), 'earn_total': round(earn), 'cap_pb': round(cap_pb), 'book_total': round(book),
                    'pe_coverage_pct': round(cap_pe / cap_total * 100, 1), 'n_pe': len(pe_rows), 'n_loss_or_na': len(rows) - len(pe_rows)}}


def load_depth():
    return {p.stem: rj(p) for p in sorted(DEPTH.glob('*.json'))}


def cmd_backfill(n_days):
    DEPTH.mkdir(parents=True, exist_ok=True)
    ds = MF.trading_days_back(n_days, dt.datetime.now(ZoneInfo('Asia/Taipei')).strftime('%Y-%m-%d'))
    for d in ds:
        p = DEPTH / f'{d}.json'
        if p.exists(): continue
        try: MF.wjson(p, collect_depth(d)); print(d, '完成', flush=True)
        except Exception as e: print(d, '缺：', str(e)[:60], flush=True)
    print('回補完成', flush=True)



# ───────── 第20項：指數還原與市場廣度 ─────────
INDUSTRY_SKIP = ('發行量加權股價指數', '未含金融指數', '未含電子指數', '未含金融電子指數', '臺灣50指數', '臺灣中型100指數', '小型股300指數', '寶島股價指數')


def decompose(D, ohlc, F, day):
    od = sorted(ohlc); ds = sorted(D)
    if day not in ohlc or day not in D: return {'error': f'{day} 缺指數或個股資料，無法還原', 'data_gap': True}
    j = od.index(day)
    if j == 0: return {'error': '沒有前一個交易日', 'data_gap': True}
    pday = od[j - 1]; pc, c = ohlc[pday][3], ohlc[day][3]; chg = c - pc; pct = chg / pc * 100
    out = {'date': day, 'taiex_close': c, 'taiex_change_pts': round(chg, 2), 'taiex_return_pct': round(pct, 2), 'near_flat': abs(pct) < 0.3}
    if pday not in D: out['contribution_error'] = f'缺前一交易日 {pday} 的個股資料，無法計算貢獻點數（不推算）'
    else:
        dp, dn = D[pday], D[day]; today_close = {x[0]: x[3] for x in dn['top']}; con = []
        for code, name, sh, cl_prev in dp['top']:
            cl = today_close.get(code)
            if cl is None: continue
            w = sh * cl_prev / dp['cap_total']; r = cl / cl_prev - 1; con.append({'code': code, 'name': name, 'weight_pct': round(w * 100, 2), 'return_pct': round(r * 100, 2), 'points': round(pc * w * r, 1)})
        if len(con) >= 10:
            t5, t10 = sum(x['points'] for x in con[:5]), sum(x['points'] for x in con[:10]); ts = next((x for x in con if x['code'] == '2330'), None)
            out.update({'top10': con[:10], 'top5_points': round(t5, 1), 'top10_points': round(t10, 1), 'top5_weight_pct': round(sum(x['weight_pct'] for x in con[:5]), 1), 'top10_weight_pct': round(sum(x['weight_pct'] for x in con[:10]), 1),
                        'rest_points_estimate': round(chg - t10, 1), 'tsmc_points': ts['points'] if ts else None, 'tsmc_weight_pct': ts['weight_pct'] if ts else None})
            if not out['near_flat']:
                out['tsmc_share_pct'] = round(ts['points'] / chg * 100, 1) if ts else None; out['top5_share_pct'] = round(t5 / chg * 100, 1); out['top10_share_pct'] = round(t10 / chg * 100, 1); out['rest_share_pct'] = round((chg - t10) / chg * 100, 1)
            else: out['share_note'] = '指數近平盤（|漲跌|<0.3%），貢獻占比會失真，只列點數'
            out['method'] = '貢獻點數＝前一日指數×(前一日市值權重×當日個股報酬)；權重＝發行股數×收盤價÷4位數普通股總市值（估算，與官方權重可能有小差距）；其餘貢獻＝實際指數漲跌點數−前十大估算貢獻（含估算誤差）'
        else: out['contribution_error'] = '前十大權值股資料不足'
    f = F.get(day) or {}; br = f.get('breadth') or {}; otc = f.get('otc') or {}
    out['otc_pct'] = otc.get('pct'); out['equal_weight_pct'] = br.get('ew_return_pct'); out['median_pct'] = br.get('ew_median_pct')
    out['up'], out['down'], out['flat'] = br.get('up'), br.get('down'), br.get('flat')
    out['pct_above_ma20'], out['pct_above_ma60'] = br.get('pct_above_ma20'), br.get('pct_above_ma60'); out['new_20d_high'], out['new_20d_low'] = br.get('new_20d_high'), br.get('new_20d_low')
    sec = f.get('sectors') or {}; ind = {k: v['pct'] for k, v in sec.items() if k not in INDUSTRY_SKIP and isinstance(v, dict) and v.get('pct') is not None}
    out['sector_spread_pp'] = round(max(ind.values()) - min(ind.values()), 2) if len(ind) >= 5 else None
    out['sector_best'] = max(ind.items(), key=lambda x: x[1]) if ind else None; out['sector_worst'] = min(ind.items(), key=lambda x: x[1]) if ind else None
    # 規則分類（描述性，未經驗證，不得單獨升級風險）
    need = [out['up'], out['down'], out['equal_weight_pct'], out['median_pct'], out['otc_pct']]
    if any(v is None for v in need): out['classification'] = {'primary': '資料不足', 'also': [], 'evidence': ['廣度、等權重、中位數或櫃買資料缺漏，不自行推算']}; out['data_gap'] = True; return out
    us = out['up'] / max(1, out['up'] + out['down']); tp, ew, md, ot = pct, out['equal_weight_pct'], out['median_pct'], out['otc_pct']
    ts10 = out.get('top10_share_pct'); nh, nl = out['new_20d_high'], out['new_20d_low']; m20 = out['pct_above_ma20']
    ev = {}
    if tp > 0 and us >= 0.65 and ew > 0.5 and md > 0 and ot > 0 and (m20 is None or m20 >= 60): ev['全面性多頭'] = [f'上漲家數占 {us * 100:.0f}%', f'等權重 {ew:+.2f}%、中位數 {md:+.2f}%、櫃買 {ot:+.2f}%']
    if tp < 0 and us <= 0.25 and ew < -1 and md < 0 and ot < 0: ev['全面性空頭'] = [f'上漲家數僅占 {us * 100:.0f}%（漲 {out["up"]}／跌 {out["down"]}）', f'等權重 {ew:+.2f}%、中位數 {md:+.2f}%、櫃買 {ot:+.2f}%']
    if tp > 0 and ((ts10 is not None and ts10 >= 70) or tp - ew >= 1) and us < 0.6: ev['權值股集中上漲'] = [f'加權 {tp:+.2f}% 高於等權重 {ew:+.2f}%', f'前十大貢獻占漲幅 {ts10}%' if ts10 is not None else '前十大貢獻占比不適用']
    if tp > 0 and (us < 0.5 or md < 0 or (nh is not None and nl is not None and nl > nh)): ev['指數上漲但市場內部轉弱'] = [f'上漲家數占 {us * 100:.0f}%、中位數 {md:+.2f}%' + (f'、創新低 {nl} 家>創新高 {nh} 家' if nh is not None and nl is not None and nl > nh else '')]
    if tp < 0 and (us > 0.5 or md > 0): ev['指數下跌但市場內部改善'] = [f'上漲家數占 {us * 100:.0f}%、中位數 {md:+.2f}%']
    if ew - tp >= 0.7 and ot > tp and us >= 0.6: ev['中小型股行情'] = [f'等權重 {ew:+.2f}% 優於加權 {tp:+.2f}%、櫃買 {ot:+.2f}%']
    if abs(tp) < 1.0 and (out['sector_spread_pp'] or 0) >= 3 and 0.4 <= us <= 0.6: ev['產業輪動'] = [f'類股漲跌差距 {out["sector_spread_pp"]} 個百分點，上漲家數占 {us * 100:.0f}%']
    order = ['全面性多頭', '全面性空頭', '權值股集中上漲', '指數上漲但市場內部轉弱', '指數下跌但市場內部改善', '中小型股行情', '產業輪動']; hit = [k for k in order if k in ev]
    out['classification'] = {'primary': hit[0] if hit else '無明確類型（混合）', 'also': hit[1:], 'evidence': ev[hit[0]] if hit else [f'加權 {tp:+.2f}%、等權重 {ew:+.2f}%、上漲家數占 {us * 100:.0f}%'], 'all_evidence': ev,
                             'caveat': '規則分類是描述，未經回測驗證；需與前十大貢獻、產業與新聞對照，AI 要說明與其他證據的矛盾'}
    return out


# ───────── 第19項：估值 ─────────
def pct_rank(vals, x):
    s = sorted(vals); return round(sum(1 for v in s if v <= x) / len(s) * 100, 1)


def quantile(vals, q):
    s = sorted(vals); return s[min(len(s) - 1, int(q * (len(s) - 1)))]


def valuation(D, ohlc, tnx_series):
    ds = sorted(D)
    if len(ds) < 2: return {'error': '個股資料不足', 'data_gap': True}
    last = ds[-1]; v = D[last]['val']; hist = [D[d]['val'] for d in ds if D[d]['val'].get('pe')]
    out = {'date': last, 'n_history_days': len(ds), 'pe': v['pe'], 'pb': v['pb'], 'yield_pct': v['yield_pct'], 'pe_coverage_pct': v['pe_coverage_pct'],
           'method': '加權本益比＝Σ市值÷Σ(市值÷個股本益比)，只含本益比為正的個股（虧損公司排除，覆蓋市值比見 pe_coverage_pct）；淨值比、殖利率同樣用市值加權；個股本益比為證交所公布的近四季盈餘口徑。這是自行加總的估算，不是證交所官方大盤本益比。'}
    enough = len(hist) >= 60
    for key in ('pe', 'pb', 'yield_pct'):
        series = [h[key] for h in hist if h.get(key)]
        out[key + '_percentile'] = pct_rank(series, v[key]) if enough and v.get(key) else None
        if enough: out[key + '_p25_p50_p75'] = [round(quantile(series, q), 3) for q in (0.25, 0.5, 0.75)]
    tds250 = [d for d in sorted(ohlc) if d <= last][-250:]; miss = [d for d in tds250 if d not in D]; out['history_missing_days_of_last_250'] = len(miss)
    if not enough: out['percentile_note'] = f'歷史只有 {len(hist)} 個交易日（<60），不顯示百分位'
    else: out['percentile_note'] = f'百分位只涵蓋這 {len(hist)} 個交易日（約一年），不是長期歷史百分位' + (f'；近250個交易日中有 {len(miss)} 天缺檔，百分位可能偏誤' if miss else '')
    # 漲跌成因拆解（以本益比有效股的市值與盈餘合計為代理）
    dec = {}; tds = [d for d in sorted(ohlc) if d <= last]          # 用真實交易日對齊，缺檔就說資料不足，不拿不連續的檔案硬算
    for n in (20, 60):
        if len(tds) <= n: dec[str(n)] = {'error': '交易日資料不足', 'data_gap': True}; continue
        bd = tds[-1 - n]
        if bd not in D: dec[str(n)] = {'error': f'缺 {n} 個交易日前（{bd}）的個股資料，不推算', 'data_gap': True}; continue
        a, b = D[bd]['val'], v
        price = b['cap_pe'] / a['cap_pe'] - 1; earn = b['earn_total'] / a['earn_total'] - 1; mult = (1 + price) / (1 + earn) - 1
        dec[str(n)] = {'from': bd, 'price_change_pct': round(price * 100, 2), 'earnings_effect_pct': round(earn * 100, 2), 'valuation_multiple_effect_pct': round(mult * 100, 2),
                       'note': '價格≈盈餘×本益比。盈餘效應＝近四季合計盈餘變化（含新季財報更新），倍數效應＝本益比變化；市場流動性、風險溢酬、情緒籌碼沒有官方可拆的數字，只能由 AI 以證據定性描述，不得編數字'}
    out['decomposition'] = dec
    pe = v['pe']; ey = 100 / pe
    out['earnings_yield_pct'] = round(ey, 2)
    out['implied_growth'] = {'formula': '隱含長期成長率 g ≈ 要求報酬率 r − 盈餘殖利率（假設盈餘永續成長、全數配發）；只是比較用的粗估，結果完全取決於假設的 r', 'by_required_return_pct': {str(r): round(r - ey, 2) for r in (7, 8, 9)}}
    if enough:
        s = [h['pe'] for h in hist]; out['valuation_shrink_if_pe_returns_to'] = {'25百分位': round((quantile(s, .25) / pe - 1) * 100, 1), '中位數': round((quantile(s, .5) / pe - 1) * 100, 1), 'note': '假設盈餘不變，本益比回到該水位的指數跌（負）或漲（正）幅'}
    od = sorted(ohlc); c = ohlc[od[-1]][3]; hi = max(ohlc[d][3] for d in od[-60:])
    out['repair_to_60d_high'] = {'price_gain_needed_pct': round((hi / c - 1) * 100, 1), 'equals_earnings_growth_needed_at_constant_pe_pct': round((hi / c - 1) * 100, 1), 'pe_needed_at_constant_earnings': round(pe * hi / c, 2)}
    if tnx_series:
        us = dict(tnx_series); latest = tnx_series[-1]; out['us10y_pct'] = latest[1]; out['us10y_date'] = latest[0]
        out['equity_risk_premium_proxy_pct'] = round(ey - latest[1], 2); out['erp_note'] = '盈餘殖利率減美國10年期公債殖利率，只是風險溢酬的粗略代理（非台灣公債口徑）'
    out['not_available'] = ['市場預期獲利（分析師預估）與實際獲利差距：官方資料沒有，AI 要用公開來源查證並標來源，查不到就寫資料不足', '景氣循環股的正常化獲利：需產業資料，程式不提供，AI 以股價淨值比與供需資料補充並標明']
    out['pb_note'] = '景氣循環股（航運、鋼鐵、塑化、面板、記憶體等）應搭配股價淨值比、正常化獲利與供需判斷，不可只看本益比'
    return out


# ───────── 第21項：反彈品質與反轉確認 ─────────
CLASSES = {'A': '跌深技術性反彈', 'B': '空單回補行情', 'C': '消息面反彈', 'D': '權值股集中反彈', 'E': '築底初期', 'F': '趨勢反轉候選', 'G': '多頭反轉確認'}


def rebound(S, F, dec, regime, open_risks):
    """S: market_regime.Series。回傳反彈檢查結果；沒有反彈時 active=False。"""
    import market_regime as MR
    k = S.n - 1; c, pc = S.c[k], S.c[k - 1]; ret = (c / pc - 1) * 100
    drop5 = min(S.c[j] / max(S.c[max(0, j - 20):j + 1]) - 1 for j in range(k - 5, k))
    out = {'date': S.days[k], 'today_return_pct': round(ret, 2), 'drawdown_before_pct': round(drop5 * 100, 2),
           'trigger': '當日漲幅≥+1.0% 且前5日內曾自20日高回落≥5%', 'rule_note': '單日上漲不得判為趨勢反轉；F、G 類需連續兩日以上證據。分類只是規則描述，未經回測驗證，不得單獨提升風險警報等級。'}
    out['active'] = bool(ret >= 1.0 and drop5 <= -0.05)
    if not out['active']: out['reason'] = '今日未符合反彈觸發條件（需漲≥1.0% 且前5日曾自20日高回落≥5%）'; return out
    days = sorted(F); fl = lambda d: (F.get(d) or {}); last3 = [d for d in days if d <= S.days[k]][-3:]
    ck = []
    def add(i, text, ok, val):
        res = '待AI查證' if ok == 'ai' else {True: '符合', False: '不符合', None: '資料不足／不適用'}[ok]
        ck.append({'id': i, 'check': text, 'result': res, 'value': val})
    # 1 收復前一日跌幅
    r1 = (pc / S.c[k - 2] - 1) * 100
    if r1 < 0: add(1, '是否收復前一日跌幅', (c - pc) >= (S.c[k - 2] - pc), f'前一日 {r1:+.2f}%（{S.c[k - 2] - pc:,.0f} 點），今日 {ret:+.2f}%（{c - pc:+,.0f} 點）')
    else: add(1, '是否收復前一日跌幅', None, f'前一日上漲 {r1:+.2f}%，不適用')
    # 2 收復前波重要支撐：近10日內「收盤跌破當時前20日最低」的最近一次，其被跌破的價位
    broken = None
    for j in range(k - 1, max(21, k - 11), -1):
        lv = min(S.l[j - 20:j])
        if S.c[j] < lv: broken = (S.days[j], lv); break
    if broken: add(2, '是否收復前波重要支撐', c >= broken[1], f'近10日 {broken[0]} 收盤跌破前20日低 {broken[1]:,.0f}，今日收盤 {c:,.0f}')
    else: add(2, '是否收復前波重要支撐', None, '近10日沒有收盤跌破前20日低，不適用')
    # 3 成交量配合
    a5 = sum(S.v[k - 5:k]) / 5; add(3, '成交量是否配合', S.v[k] >= a5 and S.v[k] > S.v[k - 1], f'今日 {S.v[k]:,.0f} 億；前5日均額 {a5:,.0f} 億；前一日 {S.v[k - 1]:,.0f} 億')
    # 4 上漲家數明顯增加
    b = fl(S.days[k]).get('breadth') or {}; bp = fl(S.days[k - 1]).get('breadth') or {}
    if b.get('up') is not None and b.get('down'):
        us = b['up'] / max(1, b['up'] + b['down']); ups = (bp['up'] / max(1, bp['up'] + bp['down'])) if bp.get('up') is not None else None
        add(4, '上漲家數是否明顯增加', us >= 0.6 and (ups is None or us - ups >= 0.10), f'今日上漲家數占 {us * 100:.0f}%（漲 {b["up"]}／跌 {b["down"]}）' + (f'；前一日 {ups * 100:.0f}%' if ups is not None else ''))
    else: add(4, '上漲家數是否明顯增加', None, '廣度資料缺')
    # 5 櫃買同步
    o = (fl(S.days[k]).get('otc') or {}).get('pct'); add(5, '櫃買指數是否同步轉強', None if o is None else (o >= ret and o > 0), '櫃買資料缺' if o is None else f'櫃買 {o:+.2f}%、加權 {ret:+.2f}%')
    # 6 外資現貨連續買超
    fo = [(fl(d).get('flows') or {}).get('foreign') for d in last3]
    if all(x is not None for x in fo) and len(fo) == 3: add(6, '外資現貨是否持續買超', all(x > 0 for x in fo), '近3日外資買賣超（億元）：' + '、'.join(f'{x:+.1f}' for x in fo))
    else: add(6, '外資現貨是否持續買超', None, '外資資料不足3日')
    # 7 外資期貨淨空單同步下降
    oi = [fl(d).get('tx_foreign_oi') for d in last3]
    if all(x is not None for x in oi) and len(oi) == 3: add(7, '外資期貨淨空單是否同步下降', oi[-1] > oi[-2], '近3日台指期外資淨部位（口）：' + '、'.join(f'{x:+,}' for x in oi))
    else: add(7, '外資期貨淨空單是否同步下降', None, '期貨資料不足3日')
    # 8 融資是否異常增加（無異常＝符合）
    m1, m0 = (fl(S.days[k]).get('margin') or {}).get('balance'), (fl(S.days[k - 1]).get('margin') or {}).get('balance')
    if m1 and m0: g = (m1 / m0 - 1) * 100; add(8, '融資是否沒有異常增加', g <= 0.5, f'融資餘額單日 {g:+.2f}%（{m0:,.0f}→{m1:,.0f} 億）；門檻：單日增加>0.5% 視為異常')
    else: add(8, '融資是否沒有異常增加', None, '融資資料缺')
    # 9 領跌產業同步止跌：前5日跌幅最大的三個類股，今日是否上漲
    prev_days = [d for d in days if d <= S.days[k - 1]][-5:]
    if len(prev_days) == 5 and all(fl(d).get('sectors') for d in prev_days + [S.days[k]]):
        sec = lambda d: {n: v['pct'] for n, v in fl(d)['sectors'].items() if n not in INDUSTRY_SKIP and isinstance(v, dict) and v.get('pct') is not None}
        cum = {}
        for d in prev_days:
            for n, x in sec(d).items(): cum[n] = cum.get(n, 0) + x
        worst = sorted(cum, key=cum.get)[:3]; tod = sec(S.days[k]); up_n = sum(1 for n in worst if (tod.get(n) or 0) > 0)
        add(9, '領跌產業是否同步止跌', up_n >= 2, '前5日累計跌幅最大三類股今日：' + '、'.join(f'{n} {tod.get(n, float("nan")):+.2f}%' for n in worst))
    else: add(9, '領跌產業是否同步止跌', None, '類股資料不足')
    # 10 原始利空是否解除（AI 與風險清單）
    add(10, '原始利空是否解除', 'ai', f'風險追蹤清單目前未解除項目 {len(open_risks)} 項：' + ('、'.join(open_risks[:5]) if open_risks else '（清單尚空或全數解除，仍需 AI 查證原始利空）') + '；未取得充分證據前不得自行解除')
    # 11 布林通道中軌（MA20）收復
    m20 = S.ma[20][k]; add(11, '布林通道中軌（MA20）是否收復', c > m20, f'收盤 {c:,.0f}；MA20 {m20:,.0f}')
    # 12 突破後回測守穩：近6日內曾由 MA20 下方站上，之後最低價未跌回 MA20 下方 1% 以上
    cross = next((j for j in range(k - 1, k - 7, -1) if S.c[j] > S.ma[20][j] and S.c[j - 1] <= S.ma[20][j - 1]), None)
    if cross is None or cross == k: add(12, '突破後是否回測守穩', None, '尚無「突破MA20後回測」可判斷')
    else: add(12, '突破後是否回測守穩', min(S.l[cross + 1:k + 1]) >= S.ma[20][k] * 0.99, f'{S.days[cross]} 站上MA20，之後最低 {min(S.l[cross + 1:k + 1]):,.0f}；MA20 {S.ma[20][k]:,.0f}')
    out['checks'] = ck
    appl = [x for x in ck if x['result'] in ('符合', '不符合')]; ok = sum(1 for x in appl if x['result'] == '符合')
    out['score'] = {'passed': ok, 'applicable': len(appl), 'unknown_or_ai': len(ck) - len(appl), 'note': '資料不足或需AI查證的項目不計入符合，也不視為不符合；不得因缺資料而判定風險解除'}
    # 分類：每類列支持與反對證據
    chk = {x['id']: x['result'] for x in ck}; code = (regime.get('state') or {}).get('code'); m60 = S.ma[60][k]; s20 = S.ma[20][k] / S.ma[20][k - 5] - 1
    rs = MR.rsi(S.c, k); hi60 = max(S.c[k - 59:k + 1]); from_hi = c / hi60 - 1
    sup = {x: [] for x in CLASSES}; ag = {x: [] for x in CLASSES}
    if from_hi <= -0.08: sup['A'].append(f'距60日高 {from_hi * 100:.1f}%，屬跌深')
    if rs is not None and rs < 40: sup['A'].append(f'RSI14 {rs:.0f}（偏低）')
    if ok <= len(appl) / 2: sup['A'].append(f'12項中適用的 {len(appl)} 項僅 {ok} 項符合，品質偏弱')
    if chk.get(3) == '符合' and chk.get(4) == '符合': ag['A'].append('量能與上漲家數都配合，不只是純技術反彈')
    o7 = [x for x in oi if x is not None]
    if len(o7) == 3 and o7[-1] - o7[-2] >= 3000: sup['B'].append(f'台指期外資淨部位單日增加 {o7[-1] - o7[-2]:,} 口（淨空單縮小）')
    if len(fo) == 3 and fo[-1] is not None and fo[-1] <= 0: sup['B'].append(f'外資現貨當日 {fo[-1]:+.1f} 億，沒有現貨買盤')
    if len(fo) == 3 and all(x is not None and x > 0 for x in fo): ag['B'].append('外資現貨連 3 日買超，不只是期貨回補')
    sup['C'].append('需 AI 用新聞或公告佐證「利多消息→當日反彈」，程式無法判定；未取得證據前不得歸為此類')
    ts10 = dec.get('top10_share_pct')
    if ts10 is not None and ts10 >= 70: sup['D'].append(f'前十大權值股貢獻占漲幅 {ts10}%')
    if dec.get('equal_weight_pct') is not None and ret - dec['equal_weight_pct'] >= 1: sup['D'].append(f'加權 {ret:+.2f}% 高於等權重 {dec["equal_weight_pct"]:+.2f}%')
    if chk.get(4) == '符合': ag['D'].append('上漲家數占多數，不是只靠少數權值股')
    lows3 = min(S.l[k - 2:k + 1]) > min(S.l[k - 12:k - 2]) if k > 13 else False
    if lows3: sup['E'].append('近3日低點高於前10日低點（未再創新低）')
    if S.ma[5][k] > S.ma[5][k - 1]: sup['E'].append('MA5 已止跌上彎')
    nl = (dec.get('new_20d_low'), dec.get('new_20d_high'))
    if nl[0] is not None and nl[1] is not None and nl[0] > nl[1]: ag['E'].append(f'創20日新低 {nl[0]} 家仍多於創新高 {nl[1]} 家')
    up2 = S.c[k] > S.c[k - 1] > S.c[k - 2]
    if c > m20: sup['F'].append('收盤站回 MA20（布林中軌）')
    if chk.get(3) == '符合': sup['F'].append('成交量配合')
    if chk.get(4) == '符合': sup['F'].append('上漲家數明顯增加')
    if len(fo) == 3 and all(x is not None and x > 0 for x in fo): sup['F'].append('外資現貨連3日買超')
    if chk.get(5) == '符合': sup['F'].append('櫃買同步轉強')
    if c <= m20: ag['F'].append('收盤仍在 MA20 之下')
    if s20 < 0: ag['F'].append('MA20 仍下彎')
    if not up2: ag['F'].append('尚未連續兩日上漲')
    if code in ('yellow', 'green'): ag['F'].append(f'程式燈號仍是{regime["state"]["label"]}')
    if c > m60: sup['G'].append('收盤站上 MA60')
    if s20 > 0: sup['G'].append('MA20 向上')
    if ok >= 9: sup['G'].append(f'適用檢查 {ok}/{len(appl)} 項符合')
    if code in ('yellow', 'green'): ag['G'].append(f'程式燈號是{regime["state"]["label"]}，尚未回到多頭結構')
    if c <= m60: ag['G'].append('收盤仍在 MA60 之下')
    if ok < 9: ag['G'].append(f'符合項目只有 {ok}，未達 9 項')
    elig = {'G': code in ('orange', 'red') and c > m60 and s20 > 0 and ok >= 9, 'F': c > m20 and up2}
    sc = {x: (len(sup[x]) - len(ag[x]) if elig.get(x, True) else -99) for x in CLASSES}
    cands = [x for x in 'ABDEFG' if sc[x] > -99]; best = max(cands, key=lambda x: (sc[x], -ord(x)))  # 同分取較保守（字母較前）
    if sc[best] <= 0: best = 'A'
    out['classes'] = {x: {'name': CLASSES[x], 'supporting': sup[x], 'against': ag[x], 'eligible': elig.get(x, True)} for x in CLASSES}
    out['primary_class'] = {'code': best, 'name': CLASSES[best], 'basis': '依各類支持與反對證據數相減，同分取較保守類別；F／G 有門檻（見 eligible）。C 類只能由 AI 以新聞證據另行指定。'}
    out['conservative_rule'] = '單日上漲不得判為趨勢反轉；推測中的資金動機不得寫成事實'
    return out


# ───────── 第22項：未來事件與風險時間軸 ─────────
SUPPLEMENT = HIST / 'holidays_supplement.json'


def regroup(cache):
    """把快取依「資料列本身的年份」重新分組（證交所 API 會忽略 queryYear，舊版曾把 2027 年表標成 2026）。"""
    seen = {}
    for rows in cache.values():
        for r in rows: seen[r[0]] = r
    out = {}
    for d in sorted(seen): out.setdefault(d[:4], []).append(seen[d])
    return out


def load_holidays(years=None):
    """證交所休市表 API 一律回傳「目前公布的那一年」（忽略 queryYear），所以只呼叫一次，依資料年份分組保存；
    API 沒有的休市日（例如已過期年份）靠 holidays_supplement.json（附公告出處）補充。"""
    p = HIST / 'holidays.json'; raw = rj(p, {}); cache = regroup(raw); ch = cache != raw        # 舊檔若是錯誤分組，順便改寫
    try:
        j = MF.jget('https://www.twse.com.tw/rwd/zh/holidaySchedule/holidaySchedule?response=json')
        if j.get('stat') == 'ok' and j.get('data'):
            new = regroup({'x': j['data']})
            for y, rows in new.items():
                if cache.get(y) != rows: cache[y] = rows; ch = True
    except Exception: pass
    if ch or not p.exists(): MF.wjson(p, cache)
    return cache


def supplement_dates():
    """人工補充、附公告出處的休市日（官方 API 沒涵蓋的年份）。"""
    return set((rj(SUPPLEMENT, {}) or {}).keys())


def closed_dates(hol):
    out = set(supplement_dates())
    for rows in hol.values():
        for d, name, desc in rows:
            txt = name + desc
            if ('開始交易' in name or '最後交易' in name) and '放假' not in desc: continue
            if '放假' in desc or '無交易' in txt or '休市' in txt: out.add(d)
    return out


def prev_trading(d, closed):
    while d.weekday() >= 5 or d.isoformat() in closed: d -= dt.timedelta(days=1)
    return d


def calendar(as_of):
    base = dt.date.fromisoformat(as_of); hol = load_holidays(sorted({base.year, base.year + 1})); closed = closed_dates(hol)
    tdays = []; d = base
    while len(tdays) < 70 and (d - base).days < 130:
        d += dt.timedelta(days=1)
        if d.weekday() < 5 and d.isoformat() not in closed: tdays.append(d)
    idx = {x: i + 1 for i, x in enumerate(tdays)}; end = base + dt.timedelta(days=90); ev = []
    def push(date, name, cat, conf, note=''):
        if not (base < date <= end): return
        ev.append({'date': date.isoformat(), 'name': name, 'category': cat, 'confidence': conf, 'trading_days_ahead': idx.get(date), 'calendar_days_ahead': (date - base).days, 'note': note})
    d = base + dt.timedelta(days=1)
    while d <= end:
        if d.weekday() == 2:                                      # 週三：台指選擇權週結算（遇休市提前一個交易日）
            ds = prev_trading(d, closed); third = (d.day - 1) // 7 == 2
            push(ds, '期貨／月選擇權結算日（每月第三個週三）' if third else '台指選擇權週結算日', '期貨結算', '官方契約規格（遇休市提前）', '結算日前後波動與成交量可能放大' if third else '')
        d += dt.timedelta(days=1)
    for m in range(base.month, base.month + 5):
        y, mm = base.year + (m - 1) // 12, (m - 1) % 12 + 1
        push(dt.date(y, mm, 10), f'{mm}月 上市櫃公司上月營收法定公布期限', '月營收', '法定期限（每月10日前）')
        if mm in (3, 5, 8, 11):
            lim = {3: (31, '年度財報（上一年）'), 5: (15, '第一季財報'), 8: (14, '第二季財報'), 11: (14, '第三季財報')}[mm]; push(dt.date(y, mm, lim[0]), f'{lim[1]}法定公布期限', '財報', '法定期限')
        if mm in (2, 5, 8, 11):
            last = (dt.date(y, mm, 28) + dt.timedelta(days=4)); last = last.replace(day=1) - dt.timedelta(days=1)
            push(prev_trading(last, closed), 'MSCI 季度指數審查生效日（月底最後營業日，規律推算）', 'ETF／指數調整', '規律推算，需查證官方公告', '被動資金可能在收盤前後集中調整')
        if mm in (3, 6, 9, 12):
            fri = [x for x in (dt.date(y, mm, i) for i in range(1, 29)) if x.weekday() == 4][2]; push(fri, 'FTSE 季度審查生效日（第三個週五收盤後，規律推算）', 'ETF／指數調整', '規律推算，需查證官方公告')
            thu = [x for x in (dt.date(y, mm, i) for i in range(1, 29)) if x.weekday() == 3][2]; push(thu, '中央銀行理監事會（季度，規律推算）', '央行利率決策', '規律推算，需查證官方公告', '利率與匯率政策')
    # 休市與連續假期
    runs = []; d = base + dt.timedelta(days=1); cur = []
    while d <= end + dt.timedelta(days=10):
        if d.weekday() >= 5 or d.isoformat() in closed: cur.append(d)
        else:
            if len(cur) >= 3 and any(x.isoformat() in closed for x in cur): runs.append(cur)
            cur = []
        d += dt.timedelta(days=1)
    long_hol = None
    for r in runs:
        lt = prev_trading(r[0] - dt.timedelta(days=1), closed); ft = r[-1] + dt.timedelta(days=1); rset = {x.isoformat() for x in r}
        names = sorted({nm for rows in hol.values() for hd, nm, ds in rows if hd in rset and '無交易' not in nm})
        push(lt, f'連續休市前最後交易日（休市 {len(r)} 天：{r[0].isoformat()}～{r[-1].isoformat()}）', '連續假期', '官方休市日', '休市期間海外市場與外部事件仍會發生，復市當天有跳空風險')
        info = {'last_trading_day_before': lt.isoformat(), 'first_trading_day_after': ft.isoformat(), 'closed_days': len(r), 'closed_range': [r[0].isoformat(), r[-1].isoformat()], 'holiday_names': names, 'trading_days_until_last_day': idx.get(lt)}
        if long_hol is None and (idx.get(lt) or 99) <= 10: long_hol = info
    year_end = dt.date(base.year, 12, 31); push(prev_trading(year_end, closed), '年度最後交易日（年底作帳／結算）', '年底效應', '官方休市日推算')
    ev.sort(key=lambda x: x['date'])
    buckets = {}
    for e in ev:
        td, cd = e['trading_days_ahead'], e['calendar_days_ahead']
        b = next((f'{n}個交易日' for n in (1, 3, 5, 10, 20) if td is not None and td <= n), None) or next((f'{n}天' for n in (30, 60, 90) if cd <= n), '90天')
        buckets.setdefault(b, []).append(e)
    return {'as_of': as_of, 'events': ev, 'by_horizon': buckets, 'long_holiday_within_10_trading_days': long_hol,
            'note': '這裡只列「日期可由規則或官方休市表確定」的事件；政策期限、關稅談判、晶片管制、法說會、FOMC、經濟數據、產業報價等需由 AI 查證官方文件後補進 insight.timeline。標示「規律推算，需查證」的日期不是官方確認'}


# ───────── 彙整 ─────────
def build(today=None):
    import market_regime as MR
    ohlc = rj(HIST / 'taiex_ohlc.json', {}); F = {p.stem: rj(p) for p in (HIST / 'facts').glob('*.json')}; D = load_depth()
    regime = rj(REPO / 'docs' / 'market-regime.json', {}); od = sorted(ohlc); day = today or od[-1]
    S = MR.Series({d: ohlc[d] for d in od if d <= day})
    gl = (rj(HIST / 'global_series.json', {}).get('^TNX') or {}).get('series') or []
    reg = rj(HIST / 'risk_register.json', {'items': []}); open_risks = [x['title'] for x in reg.get('items', []) if x.get('current_status') != '風險解除']
    dec = decompose(D, ohlc, F, day); val = valuation({k: v for k, v in D.items() if k <= day}, ohlc, [(a, b) for a, b in gl if a <= day]) if D else {'error': '尚無個股資料', 'data_gap': True}
    rb = rebound(S, F, dec if 'error' not in dec else {}, regime, open_risks); cal = calendar(day)
    major = []
    pct = dec.get('taiex_return_pct')
    if pct is not None and abs(pct) >= 2: major.append(f'加權指數單日 {pct:+.2f}%（≥2%）')
    sb, sw = dec.get('sector_best'), dec.get('sector_worst')
    if sw and sw[1] <= -4: major.append(f'{sw[0]} 單日 {sw[1]:+.2f}%（≤−4%）')
    if sb and sb[1] >= 4: major.append(f'{sb[0]} 單日 {sb[1]:+.2f}%（≥+4%）')
    gaps = []
    for k, v in (('index_decomposition', dec), ('valuation', val)):
        if v.get('data_gap') or v.get('error') or v.get('contribution_error'): gaps.append(f'{k}：' + str(v.get('error') or v.get('contribution_error') or '部分資料缺'))
    return {'generated_at': dt.datetime.now(ZoneInfo('Asia/Taipei')).strftime('%Y-%m-%d %H:%M'), 'as_of': day, 'index_decomposition': dec, 'valuation': val, 'rebound': rb, 'calendar': cal,
            'major_event_required': {'required': bool(major), 'reasons': major, 'rule': '程式偵測到大幅波動時，AI 必須在 insight 提供重大事件情境推演與供應鏈傳導分析（至少各一項）；沒有大幅波動時若仍有政策、關稅、管制等事件，也應提供'},
            'data_gaps': gaps, 'caveat': '分類與估算只是依規則的描述，未經回測與樣本外驗證，不得單獨提升正式風險警報等級；資料不足不得視為沒有風險。'}


def cmd_daily(ymd):
    day = dt.datetime.strptime(ymd, '%Y%m%d').strftime('%Y-%m-%d') if ymd else dt.datetime.now(ZoneInfo('Asia/Taipei')).strftime('%Y-%m-%d')
    DEPTH.mkdir(parents=True, exist_ok=True)
    try: MF.wjson(DEPTH / f'{day}.json', collect_depth(day)); print(day, '個股資料完成')
    except Exception as e: print(day, '個股資料缺：', str(e)[:80])


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('cmd', choices=['backfill', 'daily', 'build']); ap.add_argument('--days', type=int, default=250); ap.add_argument('--date'); a = ap.parse_args()
    if a.cmd == 'backfill': cmd_backfill(a.days); return
    if a.cmd == 'daily': cmd_daily(a.date)
    res = build(); OUT.write_text(json.dumps(res, ensure_ascii=False, separators=(',', ':')))
    d, r, v = res['index_decomposition'], res['rebound'], res['valuation']
    print(f"{res['as_of']} 指數還原：{(d.get('classification') or {}).get('primary')}｜估值 PE {v.get('pe')}（百分位 {v.get('pe_percentile')}）｜反彈觸發：{r.get('active')}｜重大事件必填：{res['major_event_required']['required']}｜資料缺口 {len(res['gaps'] if 'gaps' in res else res['data_gaps'])} 項")


if __name__ == '__main__':
    main()
