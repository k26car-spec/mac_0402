#!/usr/bin/env python3
"""大盤五種狀態燈號（網站與本機共用的唯一判斷標準）＋操作條件＋高檔反轉預警與獲利保護。

  python3 tools/market_regime.py run     讀 docs/analysis-history/taiex_ohlc.json，輸出 docs/market-regime.json

設計原則
 1. 燈號只由「價格與成交金額」的客觀規則決定（加權指數日K：收盤、均線、前高低、成交金額）。標準事先固定、不依回測結果調整。
 2. 法人、融資、廣度等「未驗證訊號」只列為輔助證據，不能單獨升降燈號或預警級別（見 signal-backtest.json 的驗證狀態）。
 3. 為避免單日劇烈波動就翻燈，燈號需連續 CONFIRM 個交易日出現相同原始判定才切換（對應「2~5 個交易日連續驗證」原則）。
 4. 所有價位與量能條件都由程式用當天資料算出具體數字；AI 與本機提示詞只能引用，不可自行改標準。

五種狀態（台股紅漲綠跌）
  red    🔴 強勢多頭｜續抱、觀察加碼機會   收盤>MA5>MA10>MA20>MA60，MA20 向上，距60日高≤5%，且高檔反轉預警<2級
  orange 🟠 多頭震盪｜續抱、提高警覺       收盤>MA60 且 MA20 向上，但未達強勢多頭（排列未齊、回檔、或高檔反轉預警≥2級）
  white  ⚪ 方向不明｜等待確認             收盤>MA60 但 MA20 走平或下彎，且收盤仍在 MA20 之上；或其他無法歸類的整理
  yellow 🟡 趨勢轉弱｜保護獲利、評估減碼   收盤<MA60，或（收盤<MA20 且（MA20 下彎或收盤跌破前20日最低））；但未達空頭確認
  green  🟢 空頭確認｜降低曝險、評估退出   收盤<MA60、MA20<MA60 且 MA60 下彎
"""
import json, math, datetime as dt
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parent.parent
HIST = REPO / 'docs' / 'analysis-history'
OUT = REPO / 'docs' / 'market-regime.json'
CONFIRM = 2
WINDOWS = (20, 60, 120, 250)

STATE = {'red': ('🔴', '強勢多頭', '續抱、觀察加碼機會'), 'orange': ('🟠', '多頭震盪', '續抱、提高警覺'), 'white': ('⚪', '方向不明', '等待確認'),
         'yellow': ('🟡', '趨勢轉弱', '保護獲利、評估減碼'), 'green': ('🟢', '空頭確認', '降低曝險、評估退出')}
RANK = {'green': 0, 'yellow': 1, 'white': 2, 'orange': 3, 'red': 4}          # 越大越偏多
# 與 market-analysis.json 的 risk_level（正常／觀察／警戒／高風險 四級）的允許對照，避免兩套說法互相矛盾
RISK_OK = {'red': ('正常', '觀察', '低'), 'orange': ('觀察', '警戒', '低', '中'), 'white': ('觀察', '警戒', '中'),
           'yellow': ('警戒', '高風險', '中', '高'), 'green': ('高風險', '警戒', '高')}
TOP = {0: ('無', '沒有高檔反轉訊號'), 1: ('觀察', '高檔出現警訊，先把停利線上移，不必動作'), 2: ('預警', '開始保護獲利：減碼約 1/3，剩餘部位停利線上移'),
       3: ('確認', '反轉已確認：再減碼至 1/3 以下或退出，不再加碼')}


def rj(p, d=None): return json.loads(p.read_text()) if p.exists() else d


def sma(x, k, n):
    if k + 1 < n: return None
    w = x[k - n + 1:k + 1]
    return None if any(v is None for v in w) else sum(w) / n


def rsi(c, k, n=14):
    if k < n: return None
    g = l = 0.0
    for i in range(1, n + 1): d = c[i] - c[i - 1]; g += max(d, 0); l += max(-d, 0)
    ag, al = g / n, l / n
    for i in range(n + 1, k + 1):
        d = c[i] - c[i - 1]; ag = (ag * (n - 1) + max(d, 0)) / n; al = (al * (n - 1) + max(-d, 0)) / n
    return 100.0 if al == 0 else 100 - 100 / (1 + ag / al)


