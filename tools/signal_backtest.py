#!/usr/bin/env python3
"""預警有效性與組合訊號回測（技術面、法人籌碼、融資、期貨、市場廣度）。

  python3 tools/signal_backtest.py run     讀 docs/analysis-history/facts 與 taiex_ohlc.json，輸出 docs/signal-backtest.json

防過度擬合設計：
 1. 所有訊號規則事先固定（本檔 SIGNALS 清單），不依回測結果調整；百分位門檻只用「當天以前」的資料（擴張窗口），不偷看未來。
 2. 時間序切分：前 60%＝樣本內，後 40%＝樣本外；樣本內與樣本外之間隔離 20 個交易日（embargo），避免結果窗口跨界洩漏。
 3. 每個訊號都與「市場基準發生率」比較（lift＝命中率÷基準率）。低於基準的訊號不得單獨作為風險升級依據。
 4. 只有「樣本內與樣本外都優於基準、樣本外統計顯著、樣本數足夠」才標為已驗證；其餘只能當輔助，不得自動提高決策權重。
 5. 同時揭露預先登記的測試總數（多重比較風險）。結果只描述歷史，不是預測。
結果定義：不利事件＝訊號日起 h 個交易日內，最低價相對訊號日收盤的最大回撤 ≤ −1×(過去60日日報酬標準差)×√h。"""
import json, math, statistics, bisect, datetime as dt
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parent.parent
HIST = REPO / 'docs' / 'analysis-history'
OUT = REPO / 'docs' / 'signal-backtest.json'
HORIZONS = (1, 3, 5, 10, 20)
PRIMARY_H = 5
K_SIGMA = 1.0
EMBARGO = 20
IS_FRAC = 0.6
EPISODE_GAP = 5          # 訊號連續出現時，間隔 5 個交易日以上才算新的一次（去叢集）
MIN_EP = 12              # 驗證所需最少獨立次數（樣本內、樣本外各自）
LIFT_MIN = 1.15
P_MAX = 0.10


def rj(p, d=None): return json.loads(p.read_text()) if p.exists() else d


# ───────── 特徵表（時間軸＝加權指數日K，所有欄位依交易日對齊，缺值＝None）─────────
def build(ohlc, facts):
    days = sorted(ohlc); n = len(days)
    o = [ohlc[d][0] for d in days]; h = [ohlc[d][1] for d in days]; l = [ohlc[d][2] for d in days]; c = [ohlc[d][3] for d in days]; tv = [ohlc[d][4] for d in days]
    g = lambda fn: [fn(facts.get(d)) if facts.get(d) else None for d in days]
    def safe(f, *keys):
        for k in keys:
            if f is None or not isinstance(f, dict): return None
            f = f.get(k)
        return f
    T = {'days': days, 'n': n, 'o': o, 'h': h, 'l': l, 'c': c, 'tv': tv,
         'foreign': g(lambda f: safe(f, 'flows', 'foreign')), 'trust': g(lambda f: safe(f, 'flows', 'trust')), 'total': g(lambda f: safe(f, 'flows', 'total')),
         'margin': g(lambda f: safe(f, 'margin', 'balance')), 'oi': g(lambda f: f.get('tx_foreign_oi')),
         'up': g(lambda f: safe(f, 'breadth', 'up')), 'down': g(lambda f: safe(f, 'breadth', 'down')), 'ew': g(lambda f: safe(f, 'breadth', 'ew_return_pct')),
         'pct20': g(lambda f: safe(f, 'breadth', 'pct_above_ma20')), 'has_facts': [d in facts for d in days]}
    return T


def sma_at(x, k, n):
    if k + 1 < n: return None
    w = x[k - n + 1:k + 1]
    return None if any(v is None for v in w) else sum(w) / n


