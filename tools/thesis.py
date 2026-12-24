#!/usr/bin/env python3
"""大盤層級「投資假設」每日重驗：原始假設鎖定、四種狀態、分級與異常觸發、短中長期區分、觸發門檻回測與追蹤。

  python3 tools/thesis.py run                 每日自動重算所有假設與觸發（輸出 docs/thesis-status.json，不寫登記簿）
  python3 tools/thesis.py commit --date D --market M   AI 完成分析後：把 AI 查證的條件與當日最終狀態寫入登記簿（只增不改）
  python3 tools/thesis.py verify              檢查原始假設檔有沒有被改動

原則（使用者 2026-12-25 指示）
 1. 原始假設（original_text、conditions）建立後不得修改，程式以 sha256 偵測；想改看法只能新增新假設。
 2. 每日重算所有假設，無變化也保留歷史（thesis_register.json，只增不改）。
 3. 四種狀態：成立、受損、已破壞、待確認。已破壞需核心條件連續兩日破壞（避免單日雜訊）。
 4. 區分短期價格波動、中期趨勢轉弱、長期投資價值受損（依受損條件的期間標籤）。
 5. 大盤漲跌 ±1%、±2%、±3% 分級重驗；另有異常觸發（法人異常撤資、技術支撐跌破、量能、籌碼、結構、盈餘代理、廣度、盤整中內部變化、重大事件），不論漲跌幅都強制重驗。
 6. 所有觸發門檻是初始設定，經歷史回測分為已驗證／未驗證／低於基準；未驗證者只能「提高研究強度」，不得直接升級買賣決策或風險警報等級。
 7. 觸發事件自動追蹤後續結果（20 日內是否再跌≥5%），統計是否真能提前辨識風險，避免事後解釋。
"""
import argparse, bisect, datetime as dt, hashlib, json, statistics, sys
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import market_regime as MR
import signal_backtest as SB

REPO = Path(__file__).resolve().parent.parent
HIST = REPO / 'docs' / 'analysis-history'
DEFS = REPO / 'docs' / 'thesis-definitions.json'
REG = HIST / 'thesis_register.json'
OUT = REPO / 'docs' / 'thesis-status.json'
DEPTH_DIR = HIST / 'depth'
STATES = ('成立', '受損', '已破壞', '待確認')
HCLASS = ('短期價格波動', '中期趨勢轉弱', '長期投資價值受損', '無')
AI_STALE_DAYS = 5
NMIN_PCT = 60