class Series:
    def __init__(self, ohlc):
        self.days = sorted(ohlc)
        self.o, self.h, self.l, self.c, self.v = ([ohlc[d][i] for d in self.days] for i in range(5))
        self.n = len(self.days)
        self.ma = {m: [sma(self.c, k, m) for k in range(self.n)] for m in (5, 10, 20, 60, 120)}
        self.va = {m: [sma(self.v, k, m) for k in range(self.n)] for m in (5, 20)}

    def hi60(self, k):                                  # 近60日最高收盤與其位置
        s = max(0, k - 59); seg = self.c[s:k + 1]; m = max(seg); return m, s + seg.index(m)


def raw_state(S, k, top_level):
    c = S.c[k]; m5, m10, m20, m60 = (S.ma[m][k] for m in (5, 10, 20, 60))
    if None in (m5, m10, m20, m60) or k < 65: return None, ['資料不足（需至少 65 個交易日）']
    s20 = m20 / S.ma[20][k - 5] - 1; s60 = m60 / S.ma[60][k - 5] - 1
    hi, _ = S.hi60(k); dd = c / hi - 1; low20 = min(S.l[k - 20:k])
    why = [f'收盤 {c:,.0f}；MA5 {m5:,.0f}／MA10 {m10:,.0f}／MA20 {m20:,.0f}／MA60 {m60:,.0f}', f'MA20 五日變動 {s20 * 100:+.2f}%、MA60 五日變動 {s60 * 100:+.2f}%、距60日高 {dd * 100:+.1f}%']
    if c < m60 and m20 < m60 and s60 < 0: return 'green', why + ['收盤<MA60、MA20<MA60 且 MA60 下彎＝空頭確認']
    if c < m60: return 'yellow', why + ['收盤跌破 MA60（但 MA60 或 MA20 尚未同步轉空）']
    if c < m20 and (s20 <= 0 or c < low20): return 'yellow', why + ['收盤<MA20 且（MA20 下彎或跌破前20日最低）']
    if c > m5 > m10 > m20 > m60 and s20 > 0 and dd >= -0.05 and top_level < 2: return 'red', why + ['多頭排列、MA20 向上、距高≤5%、高檔反轉預警<2級']
    if s20 > 0: return 'orange', why + ['收盤>MA60 且 MA20 向上，但未達強勢多頭條件（排列未齊／回檔／高檔反轉預警≥2級）']
    return 'white', why + ['收盤>MA60 但 MA20 走平或下彎，趨勢方向不明']