class Pct:
    """擴張窗口百分位：只用「當天以前」的值，不偷看未來。"""
    def __init__(self, q, min_n=60): self.q, self.min_n, self.s = q, min_n, []
    def thr(self):
        if len(self.s) < self.min_n: return None
        return self.s[max(0, int(self.q * (len(self.s) - 1)))]
    def push(self, v):
        if v is not None: bisect.insort(self.s, v)


# ───────── 訊號（原子＋組合）。每個函式回傳 True／False／None（None＝資料不足，視為未啟動並計入資料不足）─────────
ATOMIC = [
    ('T1', '技術', '跌破20日線', '收盤由20日線之上跌到20日線之下'),
    ('T2', '技術', '連續3日收跌', '連續3天收盤低於前一日'),
    ('T3', '技術', '創20日新高但量縮', '收盤創20日新高，但成交金額低於5日均額'),
    ('T4', '技術', '跌破前20日最低', '收盤低於前20日最低價'),
    ('T5', '技術', '均線轉空排列', '5日<10日<20日均線（當天首次出現）'),
    ('I1', '法人', '外資連續3日賣超', '外資現貨連續3天賣超'),
    ('I2', '法人', '三大法人連續3日賣超', '三大法人合計連續3天賣超'),
    ('I3', '法人', '價漲但法人合計賣超', '指數上漲但三大法人合計賣超（背離）'),
    ('I4', '法人', '外資5日累計賣超處於歷史最重10%', '外資5日累計買賣超低於自身過去分布的第10百分位'),
    ('M1', '融資', '融資增加但指數走弱', '融資餘額5日增加超過1%，同時指數5日下跌'),
    ('M2', '融資', '融資創20日高且指數在月線下', '融資餘額創20日新高，同時收盤低於20日線'),
    ('F1', '期貨', '外資淨空單快速擴大', '台指期外資淨部位5日變動低於自身過去分布的第10百分位（空單加碼）'),
    ('F2', '期貨', '外資淨空單處於歷史最重10%', '台指期外資淨部位低於自身過去分布的第10百分位'),
    ('B1', '廣度', '價漲但下跌家數多於上漲家數', '指數上漲，但下跌家數多於上漲家數（廣度背離）'),
    ('B2', '廣度', '站上月線家數比例低於40%', '站上20日線的普通股比例低於40%'),
    ('B3', '廣度', '權值股獨撐', '加權指數漲幅比等權重平均高1個百分點以上（領漲集中在少數權值股）'),
]
COMBOS = [
    ('C1', '組合', '跌破月線＋法人賣超', 'T1 且（I1 或 I2）'),
    ('C2', '組合', '融資增加走弱＋法人賣超', 'M1 且 I2'),
    ('C3', '組合', '期貨空單擴大＋外資賣現貨', 'F1 且 I1'),
    ('C4', '組合', '廣度背離＋量縮新高', 'B1 且 T3'),
    ('C5', '組合', '站上月線比例低＋跌破月線', 'B2 且 T1'),
    ('C6', '組合', '至少2類訊號同時出現', '技術、法人、融資、期貨、廣度五類中，至少2類當天有任一訊號'),
    ('C7', '組合', '至少3類訊號同時出現', '五類中至少3類當天有任一訊號'),
    ('C8', '組合', '至少4類訊號同時出現', '五類中至少4類當天有任一訊號'),
]
SIGNALS = ATOMIC + COMBOS