def rj(p, d=None): return json.loads(p.read_text()) if p.exists() else d
def wj(p, o): p.parent.mkdir(parents=True, exist_ok=True); p.write_text(json.dumps(o, ensure_ascii=False, indent=1))
def sha(o): return hashlib.sha256(json.dumps(o, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
def today_tpe(): return dt.datetime.now(ZoneInfo('Asia/Taipei')).strftime('%Y-%m-%d')


# ───────── 原始假設鎖定 ─────────
def thesis_hash(t): return sha({'id': t['id'], 'original_text': t['original_text'], 'conditions': t['conditions']})


def verify_defs(defs=None, reg=None):
    """回傳問題清單。登記簿沒有該假設的雜湊（第一次）不算問題；有而不符就是被改動。"""
    defs = defs or rj(DEFS); reg = reg if reg is not None else rj(REG, {}); P = []
    if not defs: return ['找不到 thesis-definitions.json']
    stored = reg.get('def_hash') or {}
    ids = {t['id'] for t in defs['theses']}
    for t in defs['theses']:
        if t['id'] in stored and stored[t['id']] != thesis_hash(t): P.append(f'原始假設 {t["id"]} 的內容與登記簿的原始雜湊不符：原始假設不得修改，想改看法請新增新假設（supersedes）')
    for tid in stored:
        if tid not in ids: P.append(f'登記簿記錄過的原始假設 {tid} 從定義檔消失；原始假設不得刪除')
    return P


# ───────── 資料脈絡 ─────────
class Ctx: pass


def load_depth():
    return {p.stem: rj(p) for p in sorted(DEPTH_DIR.glob('*.json'))} if DEPTH_DIR.exists() else {}


def build_ctx(ohlc=None, facts=None, depth=None, worsening=None):
    c = Ctx(); ohlc = ohlc if ohlc is not None else rj(HIST / 'taiex_ohlc.json', {})
    c.facts = facts if facts is not None else {p.stem: rj(p) for p in (HIST / 'facts').glob('*.json')}
    c.depth = depth if depth is not None else load_depth()
    c.S = MR.Series(ohlc); c.rows = MR.run_series(c.S); c.days = c.S.days; c.n = c.S.n; c.ohlc = ohlc
    fl = lambda d: c.facts.get(d) or {}
    c.ff = [(fl(d).get('flows') or {}).get('foreign') for d in c.days]; c.oi = [fl(d).get('tx_foreign_oi') for d in c.days]
    c.br = [fl(d).get('breadth') or {} for d in c.days]; c.sec = [fl(d).get('sectors') or {} for d in c.days]
    c.mg = [(fl(d).get('margin') or {}).get('balance') for d in c.days]
    c.f20 = [None if k < 19 or any(v is None for v in c.ff[k - 19:k + 1]) else sum(c.ff[k - 19:k + 1]) for k in range(c.n)]
    c.worsening = worsening           # 僅即時（最後一天）可用：風險追蹤清單裡「風險惡化」的項目數
    return c


def exp_q(vals, k, q):
    """只用 k 以前的歷史算分位數（不偷看未來）。樣本不足回傳 None。"""
    h = sorted(v for v in vals[:k] if v is not None)
    return None if len(h) < NMIN_PCT else h[min(len(h) - 1, int(q * (len(h) - 1)))]


# ───────── 程式可驗證的條件（回傳 (ok|damaged|broken|unknown, 說明)）─────────
def c_regime_state(c, k, p):
    st = c.rows[k]['state']
    if st is None: return 'unknown', '資料不足'
    lab = MR.STATE[st][1]
    return ('broken' if st in p['broken'] else 'damaged' if st in p['damaged'] else 'ok'), f'程式燈號：{lab}'


def c_above_ma60(c, k, p):
    m = c.S.ma[60][k]
    if m is None or k < 6: return 'unknown', '資料不足'
    cl = c.S.c[k]
    if cl >= m: return 'ok', f'收盤 {cl:,.0f} ≥ MA60 {m:,.0f}'
    sl = m / c.S.ma[60][k - 5] - 1
    return ('broken' if sl < 0 else 'damaged'), f'收盤 {cl:,.0f} < MA60 {m:,.0f}（MA60 五日變動 {sl * 100:+.2f}%）'


def c_drawdown60(c, k, p):
    if k < 60: return 'unknown', '資料不足'
    hi = max(c.S.c[k - 59:k + 1]); dd = (c.S.c[k] / hi - 1) * 100
    return ('broken' if dd <= p['broken'] else 'damaged' if dd <= p['damaged'] else 'ok'), f'距60日高 {dd:+.1f}%'


def c_earnings_change(c, k, p):
    n = p['n']; d = c.days[k]
    if k < n or d not in c.depth or c.days[k - n] not in c.depth: return 'unknown', f'缺 {n} 日前的個股盈餘資料'
    a, b = c.depth[c.days[k - n]]['val']['earn_total'], c.depth[d]['val']['earn_total']; ch = (b / a - 1) * 100
    return ('broken' if ch <= p['broken'] else 'damaged' if ch <= p['damaged'] else 'ok'), f'近{n}日加總近四季盈餘 {ch:+.2f}%'


def c_sector_rel(c, k, p):
    n = p['n']
    if k < n: return 'unknown', '資料不足'
    tot = 0.0
    for j in range(k - n + 1, k + 1):
        s = c.sec[j]; e, x = (s.get('電子工業類指數') or {}).get('pct'), (s.get('未含電子指數') or {}).get('pct')
        if e is None or x is None: return 'unknown', f'類股資料不足{n}日'
        tot += e - x
    return ('broken' if tot <= p['broken'] else 'damaged' if tot <= p['damaged'] else 'ok'), f'近{n}日電子工業類相對未含電子累計 {tot:+.2f} 個百分點'


def c_flow20(c, k, p):
    v = c.f20[k]
    if v is None: return 'unknown', '外資資料不足20日'
    q1, q2 = exp_q(c.f20, k, p['damaged_q']), exp_q(c.f20, k, p['broken_q'])
    if q1 is None: return 'unknown', '歷史樣本不足，不判定分位'
    return ('broken' if v <= q2 else 'damaged' if v <= q1 else 'ok'), f'外資近20日累計 {v:+,.0f} 億（歷史{int(p["damaged_q"] * 100)}%分位 {q1:+,.0f}、{int(p["broken_q"] * 100)}%分位 {q2:+,.0f}）'


def c_oi(c, k, p):
    v = c.oi[k]
    if v is None: return 'unknown', '期貨資料缺'
    q1, q2 = exp_q(c.oi, k, p['damaged_q']), exp_q(c.oi, k, p['broken_q'])
    if q1 is None: return 'unknown', '歷史樣本不足，不判定分位'
    return ('broken' if v <= q2 else 'damaged' if v <= q1 else 'ok'), f'台指期外資淨部位 {v:+,} 口（歷史{int(p["damaged_q"] * 100)}%分位 {q1:+,.0f}、{int(p["broken_q"] * 100)}%分位 {q2:+,.0f}）'


def c_pct20(c, k, p):
    v = c.br[k].get('pct_above_ma20')
    if v is None: return 'unknown', '站上月線比例缺'
    return ('broken' if v < p['broken'] else 'damaged' if v < p['damaged'] else 'ok'), f'站上月線 {v}%'


def c_up_share5(c, k, p):
    xs = []
    for j in range(k - 4, k + 1):
        b = c.br[j] if j >= 0 else {}
        if b.get('up') is None or not b.get('down'): return 'unknown', '漲跌家數不足5日'
        xs.append(b['up'] / max(1, b['up'] + b['down']) * 100)
    v = sum(xs) / 5
    return ('broken' if v < p['broken'] else 'damaged' if v < p['damaged'] else 'ok'), f'近5日平均上漲家數占 {v:.0f}%'


def c_newhl(c, k, p):
    b = c.br[k]; nh, nl = b.get('new_20d_high'), b.get('new_20d_low')
    if nh is None or nl is None: return 'unknown', '創新高低資料缺'
    st = 'broken' if nl >= 20 and nl > p['broken_ratio'] * max(nh, 1) else 'damaged' if nl > nh else 'ok'
    return st, f'創20日新高 {nh} 家／新低 {nl} 家'


def c_risk(c, k, p):
    if c.worsening is None or k != c.n - 1: return 'unknown', '風險追蹤清單只提供即時狀態'
    v = c.worsening
    return ('broken' if v >= p['broken'] else 'damaged' if v >= p['damaged'] else 'ok'), f'風險追蹤清單「風險惡化」項目 {v} 項'


FN = {'regime_state': c_regime_state, 'above_ma60': c_above_ma60, 'drawdown60': c_drawdown60, 'earnings_change': c_earnings_change, 'sector_rel': c_sector_rel,
      'flow20_pctile': c_flow20, 'oi_pctile': c_oi, 'pct_above_ma20': c_pct20, 'up_share5': c_up_share5, 'newhl': c_newhl, 'risk_worsening': c_risk}
S2C = {'ok': '成立', 'damaged': '受損', 'broken': '已破壞', 'unknown': '待確認'}


def ai_cond_state(ai_state, tid, cid, today, c):
    """AI 查證的條件：沿用最近一次 AI 填的狀態；超過 AI_STALE_DAYS 個交易日沒更新就視為待確認（每日必須更新）。"""
    x = ((ai_state or {}).get(tid) or {}).get(cid)
    if not x: return '待確認', '尚無 AI 查證紀錄'
    d = x['date']; days = [dd for dd in c.days if d < dd <= today]
    if len(days) > AI_STALE_DAYS: return '待確認', f'AI 查證已過期（{d}，超過 {AI_STALE_DAYS} 個交易日未更新）'
    return x['status'], f'AI 查證 {d}：{x.get("evidence", "")}'


def eval_conditions(c, k, th, ai_state, ai_prev=None):
    out = []; today = c.days[k]
    for cd in th['conditions']:
        if cd['kind'] == 'program':
            s, v = FN[cd['fn']](c, k, cd['params']); st = S2C[s]
        else: st, v = ai_cond_state(ai_state, th['id'], cd['id'], today, c)
        out.append({'id': cd['id'], 'text': cd['text'], 'kind': cd['kind'], 'tag': cd['tag'], 'core': cd['core'], 'state': st, 'value': v})
    return out


# ───────── 彙整成假設狀態 ─────────
def aggregate(conds, prev_conds):
    """conds／prev_conds：[{id, core, tag, state}]。回傳 (狀態, 期間分類, 說明)。已破壞需核心條件連續兩日已破壞。"""
    prev = {x['id']: x['state'] for x in (prev_conds or [])}
    broken_core = [x for x in conds if x['core'] and x['state'] == '已破壞' and prev.get(x['id']) == '已破壞']
    bad = [x for x in conds if x['state'] in ('受損', '已破壞')]; unk = [x for x in conds if x['state'] == '待確認']
    if broken_core: st = '已破壞'; why = '核心條件連續兩日已破壞：' + '、'.join(x['id'] for x in broken_core)
    elif bad: st = '受損'; why = '條件受損或剛破壞（尚未連續兩日）：' + '、'.join(f'{x["id"]}{x["state"]}' for x in bad)
    elif conds and len(unk) / len(conds) >= 0.5: st = '待確認'; why = f'{len(unk)}／{len(conds)} 個條件資料不足或未經查證，不得視為成立'
    else: st = '成立'; why = '所有已查證條件成立' + (f'（另有 {len(unk)} 項待確認）' if unk else '')
    hc = '無'
    if st != '成立':
        hit = [x for x in bad] or []
        if any(x['tag'] == 'long' for x in hit) and st in ('受損', '已破壞'): hc = '長期投資價值受損'
        elif any(x['tag'] == 'mid' for x in hit): hc = '中期趨勢轉弱'
        elif any(x['tag'] == 'short' for x in hit): hc = '短期價格波動'
        elif st == '待確認': hc = '無'
    return st, hc, why


# ───────── 重驗觸發 ─────────
TRIG = {
    'major_event': '重大政策、產業供需反轉、獲利下修等重大事件（程式偵測大幅波動，或 AI 另行宣告）',
    'move': '大盤單日漲跌分級（±1%、±2%、±3%）', 'foreign_outflow': '法人異常撤資（外資單日或5日賣超落入歷史最弱5%）', 'support_break': '重要技術支撐跌破（MA20、MA60 或前20日低）',
    'volume_spike': '量能異常（成交額≥20日均額×1.5）', 'oi_drop': '期貨籌碼異常（台指期外資淨部位單日減少≥5,000口）', 'margin_jump': '融資異常（單日±1%以上）',
    'regime_change': '技術結構轉變（程式燈號切換）', 'earnings_proxy': '獲利下修代理（近20日加總近四季盈餘≤−2%）', 'breadth_extreme': '廣度極端（上漲家數占比≤20%或≥80%）',
    'quiet_weakening': '盤整中內部悄悄轉弱（指數5日變動在±1.5%內，但站上月線比例5日下降≥10個百分點）', 'quiet_strengthening': '盤整中內部悄悄轉強（同上，站上月線比例上升≥10個百分點）',
}
LEVELS = {1: 1.0, 2: 2.0, 3: 3.0}


def triggers_for_day(c, k):
    """回傳 {觸發id: 說明文字}（只含該日成立者）。資料不足的觸發不會出現。"""
    out = {}
    if k < 65: return out
    S = c.S; ret = (S.c[k] / S.c[k - 1] - 1) * 100
    for lv, th in LEVELS.items():
        if ret >= th: out[f'move_up{lv}'] = f'大盤單日 {ret:+.2f}%（≥+{th:g}%）：先回頭查當初造成下跌的原因是否真的消失'
        if ret <= -th: out[f'move_dn{lv}'] = f'大盤單日 {ret:+.2f}%（≤−{th:g}%）：先確認支撐投資價值的條件有沒有被破壞'
    f = c.ff[k]
    if f is not None:
        q1 = exp_q(c.ff, k, 0.05)
        if q1 is not None and f <= q1: out['foreign_outflow'] = f'外資單日 {f:+,.0f} 億，落入歷史最弱5%（門檻 {q1:+,.0f}）'
        elif c.f20[k] is not None:
            s5 = [sum(c.ff[j - 4:j + 1]) if j >= 4 and all(v is not None for v in c.ff[j - 4:j + 1]) else None for j in range(c.n)]
            q5 = exp_q(s5, k, 0.05)
            if s5[k] is not None and q5 is not None and s5[k] <= q5: out['foreign_outflow'] = f'外資近5日累計 {s5[k]:+,.0f} 億，落入歷史最弱5%（門檻 {q5:+,.0f}）'
    m20, m60 = S.ma[20][k], S.ma[60][k]; cl, pc = S.c[k], S.c[k - 1]
    low20 = min(S.l[k - 20:k])
    if (m20 and S.ma[20][k - 1] and cl < m20 and pc >= S.ma[20][k - 1]) or (m60 and S.ma[60][k - 1] and cl < m60 and pc >= S.ma[60][k - 1]) or cl < low20:
        out['support_break'] = f'收盤 {cl:,.0f} 跌破' + ('MA20 ' if m20 and cl < m20 and pc >= S.ma[20][k - 1] else '') + ('MA60 ' if m60 and cl < m60 and pc >= S.ma[60][k - 1] else '') + ('前20日低 ' if cl < low20 else '')
    a20 = S.va[20][k]
    if a20 and S.v[k] >= 1.5 * a20: out['volume_spike'] = f'成交額 {S.v[k]:,.0f} 億 ≥ 20日均額 {a20:,.0f} 億×1.5'
    if c.oi[k] is not None and c.oi[k - 1] is not None and c.oi[k] - c.oi[k - 1] <= -5000: out['oi_drop'] = f'台指期外資淨部位單日減少 {c.oi[k] - c.oi[k - 1]:+,} 口'
    if c.mg[k] and c.mg[k - 1] and abs(c.mg[k] / c.mg[k - 1] - 1) * 100 >= 1.0: out['margin_jump'] = f'融資餘額單日 {(c.mg[k] / c.mg[k - 1] - 1) * 100:+.2f}%'
    if c.rows[k]['state'] and c.rows[k - 1]['state'] and c.rows[k]['state'] != c.rows[k - 1]['state']: out['regime_change'] = f'程式燈號由{MR.STATE[c.rows[k - 1]["state"]][1]}切換為{MR.STATE[c.rows[k]["state"]][1]}'
    s, v = c_earnings_change(c, k, {'n': 20, 'damaged': -2.0, 'broken': -8.0})
    if s in ('damaged', 'broken'): out['earnings_proxy'] = v
    b = c.br[k]
    if b.get('up') is not None and b.get('down'):
        us = b['up'] / max(1, b['up'] + b['down']) * 100
        if us <= 20 or us >= 80: out['breadth_extreme'] = f'上漲家數占 {us:.0f}%（漲 {b["up"]}／跌 {b["down"]}）'
    p0, p5 = c.br[k].get('pct_above_ma20'), c.br[k - 5].get('pct_above_ma20') if k >= 5 else None
    if p0 is not None and p5 is not None and abs((S.c[k] / S.c[k - 5] - 1) * 100) <= 1.5:
        if p0 - p5 <= -10: out['quiet_weakening'] = f'指數5日 {(S.c[k] / S.c[k - 5] - 1) * 100:+.2f}%，但站上月線比例 {p5}%→{p0}%'
        if p0 - p5 >= 10: out['quiet_strengthening'] = f'指數5日 {(S.c[k] / S.c[k - 5] - 1) * 100:+.2f}%，但站上月線比例 {p5}%→{p0}%'
    return out


def trigger_name(tid):
    if tid.startswith('move_'): return ('大盤單日大漲' if 'up' in tid else '大盤單日大跌') + f'（{tid[-1]}級）'
    return TRIG.get(tid, tid)


# ───────── 觸發門檻回測（樣本內／樣本外，同預警回測的判定）─────────
def backtest(c, ohlc, facts):
    T = SB.build(ohlc, facts); O = SB.outcomes(T)
    ids = [f'move_{d}{lv}' for d in ('up', 'dn') for lv in (1, 2, 3)] + [x for x in TRIG if x not in ('move', 'major_event')]
    sig = {i: [None] * c.n for i in ids}
    for k in range(c.n):
        t = triggers_for_day(c, k) if k >= 65 else None
        if t is None: continue
        known_facts = T['has_facts'][k]
        for i in ids:
            if i.startswith('move_'): sig[i][k] = i in t
            elif i in ('foreign_outflow', 'oi_drop', 'margin_jump', 'breadth_extreme', 'quiet_weakening', 'quiet_strengthening'): sig[i][k] = (i in t) if known_facts else None
            elif i == 'earnings_proxy': sig[i][k] = (i in t) if c.days[k] in c.depth and c.days[max(0, k - 20)] in c.depth else None
            else: sig[i][k] = i in t
    U = [k for k in range(T['n']) if T['has_facts'][k] and k >= 65]
    if len(U) < 80: return {'error': '事實資料不足，無法回測', 'n_days': len(U)}
    split = U[int(SB.IS_FRAC * len(U))]; IS = [k for k in U if k < split and k + SB.EMBARGO < split]; OOS = [k for k in U if k >= split]
    res = []
    for i in ids:
        a, i_, o_ = SB.stats(U, sig[i], O, 5), SB.stats(IS, sig[i], O, 5), SB.stats(OOS, sig[i], O, 5)
        st, why = SB.classify(i_, o_, a)
        a20 = SB.stats(U, sig[i], O, 20)
        res.append({'id': i, 'name': trigger_name(i), 'status': st, 'status_reason': why, 'n_signal_days': (a or {}).get('n_signal_days', 0), 'n_episodes': (a or {}).get('n_episodes', 0),
                    'lift_5d': (a or {}).get('lift'), 'lift_5d_in_sample': (i_ or {}).get('lift'), 'lift_5d_out_of_sample': (o_ or {}).get('lift'), 'hit_rate_5d_pct': (a or {}).get('hit_rate_pct'),
                    'base_rate_5d_pct': (a or {}).get('base_rate_pct'), 'lift_20d': (a20 or {}).get('lift'), 'avg_lead_days': (a or {}).get('avg_lead_days'),
                    'can_escalate_alone': st == '已驗證'})
    return {'period': [T['days'][U[0]], T['days'][U[-1]]], 'split_date': T['days'][split], 'n_days': len(U), 'results': res,
            'method': '與預警回測相同：觸發日起5個交易日內最低價相對觸發日收盤的最大回撤 ≤ −1×(過去60日報酬標準差)×√5 視為不利事件；與市場基準發生率比較（倍率 lift）；樣本內／樣本外時間切分並隔離20個交易日。',
            'rule': '已驗證＝樣本內外倍率都≥1.15、各自獨立次數≥12、樣本外顯著；其餘（含「低於基準」「未驗證」）只能觸發深入研究，不得直接升級買賣決策或風險警報等級。'}


# ───────── 即時（最後一天）─────────
def sector_relative(c, k):
    out = {}
    for n in (5, 20):
        if k < n: continue
        tot = {}
        for j in range(k - n + 1, k + 1):
            for nm, x in (c.sec[j] or {}).items():
                if isinstance(x, dict) and x.get('pct') is not None: tot.setdefault(nm, []).append(x['pct'])
        idx = tot.get('發行量加權股價指數')
        if not idx or len(idx) < n: continue
        base = sum(idx)
        rel = {nm: round(sum(v) - base, 2) for nm, v in tot.items() if len(v) == n and nm not in MR_SKIP}
        if rel:
            srt = sorted(rel.items(), key=lambda x: x[1]); out[str(n)] = {'index_cum_pct': round(base, 2), 'laggards': srt[:3], 'leaders': srt[-3:][::-1], 'n_outperform': sum(1 for v in rel.values() if v > 0), 'n_sectors': len(rel)}
    if out: out['note'] = '類股累計漲跌相對加權指數（百分點）。大盤轉弱不代表所有類股同步轉弱：看領先與落後者；個股相對強弱與受影響程度由本機依個人論點另行檢查（不公開個人持股）'
    return out


MR_SKIP = ('發行量加權股價指數', '未含金融指數', '未含電子指數', '未含金融電子指數', '臺灣50指數', '臺灣中型100指數', '小型股300指數', '寶島股價指數')


def live_events_tracking(reg, c):
    """登記簿裡的觸發事件，若已過足夠交易日，自動計算後續結果（20日內最低價再跌≥5%＝提前辨識成功）。"""
    ev = reg.get('events') or []; idx = {d: i for i, d in enumerate(c.days)}; stat = {}
    base = [min(c.S.l[k + 1:k + 21]) / c.S.c[k] - 1 <= -0.05 for k in range(65, c.n - 20)]; br = round(sum(base) / len(base) * 100, 1) if base else None
    for e in ev:
        k = idx.get(e['date'])
        if k is None or k + 20 >= c.n: continue
        hit = min(c.S.l[k + 1:k + 21]) / c.S.c[k] - 1 <= -0.05
        for t in e['triggers']:
            s = stat.setdefault(t, {'n': 0, 'hit': 0}); s['n'] += 1; s['hit'] += int(hit)
    out = {t: {'n_resolved': s['n'], 'hit_rate_pct': round(s['hit'] / s['n'] * 100, 1) if s['n'] >= 10 else None, 'note': '' if s['n'] >= 10 else f'已結算 {s["n"]} 次，不足 10 次，不顯示比率'} for t, s in stat.items()}
    return {'by_trigger': out, 'base_rate_20d_pct': br, 'n_events_logged': len(ev), 'definition': '事件日起20個交易日內最低價再跌≥5%＝提前辨識成功（命中）；統計到的是「事後實際發生」，不得事後挑選有利的事件'}


def run(today=None, ohlc=None, facts=None, depth=None, reg=None, defs=None, with_backtest=True, worsening=None):
    defs = defs or rj(DEFS); reg = reg if reg is not None else rj(REG, {}); ohlc = ohlc if ohlc is not None else rj(HIST / 'taiex_ohlc.json', {})
    if worsening is None:
        rr = rj(HIST / 'risk_register.json', {'items': []}); worsening = sum(1 for x in rr.get('items', []) if x.get('current_status') == '風險惡化')
    facts = facts if facts is not None else {p.stem: rj(p) for p in (HIST / 'facts').glob('*.json')}
    c = build_ctx(ohlc, facts, depth, worsening); k = c.n - 1 if today is None else c.days.index(today); day = c.days[k]
    ai_state = reg.get('ai_state') or {}; prev_days = reg.get('days') or []
    prevrec = {}
    for r in prev_days:
        if r['date'] < day: prevrec[r['thesis_id']] = r
    ths = []
    for th in defs['theses']:
        conds = eval_conditions(c, k, th, ai_state)
        pconds = eval_conditions(c, k - 1, th, ai_state) if k >= 1 else []
        for x in conds: x['prev_state'] = next((p['state'] for p in pconds if p['id'] == x['id']), None)
        pr = prevrec.get(th['id'])
        st, hc, why = aggregate(conds, [{'id': p['id'], 'state': p['state']} for p in (pr['conditions'] if pr else pconds)] if (pr or pconds) else [])
        ths.append({'id': th['id'], 'title': th['title'], 'horizon': th['horizon'], 'original_text': th['original_text'], 'status': st, 'horizon_class': hc, 'why': why, 'conditions': conds,
                    'previous_status': (pr or {}).get('status'), 'changed_since_previous': bool(pr) and ((pr or {}).get('status') != st or any(x.get('prev_state') not in (None, x['state']) for x in conds))})
    trg = triggers_for_day(c, k)
    dpj = rj(REPO / 'docs' / 'market-depth.json') or {}
    if k == c.n - 1 and (dpj.get('major_event_required') or {}).get('required') and dpj.get('as_of') == day: trg['major_event'] = '重大政策／產業供需／波動事件（程式偵測）：' + '；'.join(dpj['major_event_required'].get('reasons', []))
    lv = max([int(t[-1]) for t in trg if t.startswith('move_')] or [0]); direction = 'up' if any(t.startswith('move_up') for t in trg) else 'down' if any(t.startswith('move_dn') for t in trg) else 'flat'
    bt = backtest(c, ohlc, facts) if with_backtest else {}
    bmap = {r['id']: r for r in bt.get('results', [])}
    tl = []
    for tid, text in trg.items():
        b = bmap.get(tid) or {}
        tl.append({'id': tid, 'name': trigger_name(tid), 'type': 'move' if tid.startswith('move_') else 'internal' if tid in ('quiet_weakening', 'quiet_strengthening') else 'anomaly', 'text': text, 'validation_status': b.get('status', '未回測'), 'lift_5d': b.get('lift_5d')})
    ai_needed = []
    for th in defs['theses']:
        for cd in th['conditions']:
            if cd['kind'] == 'ai':
                x = (ai_state.get(th['id']) or {}).get(cd['id']); ai_needed.append({'thesis_id': th['id'], 'condition_id': cd['id'], 'text': cd['text'], 'last_status': (x or {}).get('status'), 'last_date': (x or {}).get('date')})
    res = {'generated_at': dt.datetime.now(ZoneInfo('Asia/Taipei')).strftime('%Y-%m-%d %H:%M'), 'as_of': day, 'defs_verified': not verify_defs(defs, reg),
           'reverify': {'required': bool(tl), 'level': lv, 'direction': direction, 'ret_pct': round((c.S.c[k] / c.S.c[k - 1] - 1) * 100, 2), 'triggers': tl,
                        'research_only_note': '重驗代表提高研究強度，不是買賣訊號；門檻若未經回測與樣本外驗證（見 trigger_backtest），不得直接升級買賣決策或風險警報等級'},
           'theses': ths, 'ai_conditions_needed': ai_needed, 'sector_relative': sector_relative(c, k), 'trigger_backtest': bt, 'trigger_tracking': live_events_tracking(reg, c),
           'rules': {'thesis_states': list(STATES), 'horizon_classes': list(HCLASS), 'ai_stale_days': AI_STALE_DAYS, 'move_levels_pct': [1, 2, 3], 'immutability': '原始假設不得修改；只可新增新假設並標註 supersedes'},
           'caveat': '假設、條件與門檻均為初始設定，需持續以回測與樣本外驗證校正；狀態只代表研究強度，不是買賣訊號。'}
    return res


# ───────── AI 查證結果 → 最終狀態（驗證與存檔共用）─────────
def final_status(status_json, ai_updates, prev_ai=None):
    """status_json：run() 的輸出；ai_updates：[{thesis_id, condition_id, status, evidence}]。回傳 {thesis_id: (狀態, 期間分類, 說明, 條件列表)}。"""
    up = {(u['thesis_id'], u['condition_id']): u for u in ai_updates or []}; out = {}
    for th in status_json['theses']:
        conds = []
        for x in th['conditions']:
            y = dict(x)
            if x['kind'] == 'ai':
                u = up.get((th['id'], x['id']))
                if u: y['state'] = u['status']; y['value'] = f'AI 查證：{u.get("evidence", "")}'
            conds.append(y)
        prev = [{'id': p['id'], 'state': p.get('prev_state')} for p in conds]
        # AI 條件的前一日狀態：以 status_json 內的舊狀態（尚未被今天覆寫前）為準
        st, hc, why = aggregate(conds, [{'id': p['id'], 'state': p['prev_state']} for p in th['conditions']])
        out[th['id']] = (st, hc, why, conds)
    return out


def commit(date, market):
    """把今天的 AI 查證與最終假設狀態寫進登記簿（只增不改）。同一天重跑不重複。"""
    m = rj(Path(market)); ins = m.get('insight') or {}; tv = ins.get('thesis_view') or {}
    status = rj(OUT); defs = rj(DEFS); reg = rj(REG, {'def_hash': {}, 'days': [], 'events': [], 'ai_state': {}, 'ai_history': []})
    if not status or status.get('as_of') != date: print(f'thesis-status.json 不是 {date} 的資料，略過寫入'); return reg
    for t in defs['theses']: reg['def_hash'].setdefault(t['id'], thesis_hash(t))
    reg.setdefault('first_created_on', defs['created_on'])
    ups = tv.get('ai_conditions') or []
    if not any(r['date'] == date for r in reg['days']):
        for u in ups:
            reg['ai_state'].setdefault(u['thesis_id'], {})[u['condition_id']] = {'status': u['status'], 'evidence': u.get('evidence'), 'date': date, 'next_check': u.get('next_check')}
            reg['ai_history'].append({'date': date, **{k: u.get(k) for k in ('thesis_id', 'condition_id', 'status', 'evidence', 'next_check')}})
        fin = final_status(status, ups)
        reviews = {r['thesis_id']: r for r in (tv.get('reviews') or [])}
        for tid, (st, hc, why, conds) in fin.items():
            rv = reviews.get(tid)
            reg['days'].append({'date': date, 'thesis_id': tid, 'status': st, 'horizon_class': hc, 'why': why, 'conditions': [{'id': x['id'], 'state': x['state'], 'value': x['value']} for x in conds],
                                'review': ({k: rv.get(k) for k in ('supporting', 'counter', 'invalidation', 'next_check', 'horizon_assessment')} if rv else None)})
        rv_ = status.get('reverify') or {}
        if rv_.get('required'): reg['events'].append({'date': date, 'ret_pct': rv_['ret_pct'], 'level': rv_['level'], 'triggers': [t['id'] for t in rv_['triggers']]})
    wj(REG, reg); print(f'投資假設登記簿已更新（{date}）：', {tid: v[0] for tid, v in final_status(status, ups).items()}); return reg


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('cmd', choices=['run', 'commit', 'verify']); ap.add_argument('--date'); ap.add_argument('--market', default=str(REPO / 'docs' / 'market-analysis.json')); a = ap.parse_args()
    if a.cmd == 'verify':
        P = verify_defs(); print('原始假設完整' if not P else '\n'.join(P)); sys.exit(1 if P else 0)
    if a.cmd == 'commit': commit(a.date, a.market); return
    res = run(); OUT.write_text(json.dumps(res, ensure_ascii=False, separators=(',', ':')))
    r = res['reverify']; print(f"{res['as_of']} 假設狀態：" + '、'.join(f"{t['id']}{t['status']}" for t in res['theses']) + f"｜重驗：{'必須' if r['required'] else '否'}（{r['direction']} {r['level']}級；{len(r['triggers'])} 個觸發）｜原始假設完整：{res['defs_verified']}")


if __name__ == '__main__':
    main()