def top_reversal(S, k):
    """高檔反轉預警：近15日內創60日新高時才啟動；只用價格與成交金額。回傳 (級別, 觸發清單, 自高點回落%, 高點日, 距高點天數)。"""
    if k < 65: return 0, [], None, None, None
    hi, hk = S.hi60(k); age = k - hk; dd = S.c[k] / hi - 1
    if age > 40 or (age > 15 and dd > -0.03): return (3 if dd <= -0.08 else 0), ([f'自60日高回落 {dd * 100:.1f}%'] if dd <= -0.08 else []), dd, S.days[hk], age
    trig = []; peak = []
    for j in range(max(0, hk - 5), min(k, hk + 3) + 1):                 # 高點前後的量價警訊
        a5, a20 = S.va[5][j], S.va[20][j]
        if a5 and S.c[j] >= max(S.c[max(0, j - 59):j + 1]) and S.v[j] < a5: peak.append(f'{S.days[j]} 創新高但量縮（成交 {S.v[j]:,.0f} 億 < 5日均額 {a5:,.0f} 億）')
        rng = S.h[j] - S.l[j]
        if a20 and rng > 0 and S.v[j] >= 1.3 * a20 and (S.h[j] - S.c[j]) / rng >= 0.5 and S.c[j] >= 0.95 * hi: peak.append(f'{S.days[j]} 高檔爆量長上影（成交 {S.v[j]:,.0f} 億 ≥ 20日均額×1.3）')
    r_now = rsi(S.c, k); r_prior = max((rsi(S.c, j) or 0) for j in range(max(15, k - 25), max(15, k - 4))) if k > 20 else None
    if r_now is not None and r_prior and S.c[k] >= 0.97 * hi and r_now < r_prior - 5: peak.append(f'動能背離：價格距高≤3% 但 RSI14 {r_now:.0f} 低於前期高點 {r_prior:.0f}')
    m5, m10, m20 = S.ma[5][k], S.ma[10][k], S.ma[20][k]
    lvl = 0
    if peak or dd <= -0.03: lvl = 1
    if (m10 and S.c[k] < m10) or (m5 and S.c[k] < m5 and peak) or dd <= -0.05: lvl = 2
    if (m20 and S.c[k] < m20) or dd <= -0.08: lvl = 3
    trig += peak
    if m5 and S.c[k] < m5: trig.append(f'收盤 {S.c[k]:,.0f} 跌破 MA5 {m5:,.0f}')
    if m10 and S.c[k] < m10: trig.append(f'收盤跌破 MA10 {m10:,.0f}')
    if m20 and S.c[k] < m20: trig.append(f'收盤跌破 MA20 {m20:,.0f}')
    if dd <= -0.03: trig.append(f'自60日高 {hi:,.0f}（{S.days[hk]}）回落 {dd * 100:.1f}%')
    return lvl, trig, dd, S.days[hk], age


def run_series(S):
    """逐日計算原始判定、確認後燈號、高檔反轉級別。
    確認規則：連續 CONFIRM(=2) 個交易日的原始判定都落在目前燈號的同一側（同樣偏空或同樣偏多），就切到其中「較接近目前燈號」的那一個。
    單日劇烈波動不會翻燈；急跌時橙→黃這種連續偏空也不會卡太久。"""
    rows = []; conf = None; prev_raw = None
    for k in range(S.n):
        tl = top_reversal(S, k)[0]
        raw = raw_state(S, k, tl)[0]
        if raw is None: rows.append({'date': S.days[k], 'raw': None, 'state': None, 'top': tl}); prev_raw = None; continue
        if conf is None: conf = raw
        elif raw != conf and prev_raw is not None and prev_raw != conf and (RANK[prev_raw] - RANK[conf]) * (RANK[raw] - RANK[conf]) > 0:
            conf = min((prev_raw, raw), key=lambda s: abs(RANK[s] - RANK[conf]))
        rows.append({'date': S.days[k], 'raw': raw, 'state': conf, 'top': tl}); prev_raw = raw
    return rows


def levels(S, k):
    m = {f'MA{n}': S.ma[n][k] for n in (5, 10, 20, 60, 120)}
    lv = {k2: (round(v, 2) if v else None) for k2, v in m.items()}
    lv['前20日最低'] = round(min(S.l[k - 20:k]), 2); lv['前20日最高'] = round(max(S.h[k - 20:k]), 2); lv['近60日最低'] = round(min(S.l[k - 59:k + 1]), 2)
    hi, hk = S.hi60(k); lv['60日最高收盤'] = round(hi, 2); lv['60日最高收盤日'] = S.days[hk]; lv['收盤'] = round(S.c[k], 2)
    vol = {'今日成交額': round(S.v[k], 1), '5日均額': round(S.va[5][k], 1), '20日均額': round(S.va[20][k], 1)}
    vol['量縮門檻(5日均額×0.8)'] = round(vol['5日均額'] * 0.8, 1); vol['溫和增量門檻(20日均額×1.0)'] = round(vol['20日均額'], 1); vol['放量門檻(20日均額×1.2)'] = round(vol['20日均額'] * 1.2, 1)
    return lv, vol