def compute_signals(T):
    n, c, h, l, o, tv = T['n'], T['c'], T['h'], T['l'], T['o'], T['tv']
    S = {sid: [None] * n for sid, *_ in SIGNALS}
    p_i4, p_f1, p_f2 = Pct(0.10), Pct(0.10), Pct(0.10)
    ma = lambda x, k, m: sma_at(x, k, m)
    for k in range(n):
        has = T['has_facts'][k]
        # 技術（只用 OHLC，永遠可算，只要回看夠）
        m20, m20p = ma(c, k, 20), ma(c, k - 1, 20) if k else None
        S['T1'][k] = None if (m20 is None or m20p is None) else (c[k] < m20 and c[k - 1] >= m20p)
        S['T2'][k] = None if k < 3 else (c[k] < c[k - 1] < c[k - 2] < c[k - 3])
        m5v = ma(tv, k, 5)
        S['T3'][k] = None if (k < 20 or m5v is None) else (c[k] >= max(c[k - 19:k + 1]) and tv[k] < m5v)
        S['T4'][k] = None if k < 21 else (c[k] < min(l[k - 20:k]))
        m5, m10 = ma(c, k, 5), ma(c, k, 10)
        if None in (m5, m10, m20): S['T5'][k] = None
        else:
            now = m5 < m10 < m20; m5p, m10p, m20p2 = ma(c, k - 1, 5), ma(c, k - 1, 10), ma(c, k - 1, 20)
            S['T5'][k] = None if None in (m5p, m10p, m20p2) else (now and not (m5p < m10p < m20p2))
        # 法人
        fo, tot, tr = T['foreign'], T['total'], T['trust']
        S['I1'][k] = (None if (k < 2 or None in (fo[k], fo[k - 1], fo[k - 2])) else (fo[k] < 0 and fo[k - 1] < 0 and fo[k - 2] < 0)) if has else None
        S['I2'][k] = (None if (k < 2 or None in (tot[k], tot[k - 1], tot[k - 2])) else (tot[k] < 0 and tot[k - 1] < 0 and tot[k - 2] < 0)) if has else None
        S['I3'][k] = (None if (k < 1 or tot[k] is None) else (c[k] > c[k - 1] and tot[k] < 0)) if has else None
        s5 = None if (k < 4 or any(v is None for v in fo[k - 4:k + 1])) else sum(fo[k - 4:k + 1])
        thr = p_i4.thr(); S['I4'][k] = None if (s5 is None or thr is None) else (s5 <= thr); p_i4.push(s5)
        # 融資
        mg = T['margin']
        S['M1'][k] = (None if (k < 5 or mg[k] is None or mg[k - 5] is None) else (mg[k] / mg[k - 5] - 1 > 0.01 and c[k] < c[k - 5])) if has else None
        S['M2'][k] = (None if (k < 19 or any(v is None for v in mg[k - 19:k + 1]) or m20 is None) else (mg[k] >= max(mg[k - 19:k + 1]) and c[k] < m20)) if has else None
        # 期貨
        oi = T['oi']
        d5 = None if (k < 5 or oi[k] is None or oi[k - 5] is None) else oi[k] - oi[k - 5]
        thr = p_f1.thr(); S['F1'][k] = None if (d5 is None or thr is None) else (d5 <= thr); p_f1.push(d5)
        lv = oi[k]; thr = p_f2.thr(); S['F2'][k] = None if (lv is None or thr is None) else (lv <= thr); p_f2.push(lv)
        # 廣度
        up, dn, ew, p20 = T['up'][k], T['down'][k], T['ew'][k], T['pct20'][k]
        S['B1'][k] = (None if (k < 1 or up is None or dn is None) else (c[k] > c[k - 1] and dn > up)) if has else None
        S['B2'][k] = None if p20 is None else (p20 < 40)
        S['B3'][k] = (None if (k < 1 or ew is None) else ((c[k] / c[k - 1] - 1) * 100 - ew >= 1.0)) if has else None
    # 組合
    A = lambda sid, k: S[sid][k]
    cats = {'技術': ['T1', 'T2', 'T3', 'T4', 'T5'], '法人': ['I1', 'I2', 'I3', 'I4'], '融資': ['M1', 'M2'], '期貨': ['F1', 'F2'], '廣度': ['B1', 'B2', 'B3']}
    def land(*v):
        if any(x is False for x in v): return False
        if any(x is None for x in v): return None
        return True
    def lor(*v):
        if any(x is True for x in v): return True
        if any(x is None for x in v): return None
        return False
    for k in range(n):
        S['C1'][k] = land(A('T1', k), lor(A('I1', k), A('I2', k))); S['C2'][k] = land(A('M1', k), A('I2', k)); S['C3'][k] = land(A('F1', k), A('I1', k))
        S['C4'][k] = land(A('B1', k), A('T3', k)); S['C5'][k] = land(A('B2', k), A('T1', k))
        # 類別數：只在五類資料都可判斷時計算；某類全為 None → 該類視為資料不足，整體以 None 處理（不假設沒有訊號）
        known, cnt = True, 0
        for cat, ids in cats.items():
            vals = [A(i, k) for i in ids]
            if all(v is None for v in vals): known = False
            elif any(v is True for v in vals): cnt += 1
        for sid, th in (('C6', 2), ('C7', 3), ('C8', 4)): S[sid][k] = (cnt >= th) if known else (True if cnt >= th else None)
    return S