def conditions(code, lv, vol, tl):
    """續抱／加碼／減碼／退出／重新進場：每條都有價位與量能的具體數字（單位：價位＝點、成交額＝億元）。"""
    f = lambda x: f'{x:,.0f}'
    m5, m10, m20, m60 = lv['MA5'], lv['MA10'], lv['MA20'], lv['MA60']; lo20, hi20 = lv['前20日最低'], lv['前20日最高']
    shrink, mild, heavy = vol['量縮門檻(5日均額×0.8)'], vol['溫和增量門檻(20日均額×1.0)'], vol['放量門檻(20日均額×1.2)']
    V = lambda name, x: f'{name} {f(x)} 億'
    C = {
     'red': {'hold': [f'收盤守在 MA10 {f(m10)} 之上，回檔時成交額低於 {V("量縮門檻", shrink)}'],
             'add': [f'回測 MA10 {f(m10)}～MA20 {f(m20)} 收盤不破，且成交額縮到 {V("量縮門檻", shrink)} 以下再收紅，可小量加碼', f'或收盤創新高 {f(lv["60日最高收盤"])} 以上且成交額 ≥ {V("放量門檻", heavy)}'],
             'reduce': [f'收盤跌破 MA10 {f(m10)}，或高檔反轉預警達 2 級（預警）'], 'exit': [f'收盤跌破 MA20 {f(m20)} 且成交額 ≥ {V("溫和增量門檻", mild)}'],
             'reenter': [f'已出場者：收盤重新站回 MA10 {f(m10)} 連 2 日，且成交額 ≥ {V("溫和增量門檻", mild)}']},
     'orange': {'hold': [f'收盤守在 MA20 {f(m20)} 之上'], 'add': [f'暫不加碼；除非收盤創60日新高 {f(lv["60日最高收盤"])} 以上且成交額 ≥ {V("放量門檻", heavy)}（突破需量能確認）'],
             'reduce': [f'收盤跌破 MA20 {f(m20)}，或高檔反轉預警達 2 級'], 'exit': [f'收盤跌破 MA60 {f(m60)}，或跌破前20日最低 {f(lo20)}'],
             'reenter': [f'已出場者：收盤站回 MA20 {f(m20)} 連 2 日，且成交額 ≥ {V("溫和增量門檻", mild)}']},
     'white': {'hold': [f'維持現有部位，收盤在 MA20 {f(m20)} 與 MA60 {f(m60)} 之間'], 'add': [f'不加碼；收盤突破前20日最高 {f(hi20)} 且成交額 ≥ {V("放量門檻", heavy)} 才考慮'],
             'reduce': [f'收盤跌破前20日最低 {f(lo20)}'], 'exit': [f'收盤跌破 MA60 {f(m60)} 且成交額 ≥ {V("溫和增量門檻", mild)}'],
             'reenter': [f'空手者：收盤突破前20日最高 {f(hi20)} 連 2 日且成交額 ≥ {V("放量門檻", heavy)}，先投入計畫部位的 1/3']},
     'yellow': {'hold': [f'只保留核心部位，且收盤不得再跌破前20日最低 {f(lo20)}'], 'add': [f'不加碼；至少收盤站回 MA20 {f(m20)} 連 2 日且成交額 ≥ {V("溫和增量門檻", mild)} 才重新評估'],
             'reduce': [f'收盤跌破前20日最低 {f(lo20)}，或反彈到 MA10 {f(m10)}／MA20 {f(m20)} 附近成交額低於 {V("量縮門檻", shrink)} 仍站不上（反彈無量）'], 'exit': [f'收盤跌破近60日最低 {f(lv["近60日最低"])}，或燈號轉為空頭確認'],
             'reenter': [f'空手者：收盤站回 MA20 {f(m20)} 連 3 日、成交額 ≥ {V("溫和增量門檻", mild)} 且 MA20 不再下彎，先投入 1/3']},
     'green': {'hold': [f'不建議新增部位；已持有者只留設好停損的核心部位，停損參考近60日最低 {f(lv["近60日最低"])}'], 'add': ['禁止加碼（空頭反彈不追）'],
             'reduce': [f'反彈到 MA10 {f(m10)}／MA20 {f(m20)} 附近成交額低於 {V("量縮門檻", shrink)} 仍站不上，就降低曝險'], 'exit': [f'收盤跌破近60日最低 {f(lv["近60日最低"])}，或收盤站不回 MA20 {f(m20)} 且成交額放大 ≥ {V("放量門檻", heavy)} 續跌'],
             'reenter': [f'空手者：收盤站回 MA20 {f(m20)} 連 3 日、成交額 ≥ {V("放量門檻", heavy)}、且 MA60 不再下彎，先試單不超過計畫部位 1/3']}}
    out = C[code]
    prot = {'觀察': [f'停利線上移到 MA10 {f(m10)}（收盤跌破才動作）'], '預警': [f'減碼約 1/3；剩餘部位停利線改為 MA20 {f(m20)}'],
            '確認': [f'再減碼至計畫部位 1/3 以下或退出；收盤站回 MA10 {f(m10)} 連 2 日且成交額 ≥ {V("溫和增量門檻", mild)} 才重新評估']}
    return out, prot


def reversal_cases(S, rows):
    """歷史高檔反轉案例回放：每次 60 日新高後 40 日內最大回落 ≥8%，預警各級別出現時已回落多少、距高點幾個交易日、距最終低點還剩多少。"""
    cases = []; k = 65
    while k < S.n - 1:
        hi, hk = S.hi60(k)
        if hk != k: k += 1; continue
        seg = range(k + 1, min(S.n, k + 41)); trough = min(seg, key=lambda j: S.c[j]) if seg else None
        if trough is None or S.c[trough] / S.c[k] - 1 > -0.08: k += 1; continue
        # 若之後又創更高點，這個高點視為被取代
        later = [j for j in range(k + 1, trough) if S.c[j] > S.c[k]]
        if later: k += 1; continue
        first = {}
        for j in range(k, trough + 1):
            for lv_ in (1, 2, 3):
                if rows[j]['top'] >= lv_ and lv_ not in first and rows[j]['top'] != 0: first[lv_] = j
        info = {'peak_date': S.days[k], 'peak_close': round(S.c[k], 1), 'trough_date': S.days[trough], 'trough_close': round(S.c[trough], 1), 'max_drawdown_pct': round((S.c[trough] / S.c[k] - 1) * 100, 1), 'warnings': {}}
        for lv_, j in first.items():
            info['warnings'][TOP[lv_][0]] = {'date': S.days[j], 'days_after_peak': j - k, 'drawdown_at_warning_pct': round((S.c[j] / S.c[k] - 1) * 100, 1), 'decline_still_ahead_pct': round((S.c[trough] / S.c[j] - 1) * 100, 1), 'days_to_trough': trough - j}
        cases.append(info); k = trough
    return cases


def state_stats(S, rows):
    """各狀態後續 5／20 日報酬與最大回撤的描述統計（僅描述歷史，不是預測）。"""
    out = {}
    base = {h: [] for h in (5, 20)}
    for h in (5, 20):
        for k in range(S.n - h):
            if rows[k]['state']: base[h].append(S.c[k + h] / S.c[k] - 1)
    for code in STATE:
        r = {}
        for h in (5, 20):
            ks = [k for k in range(S.n - h) if rows[k]['state'] == code]
            if not ks: r[str(h)] = {'n_days': 0}; continue
            rets = [S.c[k + h] / S.c[k] - 1 for k in ks]; mdd = [min(S.l[k + 1:k + h + 1]) / S.c[k] - 1 for k in ks]
            if h == 20:
                dn = sum(1 for k in ks if min(S.l[k + 1:k + 21]) / S.c[k] - 1 <= -0.05) / len(ks)
                allk = [k for k in range(66, S.n - 20) if rows[k]['state']]; b = sum(1 for k in allk if min(S.l[k + 1:k + 21]) / S.c[k] - 1 <= -0.05) / len(allk)
                r['p_down5_20d_pct'] = round(dn * 100, 1); r['base_p_down5_20d_pct'] = round(b * 100, 1); r['downside_lift'] = round(dn / b, 2) if b else None
            r[str(h)] = {'n_days': len(ks), 'mean_ret_pct': round(sum(rets) / len(rets) * 100, 2), 'pct_up': round(sum(1 for x in rets if x > 0) / len(rets) * 100, 1), 'mean_max_drawdown_pct': round(sum(mdd) / len(mdd) * 100, 2),
                         'market_mean_ret_pct': round(sum(base[h]) / len(base[h]) * 100, 2)}
        out[code] = r
    return out