# ───────── 結果與統計 ─────────
def outcomes(T):
    n, c, l = T['n'], T['c'], T['l']
    rets = [None] + [c[i] / c[i - 1] - 1 for i in range(1, n)]
    sigma = [None] * n
    for k in range(n):
        w = rets[max(1, k - 59):k + 1]
        if len([x for x in w if x is not None]) >= 30: sigma[k] = statistics.pstdev([x for x in w if x is not None])
    O = {}
    for hh in HORIZONS:
        o = [None] * n
        for k in range(n - hh):
            if sigma[k] is None: continue
            mdd = min(l[k + 1:k + hh + 1]) / c[k] - 1; thr = K_SIGMA * sigma[k] * math.sqrt(hh)
            lead = next((j for j in range(1, hh + 1) if l[k + j] <= c[k] * (1 - thr)), None)
            o[k] = {'ret': c[k + hh] / c[k] - 1, 'mdd': min(0.0, mdd), 'adverse': mdd <= -thr, 'lead': lead}
        O[hh] = o
    return O


def binom_tail(x, n, p):
    """P(X ≥ x)，X~Binomial(n,p)。"""
    if n == 0: return None
    if p <= 0: return 1.0 if x <= 0 else 0.0
    if p >= 1: return 1.0
    return min(1.0, sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(x, n + 1)))


def wilson(x, n, z=1.96):
    if n == 0: return None
    ph = x / n; d = 1 + z * z / n; ctr = (ph + z * z / (2 * n)) / d; w = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / d
    return [round(max(0, ctr - w) * 100, 1), round(min(1, ctr + w) * 100, 1)]


def stats(idx, sig, O, hh):
    rows = [k for k in idx if O[hh][k] is not None]
    if not rows: return None
    adv = [O[hh][k]['adverse'] for k in rows]; base = sum(adv) / len(rows)
    sd = [k for k in rows if sig[k] is True]
    unknown = sum(1 for k in rows if sig[k] is None)
    r = {'n_days': len(rows), 'n_signal_days': len(sd), 'n_unknown_days': unknown, 'base_rate_pct': round(base * 100, 1),
         'mean_ret_all_pct': round(statistics.mean(O[hh][k]['ret'] for k in rows) * 100, 2), 'mean_mdd_all_pct': round(statistics.mean(O[hh][k]['mdd'] for k in rows) * 100, 2)}
    if not sd: return {**r, 'n_episodes': 0}
    last = -10 ** 9; eps = []
    for k in sd:
        if k - last > EPISODE_GAP: eps.append(k)
        last = k
    hits = [k for k in sd if O[hh][k]['adverse']]; ep_hits = sum(O[hh][k]['adverse'] for k in eps)
    rets = [O[hh][k]['ret'] for k in sd]; mdds = [O[hh][k]['mdd'] for k in sd]; leads = [O[hh][k]['lead'] for k in hits if O[hh][k]['lead'] is not None]
    total_adv = sum(adv); hit = len(hits) / len(sd)
    r.update({'n_episodes': len(eps), 'hit_rate_pct': round(hit * 100, 1), 'hit_rate_ci95': wilson(len(hits), len(sd)), 'false_alarm_rate_pct': round((1 - hit) * 100, 1),
              'miss_rate_pct': round((1 - len(hits) / total_adv) * 100, 1) if total_adv else None, 'lift': round(hit / base, 2) if base > 0 else None,
              'episode_hit_rate_pct': round(ep_hits / len(eps) * 100, 1), 'episode_p_value': round(binom_tail(ep_hits, len(eps), base), 3),
              'avg_lead_days': round(statistics.mean(leads), 1) if leads else None,
              'mean_ret_pct': round(statistics.mean(rets) * 100, 2), 'median_ret_pct': round(statistics.median(rets) * 100, 2), 'pct_negative_ret': round(sum(1 for x in rets if x < 0) / len(rets) * 100, 1),
              'mean_mdd_pct': round(statistics.mean(mdds) * 100, 2)})
    return r