def top_eval(S, rows):
    """高檔反轉預警的誤報／漏報／提前天數（不只看事後挑出的大跌案例）。
    預警事件＝某日預警級別由 <2 升到 ≥2（一個事件算一次，事件之間至少隔 10 個交易日）。
    命中＝事件日起 20 個交易日內最低價再跌 ≥5%；基準率＝任意一天出現同樣情況的比率。
    漏報＝自區間高點回落 ≥8% 的波段中，預警在回落未達 5% 前沒有出現。"""
    ev = []; last = -99
    for k in range(66, S.n):
        if rows[k]['top'] >= 2 and rows[k - 1]['top'] < 2 and k - last >= 10: ev.append(k); last = k
    fut = [k for k in ev if k + 20 < S.n]; hit = []; lead = []
    for k in fut:
        low = min(S.l[k + 1:k + 21]); ok = low / S.c[k] - 1 <= -0.05; hit.append(ok)
        if ok:
            hk = S.hi60(k)[1]; j = next((j for j in range(k + 1, k + 21) if S.c[j] / S.c[hk] - 1 <= -0.10), None)
            if j: lead.append(j - k)
    base = [min(S.l[k + 1:k + 21]) / S.c[k] - 1 <= -0.05 for k in range(66, S.n - 20)]
    cases = reversal_cases(S, rows); early = sum(1 for c in cases if (c['warnings'].get('預警') or {}).get('drawdown_at_warning_pct', -99) > -5)
    n = len(fut); allk = list(range(66, S.n - 20))
    mr = lambda L: round(sum(S.c[k + 20] / S.c[k] - 1 for k in L) / len(L) * 100, 2) if L else None
    md = lambda L: round(sum(min(S.l[k + 1:k + 21]) / S.c[k] - 1 for k in L) / len(L) * 100, 2) if L else None
    hr = sum(hit) / n if n else None; br = sum(base) / len(base) if base else None
    lift = round(hr / br, 2) if hr is not None and br else None
    status = '低於基準' if lift is not None and lift < 1.0 else ('未驗證' if n < 12 or lift is None or lift < 1.15 else '待樣本外驗證')
    return {'n_warning_events': len(ev), 'lift': lift, 'validation_status': status, 'can_escalate_alone': False,
            'mean_ret20_after_warning_pct': mr(fut), 'mean_ret20_all_days_pct': mr(allk), 'mean_mdd20_after_warning_pct': md(fut), 'mean_mdd20_all_days_pct': md(allk),
            'note': '預警級別是「停利紀律」不是預測：驗證狀態非「已驗證」時，不得單獨升級燈號或風險等級；它的用途是提早把停利線上移、避免等大跌才動作，代價是假警報時少賺。', 'n_evaluable': n, 'hit_rate_pct': round(sum(hit) / n * 100, 1) if n else None, 'false_alarm_rate_pct': round((1 - sum(hit) / n) * 100, 1) if n else None,
            'base_rate_pct': round(sum(base) / len(base) * 100, 1) if base else None, 'avg_lead_days_to_minus10': round(sum(lead) / len(lead), 1) if lead else None,
            'n_big_reversals': len(cases), 'warned_before_minus5_pct': early, 'missed_or_late': len(cases) - early,
            'status': '樣本不足，只能當規則標準使用，不得宣稱預測有效' if n < 10 else '樣本達 10 次以上，仍屬歷史描述',
            'definition': '預警事件＝高檔反轉預警級別升到 ≥2；命中＝其後20日最低價再跌≥5%；漏報＝≥8% 回落波段中預警遲於回落 5% 才出現'}


def build(ohlc, today_idx=None, signal_bt=None):
    S = Series(ohlc); rows = run_series(S); k = S.n - 1 if today_idx is None else today_idx
    code = rows[k]['state']
    if code is None: return {'error': '資料不足，無法判定燈號'}
    tl, trig, dd, hd, age = top_reversal(S, k); raw, why = raw_state(S, k, tl); lv, vol = levels(S, k)
    cond, prot = conditions(code, lv, vol, tl)
    streak = 0
    for j in range(k, -1, -1):
        if rows[j]['state'] == code: streak += 1
        else: break
    aux = []
    if signal_bt and signal_bt.get('today'):
        aux = [{'id': a['id'], 'name': a['name'], 'status': a['status'], 'note': '輔助證據：' + ('已驗證，可列入升級依據' if a['status'] == '已驗證' else '未驗證或低於基準，不可單獨升降燈號或預警級別')} for a in signal_bt['today'].get('active', [])]
    ico, label, action = STATE[code]
    res = {'generated_at': dt.datetime.now(ZoneInfo('Asia/Taipei')).strftime('%Y-%m-%d %H:%M'), 'as_of': S.days[k], 'method': '價格與成交金額的客觀規則；連續 %d 日確認才切換；法人、融資、廣度只當輔助證據' % CONFIRM,
           'state': {'code': code, 'icon': ico, 'label': label, 'action': action, 'raw_code': raw, 'raw_label': STATE[raw][1] if raw else None, 'days_in_state': streak, 'reasons': why,
                     'allowed_risk_levels': list(RISK_OK[code]), 'previous_code': next((rows[j]['state'] for j in range(k, -1, -1) if rows[j]['state'] != code), None)},
           'criteria': {c: f'{STATE[c][0]} {STATE[c][1]}｜{STATE[c][2]}' for c in STATE}, 'criteria_text': __doc__.split('五種狀態（台股紅漲綠跌）')[1].strip().splitlines(),
           'levels': lv, 'volume': vol, 'conditions': cond,
           'top_reversal': {'level': tl, 'label': TOP[tl][0], 'advice': TOP[tl][1], 'triggers': trig, 'drawdown_from_high_pct': round(dd * 100, 2) if dd is not None else None, 'high_date': hd, 'days_since_high': age,
                            'profit_protection': prot, 'aux_evidence_unvalidated': aux,
                            'validation': {'status': None, 'can_escalate_alone': False},
                            'rule': '預警級別只看價格與成交金額：1 觀察＝高檔量價警訊或自高回落≥3%；2 預警＝跌破 MA10、或跌破 MA5 且有高檔量價警訊、或回落≥5%；3 確認＝跌破 MA20 或回落≥8%'},
           'history': [{'date': r['date'], 'state': r['state'], 'raw': r['raw'], 'top': r['top']} for r in rows[-250:]],
           'state_stats': state_stats(S, rows), 'reversal_cases': reversal_cases(S, rows), 'top_eval': top_eval(S, rows),
           'caveat': '歷史描述不等於預測；樣本僅涵蓋約兩年、可能只有一兩個完整行情循環。'}
    res['top_reversal']['validation'] = {'status': res['top_eval']['validation_status'], 'can_escalate_alone': False, 'lift': res['top_eval']['lift']}
    return res


def main():
    ohlc = rj(HIST / 'taiex_ohlc.json', {}); sb = rj(REPO / 'docs' / 'signal-backtest.json')
    res = build(ohlc, signal_bt=sb)
    OUT.write_text(json.dumps(res, ensure_ascii=False, separators=(',', ':')))
    if 'error' in res: print('燈號未產生：', res['error']); return
    s, t = res['state'], res['top_reversal']
    print(f"{res['as_of']} {s['icon']} {s['label']}｜{s['action']}（原始判定 {s['raw_label']}，已持續 {s['days_in_state']} 日）；高檔反轉預警：{t['label']}級；歷史案例 {len(res['reversal_cases'])} 次；預警事件 {res['top_eval']['n_warning_events']} 次")


if __name__ == '__main__':
    main()