def classify(is_s, oos_s, all_s):
    """已驗證／低於基準／未驗證。主要視野 PRIMARY_H。"""
    if not all_s or all_s.get('n_signal_days', 0) == 0: return '無訊號樣本', '歷史上沒有出現過，無法驗證'
    la = all_s.get('lift')
    if la is not None and la < 1.0: return '低於基準', f'整體命中率低於市場基準（lift {la}），不得單獨作為風險升級依據'
    if not is_s or not oos_s or is_s.get('n_episodes', 0) < MIN_EP or oos_s.get('n_episodes', 0) < MIN_EP:
        return '未驗證', f'獨立發生次數不足（需樣本內、樣本外各至少 {MIN_EP} 次；實際 {is_s.get("n_episodes", 0) if is_s else 0}／{oos_s.get("n_episodes", 0) if oos_s else 0}）'
    li, lo, p = is_s.get('lift'), oos_s.get('lift'), oos_s.get('episode_p_value')
    if lo is not None and lo < 1.0: return '低於基準', f'樣本外命中率低於市場基準（lift {lo}），不得單獨作為風險升級依據'
    if li is not None and lo is not None and li >= LIFT_MIN and lo >= LIFT_MIN and p is not None and p <= P_MAX:
        return '已驗證', f'樣本內 lift {li}、樣本外 lift {lo}、樣本外 p={p}，均優於基準'
    return '未驗證', f'效果不穩定或不顯著（樣本內 lift {li}、樣本外 lift {lo}、樣本外 p={p}）'


def run(ohlc=None, facts=None, today_idx=None):
    ohlc = ohlc if ohlc is not None else rj(HIST / 'taiex_ohlc.json', {})
    if facts is None:
        facts = {p.stem: rj(p) for p in (HIST / 'facts').glob('*.json')}
    T = build(ohlc, facts); S = compute_signals(T); O = outcomes(T)
    U = [k for k in range(T['n']) if T['has_facts'][k]]
    if len(U) < 80: return {'error': f'事實資料只有 {len(U)} 天，不足以回測', 'n_facts_days': len(U)}
    split = U[int(IS_FRAC * len(U))]
    IS = [k for k in U if k < split and k + EMBARGO < split]; OOS = [k for k in U if k >= split]
    out = {'generated_at': dt.datetime.now(ZoneInfo('Asia/Taipei')).strftime('%Y-%m-%d %H:%M'),
           'period': [T['days'][U[0]], T['days'][U[-1]]], 'n_days': len(U), 'split_date': T['days'][split], 'embargo_days': EMBARGO,
           'in_sample': [T['days'][IS[0]], T['days'][IS[-1]]] if IS else None, 'out_of_sample': [T['days'][OOS[0]], T['days'][OOS[-1]]] if OOS else None,
           'horizons': list(HORIZONS), 'primary_horizon': PRIMARY_H,
           'adverse_definition': f'訊號日起 h 個交易日內，最低價相對訊號日收盤的最大回撤 ≤ −{K_SIGMA}×(過去60日日報酬標準差)×√h',
           'rules': {'validated': f'樣本內與樣本外 lift 均 ≥{LIFT_MIN}、樣本外獨立次數與樣本內獨立次數各 ≥{MIN_EP}、樣本外 p ≤{P_MAX}', 'below_base': '整體或樣本外 lift < 1：不得單獨作為風險升級依據',
                     'unvalidated': '其餘：只能當輔助觀察，不得自動提高決策權重'},
           'n_preregistered_tests': len(SIGNALS),
           'multiple_testing_note': f'預先登記 {len(SIGNALS)} 個訊號、{len(HORIZONS)} 個期間，純屬偶然也可能有少數結果看起來顯著；因此要求樣本內外同向、樣本外顯著且次數足夠才算已驗證。',
           'caveat': '歷史樣本僅約 %d 個交易日、可能只涵蓋單一行情循環；已驗證不代表未來有效，只代表在這段歷史中穩定優於市場基準。' % len(U)}
    base = {}
    for hh in HORIZONS:
        r = {'all': stats(U, [None] * T['n'], O, hh), 'in_sample': stats(IS, [None] * T['n'], O, hh), 'out_of_sample': stats(OOS, [None] * T['n'], O, hh)}
        base[str(hh)] = {k: ({kk: vv for kk, vv in v.items() if kk in ('n_days', 'base_rate_pct', 'mean_ret_all_pct', 'mean_mdd_all_pct')} if v else None) for k, v in r.items()}
    out['market_base'] = base
    lastk = today_idx if today_idx is not None else U[-1]
    sigs = []
    for sid, cat, name, definition in SIGNALS:
        per = {}
        for hh in HORIZONS:
            per[str(hh)] = {'all': stats(U, S[sid], O, hh), 'in_sample': stats(IS, S[sid], O, hh), 'out_of_sample': stats(OOS, S[sid], O, hh)}
        pp = per[str(PRIMARY_H)]; status, why = classify(pp['in_sample'], pp['out_of_sample'], pp['all'])
        a = S[sid][lastk]
        sigs.append({'id': sid, 'category': cat, 'name': name, 'definition': definition, 'kind': 'combo' if sid.startswith('C') else 'atomic', 'active_today': a, 'status': status, 'status_reason': why,
                     'can_escalate_alone': status == '已驗證', 'per_horizon': per})
    out['signals'] = sigs
    act = [s for s in sigs if s['active_today'] is True]; unk = [s['id'] for s in sigs if s['active_today'] is None]
    out['today'] = {'date': T['days'][lastk], 'active': [{'id': s['id'], 'name': s['name'], 'category': s['category'], 'status': s['status']} for s in act],
                    'active_validated': [s['id'] for s in act if s['status'] == '已驗證'], 'active_below_base': [s['id'] for s in act if s['status'] == '低於基準'],
                    'unknown_signal_ids': unk, 'n_unknown': len(unk),
                    'data_gap_note': ('有 %d 個訊號今天因資料不足無法判斷：資料不足不得視為風險解除，必須降低判斷信心。' % len(unk)) if unk else ''}
    return out


def main():
    res = run()
    OUT.write_text(json.dumps(res, ensure_ascii=False, separators=(',', ':')))
    if 'error' in res: print('回測未執行：', res['error']); return
    c = {}
    for s in res['signals']: c[s['status']] = c.get(s['status'], 0) + 1
    print(f"回測完成：{res['period'][0]}～{res['period'][1]}（{res['n_days']} 天），樣本外自 {res['split_date']}；訊號狀態 {c}；今天啟動：{[a['id'] for a in res['today']['active']]}；資料不足：{res['today']['n_unknown']} 個")


if __name__ == '__main__':
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == 'run' or len(sys.argv) == 1: main()
