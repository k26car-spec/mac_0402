#!/usr/bin/env python3
"""每日預測紀錄、自動覆盤與預警有效性追蹤。

  analysis_history.py validate --date YYYY-MM-DD [--market docs/market-analysis.json]   發布前自檢（格式、證據、預測可檢查性、覆盤一致性、鏈完整性）
  analysis_history.py save     --date YYYY-MM-DD [--market ...]                          保存當天預測（不可改寫；已存在則保留原版）
  analysis_history.py review   --date YYYY-MM-DD                                         用官方事實檔判定所有到期預測，寫入 reviews/
  analysis_history.py scoreboard                                                         由預測與覆盤產生 docs/analysis-history/scoreboard.json
  analysis_history.py chain                                                              檢查預測檔雜湊鏈是否完整

設計：預測必須寫成可由程式檢查的條件（metric／op／value／verify_on）；覆盤由程式判定，不由 AI 自評；
過去的預測檔只新增、不改寫，每檔記錄前一檔的雜湊，任何事後修改都會被 chain 驗出。"""
import argparse, datetime as dt, hashlib, json, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))      # 不論用什麼方式執行（含 python -I），都找得到同資料夾的 thesis.py、market_depth.py
REPO = Path(__file__).resolve().parent.parent
HIST = REPO / 'docs' / 'analysis-history'
PRED, REV, FACTS, INS = HIST / 'predictions', HIST / 'reviews', HIST / 'facts', HIST / 'insights'
SIGBT = REPO / 'docs' / 'signal-backtest.json'
REGIME = REPO / 'docs' / 'market-regime.json'
DEPTH_JSON = REPO / 'docs' / 'market-depth.json'
REGISTER = HIST / 'risk_register.json'
STATUS = {'red': '強勢多頭', 'orange': '多頭震盪', 'yellow': '趨勢轉弱', 'green': '空頭確認', 'white': '方向不明'}
ACTION = {'red': '續抱、觀察加碼機會', 'orange': '續抱、提高警覺', 'yellow': '保護獲利、評估減碼', 'green': '降低曝險、評估退出', 'white': '等待確認'}
METRICS = {'taiex_close': '驗證日加權指數收盤', 'taiex_return_pct': '預測日收盤到驗證日收盤的報酬率(%)', 'taiex_low_min': '期間最低價', 'taiex_high_max': '期間最高價',
           'foreign_flow_sum': '期間外資現貨買賣超合計(億)', 'trust_flow_sum': '期間投信買賣超合計(億)', 'total_flow_sum': '期間三大法人合計(億)',
           'tx_foreign_oi': '驗證日台指期外資淨未平倉(口)', 'margin_balance': '驗證日融資餘額(億)', 'margin_change_sum': '期間融資餘額變動合計(億)', 'turnover': '驗證日成交金額(億)'}
OPS = {'gt': lambda a, b: a > b, 'ge': lambda a, b: a >= b, 'lt': lambda a, b: a < b, 'le': lambda a, b: a <= b}
OPSYM = {'gt': '>', 'ge': '≥', 'lt': '<', 'le': '≤'}
HORIZONS = ('1d', '5d', '20d', '60d'); TAGS = ('warning', 'direction', 'flow', 'level', 'risk', 'rebound', 'event', 'valuation')


def rj(p, d=None): return json.loads(p.read_text()) if p.exists() else d
def wj(p, o): p.parent.mkdir(parents=True, exist_ok=True); p.write_text(json.dumps(o, ensure_ascii=False, indent=1))
def digest(o): return hashlib.sha256(json.dumps(o, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
def facts_days(): return sorted(p.stem for p in FACTS.glob('*.json'))
def load_facts(): return {d: rj(FACTS / f'{d}.json') for d in facts_days()}


# ───────── 預測評估 ─────────
HOLIDAYS = HIST / 'holidays.json'
SUPPLEMENT = HIST / 'holidays_supplement.json'


def known_closed():
    """已知休市日＝官方休市表＋附出處的人工補充。（只讀本機檔，不連網。）"""
    out = set((rj(SUPPLEMENT, {}) or {}).keys())
    for rows in (rj(HOLIDAYS, {}) or {}).values():
        for d, name, desc in rows:
            if ('開始交易' in name or '最後交易' in name) and '放假' not in desc: continue
            if '放假' in desc or '無交易' in (name + desc) or '休市' in (name + desc): out.add(d)
    return out


def is_closed(day):
    return dt.date.fromisoformat(day).weekday() >= 5 or day in known_closed()


def evaluate(pred, made_on, F):
    """回傳 (result, actual, detail)。result：成立／不成立／待驗證／資料缺。只用事實檔，缺資料就說缺，不估算。"""
    days = sorted(F); v = pred['verify_on']; note = ''
    if not days or days[-1] < v: return '待驗證', None, '驗證日尚未到'
    if v not in F and is_closed(v):                    # 原定驗證日是休市日（週末或官方休市）：改以下一個交易日判定，並寫明
        nxt = [d for d in days if d > v]
        if not nxt: return '待驗證', None, f'原定驗證日 {v} 休市，等下一個交易日'
        note = f'（原定驗證日 {v} 休市，改以下一個交易日 {nxt[0]} 判定）'; v = nxt[0]
    win = [d for d in days if made_on < d <= v]
    if not win: return '資料缺', None, f'{made_on} 之後到 {v} 沒有事實檔'
    last = win[-1]; m = pred['metric']
    def col(fn):
        vals = [fn(F[d]) for d in win]
        return None if any(x is None for x in vals) else vals
    try:
        if m == 'taiex_close': actual = F[last]['taiex']['close']
        elif m == 'taiex_return_pct': actual = (F[last]['taiex']['close'] / F[made_on]['taiex']['close'] - 1) * 100
        elif m == 'taiex_low_min': c = col(lambda f: f['taiex']['low']); actual = min(c) if c else None
        elif m == 'taiex_high_max': c = col(lambda f: f['taiex']['high']); actual = max(c) if c else None
        elif m in ('foreign_flow_sum', 'trust_flow_sum', 'total_flow_sum'):
            k = {'foreign_flow_sum': 'foreign', 'trust_flow_sum': 'trust', 'total_flow_sum': 'total'}[m]; c = col(lambda f: f['flows'][k]); actual = sum(c) if c else None
        elif m == 'tx_foreign_oi': actual = F[last]['tx_foreign_oi']
        elif m == 'margin_balance': actual = F[last]['margin']['balance']
        elif m == 'margin_change_sum': c = col(lambda f: f['margin']['change']); actual = sum(c) if c else None
        elif m == 'turnover': actual = F[last]['taiex']['turnover']
        else: return '資料缺', None, f'未知指標 {m}'
    except (KeyError, TypeError):
        return '資料缺', None, '事實檔缺必要欄位'
    if actual is None: return '資料缺', None, '期間內有日期缺資料'
    ok = OPS[pred['op']](actual, pred['value'])
    return ('成立' if ok else '不成立'), round(actual, 2), f'{METRICS[m]}＝{actual:,.2f}（條件：{OPSYM[pred["op"]]} {pred["value"]:,}；視窗 {win[0]}～{win[-1]}）' + note


def all_predictions():
    out = []
    for p in sorted(PRED.glob('*.json')):
        j = rj(p)
        for x in j['predictions']: out.append({**x, 'made_on': j['date']})
    return out + register_predictions()


def reviewed_ids():
    s = {}
    for p in sorted(REV.glob('*.json')):
        for it in rj(p)['items']: s[it['prediction_id']] = it
    return s


def cmd_review(date):
    F = load_facts(); done = reviewed_ids(); today = rj(REV / f'{date}.json', {'review_date': date, 'items': []})
    mine = {it['prediction_id'] for it in today['items']}; new = []
    for p in all_predictions():
        if p['id'] in done or p['id'] in mine or p['verify_on'] > date: continue
        res, actual, detail = evaluate(p, p['made_on'], F)
        if res == '待驗證': continue
        new.append({'prediction_id': p['id'], 'made_on': p['made_on'], 'horizon': p['horizon'], 'tag': p['tag'], 'statement': p['statement'], 'metric': p['metric'], 'op': p['op'], 'value': p['value'],
                    'verify_on': p['verify_on'], 'result': res, 'actual': actual, 'detail': detail})
    today['items'] += new; wj(REV / f'{date}.json', today)
    print(f'覆盤 {date}：新判定 {len(new)} 筆（成立 {sum(i["result"] == "成立" for i in new)}、不成立 {sum(i["result"] == "不成立" for i in new)}、資料缺 {sum(i["result"] == "資料缺" for i in new)}）；今日覆盤檔共 {len(today["items"])} 筆')
    import cause_analysis as CA
    if CA.CAUSES.exists(): CA.cmd_review(date)          # 原因判斷的 1／3／5 日覆盤（與方向預測分開判定）
    return today


# ───────── 保存（不可改寫）＋ 雜湊鏈 ─────────
def cmd_save(date, market):
    m = rj(Path(market)); ins = m.get('insight') or {}
    body = {'date': date, 'generated_at': m.get('generated_at'), 'status': ins.get('status'), 'predictions': ins.get('predictions'), 'tomorrow_watch': ins.get('tomorrow_watch'),
            'key_levels': {'support': (ins.get('core') or {}).get('support'), 'resistance': (ins.get('core') or {}).get('resistance'), 'price_zone': (ins.get('core') or {}).get('price_zone')}}
    snap = INS / f'{date}.json'
    if not snap.exists():   # 每日完整分析內容存檔（只新增，不改寫）
        wj(snap, {'date': date, 'generated_at': m.get('generated_at'), 'risk_level': m.get('risk_level'), 'taiex': (m.get('index_snapshot') or {}).get('taiex'), 'insight': ins})
    cmd_register_update(date, market)
    import thesis as TH; TH.commit(date, market)
    import cause_analysis as CA; CA.save_record(date, ins)
    p = PRED / f'{date}.json'
    if p.exists():
        old = rj(p); same = all(old.get(k) == body.get(k) for k in ('predictions', 'tomorrow_watch', 'status'))
        print(f'{date} 預測檔已存在（{"與目前內容相同" if same else "與目前內容不同，保留原版，不改寫"}）'); return 0 if same else 2
    prev = sorted(q for q in PRED.glob('*.json') if q.stem < date)
    body['prev_hash'] = rj(prev[-1])['hash'] if prev else ''
    body['hash'] = digest({k: v for k, v in body.items() if k != 'hash'})
    wj(p, body); print(f'{date} 預測已保存（{len(body["predictions"] or [])} 筆，hash {body["hash"][:10]}）'); return 0


def cmd_chain():
    prev = ''; bad = []
    for p in sorted(PRED.glob('*.json')):
        j = rj(p)
        if j['prev_hash'] != prev: bad.append((p.stem, '前一檔雜湊對不上（有檔案被改寫、插入或刪除）'))
        if digest({k: v for k, v in j.items() if k != 'hash'}) != j['hash']: bad.append((p.stem, '內容與記錄的雜湊不符（檔案被改寫）'))
        prev = j['hash']
    print('預測檔雜湊鏈：', '完整' if not bad else bad, f'（{len(list(PRED.glob("*.json")))} 檔）'); return bad


# ───────── 計分板 ─────────
WINDOWS = (20, 60, 120, 250)


def first_hit_day(pred, made_on, F):
    """條件第一次成立的日子（用來算提前預警天數）。只有路徑型指標（最低價、最高價）能知道第一次，其餘以驗證日計。"""
    days = [d for d in sorted(F) if made_on < d <= pred['verify_on']]
    m, op, v = pred['metric'], OPS[pred['op']], pred['value']
    try:
        if m == 'taiex_low_min': return next((d for d in days if op(F[d]['taiex']['low'], v)), None)
        if m == 'taiex_high_max': return next((d for d in days if op(F[d]['taiex']['high'], v)), None)
    except (KeyError, TypeError): return None
    return days[-1] if days else None


def window_stats(preds, done, F, od, ohlc, n_days):
    """近 n_days 個交易日（以加權指數交易日計）內『做出』的預測：準確率、預警命中／誤報、漏報、平均提前預警天數。樣本不足一律不顯示比率。"""
    cut = od[-n_days] if len(od) >= n_days else od[0]; last = od[-1]
    P = [p for p in preds if p['made_on'] >= cut]
    res = lambda p: done[p['id']]['result'] if p['id'] in done else '待驗證'
    R = [p for p in P if res(p) in ('成立', '不成立')]
    def rate(n, d, need=10): return round(n / d * 100, 1) if d >= need else None
    out = {'from': cut, 'to': last, 'n_trading_days': min(n_days, len(od)), 'n_made': len(P), 'n_resolved': len(R), 'n_pending': sum(res(p) == '待驗證' for p in P),
           'accuracy_pct': rate(sum(res(p) == '成立' for p in R), len(R))}
    direction = [p for p in R if p['tag'] in ('direction', 'level', 'flow')]; out['direction_accuracy_pct'] = rate(sum(res(p) == '成立' for p in direction), len(direction))
    w = [p for p in R if p['tag'] == 'warning']
    out['warning'] = {'n_resolved': len(w), 'hit_rate_pct': rate(sum(res(p) == '成立' for p in w), len(w)), 'false_alarm_rate_pct': rate(sum(res(p) == '不成立' for p in w), len(w))}
    leads = []
    for p in w:
        if res(p) == '成立':
            hd = first_hit_day(p, p['made_on'], F)
            if hd: leads.append(sum(1 for d in od if p['made_on'] < d <= hd))
    out['avg_lead_days'] = round(sum(leads) / len(leads), 1) if leads else None; out['n_lead_samples'] = len(leads)
    first = min((p['made_on'] for p in preds), default=None); tracked = missed = 0
    for i in range(1, len(od)):
        d = od[i]
        if d < cut or not first or d <= first: continue
        if (ohlc[d][3] / ohlc[od[i - 1]][3] - 1) * 100 > -3: continue
        tracked += 1; lo = (dt.date.fromisoformat(d) - dt.timedelta(days=10)).isoformat()
        if not any(p['tag'] == 'warning' and lo <= p['made_on'] < d <= p['verify_on'] for p in preds): missed += 1
    out['big_drop_days'] = tracked; out['missed'] = missed; out['miss_rate_pct'] = rate(missed, tracked, 1)
    out['note'] = '' if len(R) >= 10 else f'本視窗已判定 {len(R)} 筆，不足 10 筆，準確率／誤報率只作紀錄、不顯示比率'
    if len(od) < n_days: out['note'] += f'（交易日資料只有 {len(od)} 天，視窗不足 {n_days} 天）'
    return out


def cmd_scoreboard():
    preds = all_predictions(); done = reviewed_ids(); F = load_facts()
    stats = {}
    def bump(key, res):
        s = stats.setdefault(key, {'n': 0, '成立': 0, '不成立': 0, '資料缺': 0, '待驗證': 0}); s['n'] += 1; s[res] += 1
    for p in preds:
        res = done[p['id']]['result'] if p['id'] in done else '待驗證'
        bump(f'horizon:{p["horizon"]}', res); bump(f'tag:{p["tag"]}', res); bump('all', res)
    for s in stats.values():
        r = s['成立'] + s['不成立']; s['resolved'] = r
        s['hit_rate_pct'] = round(s['成立'] / r * 100, 1) if r >= 10 else None
        s['note'] = '' if r >= 10 else f'已判定 {r} 筆，不足 10 筆，不顯示命中率'
    # 預警追蹤：warning 標籤的預測＝預測「不利事件會發生」。成立＝預警命中；不成立＝誤報
    w = [p for p in preds if p['tag'] == 'warning' and p['id'] in done and done[p['id']]['result'] in ('成立', '不成立')]
    warn = {'n_resolved': len(w), 'hits': sum(done[p['id']]['result'] == '成立' for p in w), 'false_alarms': sum(done[p['id']]['result'] == '不成立' for p in w)}
    # 漏報：單日跌幅 ≥3% 的日子，前 10 天內沒有任何「涵蓋該日的 warning 預測」
    ohlc = rj(HIST / 'taiex_ohlc.json', {}); od = sorted(ohlc); first = min((p['made_on'] for p in preds), default=None); missed = []; covered = 0
    for i in range(1, len(od)):
        d = od[i]; chg = (ohlc[d][3] / ohlc[od[i - 1]][3] - 1) * 100
        if chg > -3 or not first or d <= first: continue
        lo = (dt.date.fromisoformat(d) - dt.timedelta(days=10)).isoformat()
        has = any(p['tag'] == 'warning' and lo <= p['made_on'] < d <= p['verify_on'] for p in preds)
        covered += has
        if not has: missed.append({'date': d, 'change_pct': round(chg, 2)})
    warn['big_drop_days_tracked'] = covered + len(missed); warn['missed_warnings'] = missed; warn['note'] = '大跌日＝單日跌幅≥3% 且在第一筆預測之後；漏報＝前 10 天內沒有任何涵蓋該日的預警預測'
    # 近期覆盤明細（最近 20 筆）
    recent = sorted(done.values(), key=lambda x: (x['verify_on'], x['prediction_id']))[-20:]
    od_all = sorted(ohlc); windows = {str(n): window_stats(preds, done, F, od_all, ohlc, n) for n in WINDOWS} if od_all else {}
    out = {'generated_at': dt.datetime.now().strftime('%Y-%m-%d %H:%M'), 'first_prediction_date': first, 'windows': windows, 'n_predictions': len(preds), 'stats': stats, 'warnings': warn, 'recent_reviews': recent,
           'caveat': '命中率需已判定 10 筆以上才顯示；樣本小時只作紀錄，不能當作預測能力的證明。'}
    wj(HIST / 'scoreboard.json', out); print('計分板已更新：預測', len(preds), '筆；已判定', len(done), '筆；漏報', len(missed)); return out


# ───────── 發布前自檢 ─────────
def has_num(s): return isinstance(s, str) and re.search(r'\d', s) is not None
def nonempty(s, mx=200): return isinstance(s, str) and 0 < len(s.strip()) <= mx
PROB = re.compile(r'(機率|勝率|把握|可能性)[^。，；]{0,6}\d{1,3}\s*%|\d{1,3}\s*%[^。，；]{0,4}(機率|勝率|把握)')


def signal_checks(date, ins, st):
    """預警有效性守則：未驗證規則不得提高權重、低於基準不得單獨升級、資料不足須降信心、說明與昨日相比的證據變化、大戶散戶不可直接等同。"""
    P = []; add = P.append; sb = rj(SIGBT)
    txt = json.dumps(ins, ensure_ascii=False)
    uses = [s for s in re.split(r'[。；\n"]', txt) if re.search('大戶|散戶', s) and not re.search('資料不足|無法取得|取不到|查不到|未取得|未提供|不可直接等同', s)]
    if uses: add('提到大戶／散戶時必須註明「不可直接等同大戶動向」（程式取不到大戶散戶資料，只能用廣度、融資、法人集中度當輔助觀察）')
    if not sb or 'signals' not in sb: return P
    reg = {s['id']: s for s in sb['signals']}; today = sb.get('today') or {}; act_val = set(today.get('active_validated') or [])
    rb = ins.get('risk_basis')
    if not isinstance(rb, dict): return P + ['缺 risk_basis（預警有效性：escalated／validated_signal_ids／auxiliary_signal_ids／data_gaps／note）']
    if not isinstance(rb.get('escalated'), bool): add('risk_basis.escalated 必須是 true／false（今天是否以預警規則升級風險）')
    val, aux, gaps = rb.get('validated_signal_ids'), rb.get('auxiliary_signal_ids'), rb.get('data_gaps')
    if not (isinstance(val, list) and isinstance(aux, list) and isinstance(gaps, list)): return P + ['risk_basis 的 validated_signal_ids／auxiliary_signal_ids／data_gaps 必須是清單（沒有就空清單）']
    for i in val:
        if i not in reg: add(f'risk_basis 引用不存在的訊號 {i}')
        elif reg[i]['status'] != '已驗證': add(f'訊號 {i} 狀態是「{reg[i]["status"]}」，不得列為升級依據（未驗證規則不得自動提高決策權重）')
        elif i not in act_val: add(f'訊號 {i} 今天沒有啟動，不能列為今天的升級依據')
    for i in aux:
        if i not in reg: add(f'risk_basis 引用不存在的訊號 {i}')
    if rb.get('escalated') is True and not val: add('升級風險必須至少有一個「今天啟動且已驗證」的訊號；低於基準或未驗證的訊號只能當輔助觀察')
    if not nonempty(rb.get('note'), 220): add('risk_basis.note 必須說明（220 字內）今天用到哪些預警、為何升級或不升級')
    n_unknown = today.get('n_unknown', 0)
    if (n_unknown or st.get('data_completeness') in ('中', '低')) and st.get('confidence') == '高': add('資料不完整（有訊號資料不足或 data_completeness 非「高」）時，status.confidence 不得為「高」；資料不足不得視為風險解除')
    if n_unknown and not gaps: add(f'今天有 {n_unknown} 個訊號資料不足（{today.get("unknown_signal_ids")}），risk_basis.data_gaps 必須列出')
    jc = (ins.get('core') or {}).get('judgement_change')
    prev = [p for p in INS.glob('*.json') if p.stem < date]
    if not isinstance(jc, dict): add('缺 core.judgement_change（與昨日相比，哪些證據改變了原本的判斷）')
    else:
        if not isinstance(jc.get('changed'), bool): add('core.judgement_change.changed 必須是 true／false')
        if not (isinstance(jc.get('evidence'), list) and 1 <= len(jc['evidence']) <= 4 and all(nonempty(x, 160) and has_num(x) for x in jc['evidence'])): add('core.judgement_change.evidence 需 1～4 條含數字的證據（沒變化也要寫哪些證據維持原判斷）')
        if prev:
            ycode = ((rj(sorted(prev)[-1], {}).get('insight') or {}).get('status') or {}).get('code')
            if ycode and st.get('code') and jc.get('changed') != (ycode != st.get('code')): add(f'judgement_change.changed 與實際不符：昨日狀態 {ycode}、今日 {st.get("code")}')
            if ycode and jc.get('previous_code') != ycode: add(f'judgement_change.previous_code 必須是昨日存檔的狀態 {ycode}')
    return P


def regime_checks(ins, st, market):
    """統一燈號守則：燈號必須等於程式（market_regime.py）算出的結果、操作條件五項齊全且含價位與量能數字、風險等級不得與燈號矛盾、高檔反轉級別與程式一致。"""
    P = []; add = P.append; rg = rj(REGIME)
    if not rg or 'state' not in rg: return P
    s = rg['state']; code = s['code']; ov = ins.get('status_override')
    if st.get('code') != code:
        if not (isinstance(ov, dict) and ov.get('regime_code') == code and nonempty(ov.get('reason'), 220) and has_num(ov.get('reason'))):
            add(f'status.code 必須等於程式燈號 {code}（{s["label"]}）；要不同就必須填 status_override:{{regime_code:"{code}", reason:含數字的理由(220字內)}}')
    cond = (ins.get('core') or {}).get('conditions') or {}
    for k in ('hold', 'add', 'reduce', 'exit', 'reenter'):
        v = cond.get(k)
        if not (isinstance(v, list) and v and all(nonempty(x, 200) and has_num(x) for x in v)): add(f'core.conditions.{k} 需有含價位數字的條件清單（續抱 hold／加碼 add／減碼 reduce／退出 exit／重新進場 reenter 五項齊全）')
    for k in ('add', 'reenter'):
        if any(isinstance(x, str) and not re.search('量|成交', x) for x in (cond.get(k) or [])): add(f'core.conditions.{k} 每條都要有量能條件（成交額）')
    rl = market.get('risk_level') or ''
    if not any(w in rl for w in s['allowed_risk_levels']) and '風險等級' not in (st.get('reason') or ''):
        add(f'risk_level「{rl}」與燈號 {s["label"]} 不一致（允許：{s["allowed_risk_levels"]}）；若確有理由，status.reason 必須說明「風險等級」為何不同')
    tr = rg.get('top_reversal') or {}; rb = ins.get('risk_basis') or {}
    if rb.get('top_reversal_level') != tr.get('level'): add(f'risk_basis.top_reversal_level 必須等於程式的高檔反轉級別 {tr.get("level")}（{tr.get("label")}）')
    if (tr.get('level') or 0) >= 2 and (tr.get('validation') or {}).get('status') != '已驗證' and '停利' not in (rb.get('note') or ''):
        add('高檔反轉預警≥2級但驗證狀態不是「已驗證」：risk_basis.note 必須說明這是「停利」紀律而不是預測')
    return P


RISK_STATUS = ('風險解除', '風險緩和', '風險延後', '風險惡化', '尚待確認')
SOURCE_TYPES = ('正式法規', '政策提案', '政治人物發言', '市場推測')
HORIZON_LABELS = ('1個交易日', '3個交易日', '5個交易日', '10個交易日', '20個交易日', '30天', '60天', '90天')
DRIVERS = ('企業獲利變化', '未來成長預期變化', '估值倍數變化', '市場流動性變化', '風險溢酬變化', '短期情緒與籌碼變化')
CERTAIN_WORDS = re.compile(r'已確定|已生效|正式生效|正式通過|已通過|確定實施')
MUST_LIST_CATEGORIES = ('連續假期', 'ETF／指數調整', '央行利率決策', '年底效應')


def register():
    return rj(REGISTER, {'items': []})


def register_predictions():
    """風險追蹤清單裡有「可由程式驗證的解除條件」的項目，視同每日預測，納入自動覆盤與計分板。"""
    out = []
    for it in register().get('items', []):
        for n, c in enumerate(it.get('conditions', [])):
            out.append({'id': f'RISK-{it["id"]}-{n + 1}', 'made_on': c['made_on'], 'verify_on': c['verify_on'], 'tag': 'risk', 'horizon': c.get('horizon', '5d'), 'metric': c['metric'], 'op': c['op'], 'value': c['value'],
                        'statement': f'風險「{it["title"]}」解除條件：{METRICS.get(c["metric"], c["metric"])} {OPSYM[c["op"]]} {c["value"]:,}'})
    return out


def cmd_register_update(date, market):
    """存檔時把今天的 risk_tracking 併入風險追蹤清單（只增不改：每項保留完整狀態歷史）。"""
    m = rj(Path(market)); ins = m.get('insight') or {}; reg = register(); items = {x['id']: x for x in reg['items']}
    for r in ins.get('risk_tracking') or []:
        it = items.get(r['id'])
        entry = {'date': date, 'status': r['status'], 'evidence': r.get('evidence'), 'next_check': r.get('next_check'), 'answers': r.get('answers')}
        if it is None:
            it = {'id': r['id'], 'title': r['title'], 'category': r.get('category'), 'original_risk': r.get('original_risk'), 'opened_on': date, 'history': [], 'conditions': []}
            reg['items'].append(it); items[r['id']] = it
        if not any(h['date'] == date for h in it['history']): it['history'].append(entry)
        it['current_status'] = r['status']; it['next_check'] = r.get('next_check')
        rc = r.get('resolve_condition')
        if rc and not any(c['verify_on'] == rc['verify_on'] and c['metric'] == rc['metric'] and c['value'] == rc['value'] for c in it['conditions']):
            it['conditions'].append({'made_on': date, 'metric': rc['metric'], 'op': rc['op'], 'value': rc['value'], 'verify_on': rc['verify_on'], 'horizon': rc.get('horizon', '5d')})
    reg['updated_on'] = date; wj(REGISTER, reg)
    print(f'風險追蹤清單已更新：共 {len(reg["items"])} 項，未解除 {sum(1 for x in reg["items"] if x.get("current_status") != "風險解除")} 項'); return reg


def v2_checks(date, ins, market, F):
    """V2.0 第16～22項：風險延後追蹤、事件情境、供應鏈傳導、估值、指數還原、反彈品質、事件時間軸。只在 docs/market-depth.json 存在時啟用。"""
    P = []; add = P.append; dp = rj(DEPTH_JSON)
    if not dp or 'index_decomposition' not in dp: return P
    dec, rb, cal, mj = dp['index_decomposition'], dp.get('rebound') or {}, dp.get('calendar') or {}, dp.get('major_event_required') or {}
    # ── 第16項 風險追蹤清單 ──
    rt = ins.get('risk_tracking'); reg = register(); prev_open = [x for x in reg.get('items', []) if x.get('current_status') != '風險解除']
    rebounding = (dec.get('taiex_return_pct') or 0) >= 1.0 or rb.get('active')
    if not isinstance(rt, list): add('缺 risk_tracking（風險解除／延後追蹤清單；沒有風險時給空陣列並填 no_risk_note）')
    else:
        ids = set()
        for r in rt:
            if not isinstance(r, dict): add('risk_tracking 每項必須是物件'); continue
            rid = r.get('id', ''); ids.add(rid)
            if not (re.fullmatch(r'[a-z0-9_-]{2,40}', str(rid)) and nonempty(r.get('title'), 80) and nonempty(r.get('original_risk'), 160)): add(f'risk_tracking {rid}：需有英數 id、title、original_risk（當初造成下跌的核心原因）')
            if r.get('status') not in RISK_STATUS: add(f'risk_tracking {rid}：status 必須是 {list(RISK_STATUS)}')
            if not (nonempty(r.get('evidence'), 220) and has_num(r.get('evidence'))): add(f'risk_tracking {rid}：evidence 需含數字')
            try:
                if dt.date.fromisoformat(r.get('next_check', '')) <= dt.date.fromisoformat(date) and r.get('status') != '風險解除': add(f'risk_tracking {rid}：next_check 必須是 {date} 之後的日期（下一個風險驗證日）')
            except ValueError: add(f'risk_tracking {rid}：next_check 日期格式錯誤')
            a = r.get('answers') or {}
            qs = ('original_resolved', 'delayed_only', 'impact_reduced', 'new_risk', 'sentiment_overreaction')
            if rebounding or r.get('status') in ('風險解除', '風險緩和'):
                for q in qs:
                    if (q not in a) or (a.get(q) in (None, '') and q != 'new_risk'): add(f'risk_tracking {rid}：市場反彈或標示解除／緩和時，answers.{q} 必須回答（對應六問：原始利空是否解除／是否只是延後／影響是否下降／是否有新風險取代／是否情緒過度反應；第六問下一個驗證日為 next_check）')
            rc = r.get('resolve_condition')
            if r.get('status') == '風險解除':
                if not (isinstance(rc, dict) and rc.get('metric') in METRICS and rc.get('op') in OPS and isinstance(rc.get('value'), (int, float)) and rc.get('verify_on')): add(f'risk_tracking {rid}：標「風險解除」必須附程式可驗證的 resolve_condition（metric／op／value／verify_on），沒有充分證據前不得自行解除風險')
                else:
                    opened = next((x['opened_on'] for x in reg.get('items', []) if x['id'] == rid), date)
                    res, actual, det = evaluate({**rc, 'verify_on': min(rc['verify_on'], date)}, opened if opened < date else sorted(F)[-2] if len(F) > 1 else date, F)
                    if res != '成立': add(f'risk_tracking {rid}：標「風險解除」但解除條件經程式驗證為「{res}」（{det}）；充分證據未成立前不得解除，請改為風險緩和／延後／尚待確認')
            elif rc is not None and not (isinstance(rc, dict) and rc.get('metric') in METRICS and rc.get('op') in OPS and isinstance(rc.get('value'), (int, float)) and rc.get('verify_on')): add(f'risk_tracking {rid}：resolve_condition 格式錯誤（需 metric／op／value／verify_on 或 null）')
        for x in prev_open:
            if x['id'] not in ids: add(f'風險追蹤清單的未解除項目「{x["title"]}」（{x["id"]}）今天沒有出現在 risk_tracking，不可默默移除；請更新狀態與證據')
        if not rt and not prev_open and not nonempty(ins.get('no_risk_note'), 200): add('risk_tracking 為空時必須填 no_risk_note 說明今天為何沒有需要追蹤的重大風險')
        if not rt and mj.get('required'): add('今天程式偵測到大幅波動（' + '；'.join(mj.get('reasons', [])) + '），risk_tracking 不可為空')
    # ── 第17、18項 事件情境與供應鏈 ──
    es, sc = ins.get('event_scenarios'), ins.get('supply_chain')
    if not isinstance(es, list) or not isinstance(sc, list): add('缺 event_scenarios 或 supply_chain（沒有重大事件時給空陣列並填 no_event_note）')
    else:
        if mj.get('required') and (not es or not sc): add('程式偵測到大幅波動，event_scenarios 與 supply_chain 都必須至少一項：' + '；'.join(mj.get('reasons', [])))
        if not es and not sc and not mj.get('required') and not nonempty(ins.get('no_event_note'), 200): add('沒有重大事件時必須填 no_event_note')
        for e in es:
            n = e.get('event', '?')
            if not all(nonempty(e.get(k), 200) for k in ('event', 'decision_maker', 'stage', 'deadline')): add(f'event_scenarios「{n}」：需有 event／decision_maker／stage／deadline（政策目前階段與重要期限）')
            st = e.get('source_type')
            if st not in SOURCE_TYPES: add(f'event_scenarios「{n}」：source_type 必須是 {list(SOURCE_TYPES)}（區分正式法規、政策提案、政治人物發言、市場推測）')
            src = str(e.get('source', ''))
            if st in ('正式法規', '政策提案') and not (src.startswith('http') or 'http' in src): add(f'event_scenarios「{n}」：{st} 必須附官方文件網址與日期（source）；查不到官方文件就不得標為{st}')
            if not nonempty(e.get('source'), 300): add(f'event_scenarios「{n}」：source 必填（來源名稱、日期、網址）')
            if st in ('政治人物發言', '市場推測') and CERTAIN_WORDS.search(json.dumps(e, ensure_ascii=False)): add(f'event_scenarios「{n}」：來源是{st}，內容卻出現「已確定／已生效／已通過」等字樣；媒體推論或發言不得寫成已確定政策')
            tl = e.get('timeline')
            if not (isinstance(tl, list) and len(tl) >= 2 and all(isinstance(x, dict) and nonempty(x.get('date'), 40) and nonempty(x.get('item'), 160) for x in tl)): add(f'event_scenarios「{n}」：timeline 至少 2 筆（日期＋事件，依官方時間線）')
            sn = e.get('scenarios')
            if not (isinstance(sn, list) and len(sn) >= 2): add(f'event_scenarios「{n}」：scenarios 至少 2 個情境')
            else:
                for s in sn:
                    need = ('name', 'condition', 'next_step', 'priced_in', 'verify')
                    if not (isinstance(s, dict) and all(nonempty(s.get(k), 200) for k in need) and isinstance(s.get('direct_affected'), list) and isinstance(s.get('indirect_affected'), list) and s['direct_affected']): add(f'event_scenarios「{n}」每個情境需有 {list(need)}、direct_affected（直接受影響企業，非空）與 indirect_affected')
        for s in sc:
            n = s.get('event', '?')
            keys = ('first_hit', 'cost_bearer', 'direct', 'indirect', 'substitute_beneficiaries', 'potential_victims')
            if not (nonempty(s.get('event'), 200) and all(isinstance(s.get(k), list) for k in keys)): add(f'supply_chain「{n}」：需有 event 與清單 {list(keys)}（沒有就空陣列，並在 note 說明）')
            for k in ('pass_through', 'switch_possible', 'order_delay_risk', 'capacity_reallocation', 'final_impact'):
                if not nonempty(json.dumps(s.get(k), ensure_ascii=False) if s.get(k) not in (None, '') else '', 400): add(f'supply_chain「{n}」：缺 {k}（可否轉嫁成本／能否換客戶或供應商／訂單遞延取消風險／產能重分配／最終對營收、毛利率或估值的影響）')
            fq = s.get('first_fallers_vs_most_damaged') or {}
            if not (isinstance(fq.get('first_fallers'), list) and isinstance(fq.get('most_damaged'), list) and isinstance(fq.get('match'), bool) and nonempty(fq.get('note'), 300)): add(f'supply_chain「{n}」：必須檢查「市場最先下跌的股票是否真的是基本面受損最大的企業」（first_fallers_vs_most_damaged: first_fallers[]、most_damaged[]、match、note）')
    # ── 第19項 估值 ──
    vv = ins.get('valuation_view'); val = dp.get('valuation') or {}
    if not isinstance(vv, dict): add('缺 valuation_view（市場估值提前反應分析）')
    else:
        dr = vv.get('drivers') or {}
        for k in DRIVERS:
            x = dr.get(k)
            if not (isinstance(x, dict) and nonempty(x.get('assessment'), 200) and x.get('data_status') in ('程式數字', 'AI查證', '資料不足')): add(f'valuation_view.drivers.{k} 需有 assessment 與 data_status（程式數字／AI查證／資料不足）')
            elif x['data_status'] != '資料不足' and not (has_num(x.get('evidence', '')) or x['data_status'] == 'AI查證'): add(f'valuation_view.drivers.{k}：宣稱有數字依據時 evidence 需含數字')
        for k in ('implied_growth_note', 'expectation_gap_note', 'shrink_note', 'repair_conditions_note', 'future_expectation_check', 'cyclicals_note'):
            if not nonempty(vv.get(k), 300): add(f'valuation_view.{k} 缺少（資料不足就明寫「資料不足」；不得自行推算未取得的數據）')
        if val.get('pe') and str(val['pe']) not in json.dumps(vv, ensure_ascii=False) and f'{val["pe"]:.1f}' not in json.dumps(vv, ensure_ascii=False): add(f'valuation_view 應引用程式算出的加權本益比 {val["pe"]}（market-depth.json），不可自行改算')
        if val.get('pe_percentile') is None and re.search(r'百分位\s*[\d.]+|第\s*\d+\s*百分位', json.dumps(vv, ensure_ascii=False)): add('程式沒有提供本益比歷史百分位（樣本不足），valuation_view 不可自行寫出百分位數字')
    # ── 第20項 指數還原與廣度 ──
    bv = ins.get('breadth_view'); prim = (dec.get('classification') or {}).get('primary')
    if not isinstance(bv, dict): add('缺 breadth_view（指數還原與市場廣度）')
    else:
        if bv.get('classification') != prim and not (isinstance(bv.get('classification_override'), dict) and nonempty(bv['classification_override'].get('reason'), 240) and has_num(bv['classification_override'].get('reason'))): add(f'breadth_view.classification 必須等於程式分類「{prim}」；若判斷不同，需填 classification_override:{{reason:含數字的理由}}')
        if not nonempty(bv.get('reconcile'), 300): add('breadth_view.reconcile 必須說明廣度分類與你的主要敘事是否一致、矛盾處怎麼解釋（例如：廣度顯示全面性空頭，但前十大權值股貢獻了多少）')
        if dec.get('near_flat') and re.search(r'貢獻(占比|比例)\s*[\d.]+\s*%', json.dumps(bv, ensure_ascii=False)): add('指數近平盤，不得使用貢獻占比（會失真），只能用點數')
        if dec.get('contribution_error') and re.search(r'貢獻.*[\d.]+\s*點', json.dumps(bv, ensure_ascii=False)): add('程式沒有算出貢獻點數（資料缺），不可自行推算')
    # ── 第21項 反彈品質 ──
    rv = ins.get('rebound_view')
    if rb.get('active'):
        if not isinstance(rv, dict): add('今天符合反彈觸發條件，缺 rebound_view（反彈品質與反轉確認）')
        else:
            code = (rb.get('primary_class') or {}).get('code')
            if rv.get('primary_class') != code and not (isinstance(rv.get('class_override'), dict) and nonempty(rv['class_override'].get('reason'), 240) and has_num(rv['class_override'].get('reason'))): add(f'rebound_view.primary_class 必須等於程式分類 {code}；要不同需填 class_override（C 類消息面反彈需附新聞佐證與日期）')
            if rv.get('primary_class') in ('F', 'G') and (rb.get('classes', {}).get(rv.get('primary_class')) or {}).get('eligible') is False: add('F／G 類反轉未達程式門檻（eligible=false），不得判定為反轉候選或反轉確認；單日上漲不得認定趨勢反轉')
            r10 = rv.get('original_risk_check') or {}
            if not (r10.get('status') in RISK_STATUS and nonempty(r10.get('evidence'), 300) and has_num(r10.get('evidence'))): add('rebound_view.original_risk_check 需有 status（五類風險狀態）與含數字的 evidence（第10項：原始利空是否解除）')
            for k in ('supporting', 'against'):
                if not (isinstance(rv.get(k), list) and rv[k]): add(f'rebound_view.{k} 需列出支持與反對證據（各類都要有）')
        if not any(isinstance(p, dict) and p.get('tag') == 'rebound' for p in ins.get('predictions') or []): add('今天有反彈，predictions 至少要有一筆 tag=rebound 的可驗證預測（例如「5日內最低價不跌破反彈起漲點」），納入自動覆盤')
    # ── 第22項 時間軸 ──
    tl = ins.get('timeline')
    if not (isinstance(tl, list) and {x.get('horizon') for x in tl if isinstance(x, dict)} >= set(HORIZON_LABELS)): add(f'timeline 必須涵蓋全部 {list(HORIZON_LABELS)} 八個期間（每個期間 events 或 none_note）')
    else:
        txt = json.dumps(tl, ensure_ascii=False)
        for h in tl:
            if not (isinstance(h.get('events'), list) and (h['events'] or nonempty(h.get('none_note'), 160))): add(f'timeline {h.get("horizon")}：events 為空時必須填 none_note（說明已查過哪些來源）')
            for e in h.get('events') or []:
                need = ('date', 'name', 'confidence', 'direction', 'sectors', 'market_expectation', 'expectation_gap', 'resolve_condition', 'next_check')
                if not (isinstance(e, dict) and all(nonempty(json.dumps(e.get(k), ensure_ascii=False) if e.get(k) not in (None, '') else '', 300) for k in need)): add(f'timeline {h.get("horizon")}「{(e or {}).get("name")}」：事件需有 {list(need)}（日期、確認程度、影響方向、影響產業、市場目前預期、預期落差、風險解除條件、下次查核時間）')
        for e in cal.get('events', []):
            if e['category'] in MUST_LIST_CATEGORIES or '第三個週三' in e['name']:
                if e['date'] not in txt: add(f'timeline 漏列程式日曆事件：{e["date"]} {e["name"]}（官方休市表或契約規格推算，必須納入；確認程度請照程式標示）')
        lh = cal.get('long_holiday_within_10_trading_days')
        if lh:
            ha = ins.get('holiday_analysis')
            if not (isinstance(ha, dict) and all(nonempty(ha.get(k), 300) for k in ('external_events', 'overseas_markets', 'gap_risk'))): add(f'未來 10 個交易日內有連續休市（{lh["closed_range"][0]}～{lh["closed_range"][1]}，{lh["closed_days"]} 天）：必須填 holiday_analysis（external_events 休市期間外部事件、overseas_markets 海外市場交易、gap_risk 復市跳空風險）')
        near = [e for e in cal.get('events', []) if (e.get('trading_days_ahead') or 99) <= 5 and (e['category'] in ('連續假期', '央行利率決策', 'ETF／指數調整') or '第三個週三' in e['name'])]
        if near and not any(isinstance(p, dict) and p.get('tag') == 'event' for p in ins.get('predictions') or []): add('未來 5 個交易日內有重要事件（' + '、'.join(e['name'][:12] for e in near[:3]) + '），predictions 至少要有一筆 tag=event 的可驗證預測')
    return P


THESIS_STATUS = REPO / 'docs' / 'thesis-status.json'
DIRECTIONS = {'up': '大漲', 'down': '大跌', 'flat': '盤整'}
REWRITE = re.compile(r'修正(原始)?假設|重新定義(原始)?假設|改變(原始)?買進理由|調整(原始)?(投資)?假設|(原始)?假設(已|需)?(改為|改成)|重新解釋(當初|原始)')
TRADE_WORDS = re.compile(r'建議(立即)?(買進|賣出|加碼|減碼)|買進訊號|賣出訊號|立即(買進|賣出)|(升級|提高)為(買進|賣出)')


def thesis_checks(date, ins):
    """每次漲跌都重新驗證原始投資假設：AI 必須逐日更新 AI 查證條件、依程式算出的狀態寫重驗（支持／反方／失效條件／下次驗證）、
    大漲查原利空是否消失、大跌查假設條件是否破壞、盤整查內部變化。原始假設不得修改；未驗證門檻只能提高研究強度。"""
    P = []; add = P.append; st = rj(THESIS_STATUS)
    if not st or 'theses' not in st: return P
    import thesis as TH
    for x in TH.verify_defs(): add(x)
    if st.get('as_of') != date: add(f'thesis-status.json 不是 {date} 的資料（{st.get("as_of")}），請先執行 python3 tools/thesis.py run'); return P
    tv = ins.get('thesis_view')
    if not isinstance(tv, dict): return P + ['缺 thesis_view（投資假設重驗：direction_check／ai_conditions／reviews／event_flags／stock_breadth_note／research_only_note）']
    # AI 查證條件：每天都要更新（即使股價沒大幅波動，也要追蹤支撐條件是否逐步惡化）
    need = {(x['thesis_id'], x['condition_id']) for x in st.get('ai_conditions_needed', [])}
    ai = tv.get('ai_conditions'); got = {}
    if not isinstance(ai, list): add('thesis_view.ai_conditions 必須是清單（每個 AI 查證條件每天都要更新）'); ai = []
    for u in ai:
        if not isinstance(u, dict): add('ai_conditions 每項必須是物件'); continue
        key = (u.get('thesis_id'), u.get('condition_id')); got[key] = u
        if key not in need: add(f'ai_conditions 含不存在的條件 {key}'); continue
        if u.get('status') not in TH.STATES: add(f'{key} status 必須是 {list(TH.STATES)}')
        if not nonempty(u.get('evidence'), 300): add(f'{key} 缺 evidence（來源名稱＋日期；查不到就寫「資料不足」並把 status 標待確認）')
        elif u.get('status') == '成立' and '資料不足' in u['evidence']: add(f'{key}：證據寫資料不足，status 不得標「成立」，請標「待確認」（資料不足不得視為安全）')
        elif u.get('status') in ('成立', '受損', '已破壞') and not has_num(u['evidence']) and '資料不足' not in u['evidence']: add(f'{key}：證據需含數字或具體日期')
        try:
            if dt.date.fromisoformat(u.get('next_check', '')) <= dt.date.fromisoformat(date): add(f'{key} next_check 必須是 {date} 之後的日期（下一次驗證時間）')
        except ValueError: add(f'{key} next_check 日期格式錯誤')
    for k in sorted(need - set(got)): add(f'ai_conditions 缺少 {k[0]} 的條件 {k[1]}（每天都要更新）')
    fin = TH.final_status(st, [u for u in ai if isinstance(u, dict) and (u.get('thesis_id'), u.get('condition_id')) in need and u.get('status') in TH.STATES])
    rv = st['reverify']; flags = tv.get('event_flags')
    if not isinstance(flags, list) or any(not nonempty(x, 200) for x in flags): add('thesis_view.event_flags 必須是清單（沒有就空陣列；重大政策、產業供需反轉、獲利下修、法人異常撤資等事件要列出，列出即強制重驗）')
    forced = bool(rv.get('required')) or bool(flags)
    # 方向檢查
    dc = tv.get('direction_check') or {}
    if dc.get('direction') != rv.get('direction'): add(f'direction_check.direction 必須等於程式判定的「{rv.get("direction")}」（大盤單日 {rv.get("ret_pct")}%）')
    if not (nonempty(dc.get('summary'), 300) and has_num(dc.get('summary', ''))): add('direction_check.summary 需含數字，說明這次漲跌後重新驗證了什麼')
    worse = [tid for tid, v in fin.items() if v[0] in ('受損', '已破壞')]
    if rv.get('direction') == 'up':
        o = dc.get('original_causes_resolved') or {}
        if not (o.get('status') in RISK_STATUS and nonempty(o.get('evidence'), 300) and has_num(o.get('evidence', ''))): add('大漲日：direction_check.original_causes_resolved 必須回答當初造成下跌的原因是否消失（status 五類風險狀態＋含數字證據）；沒有充分證據不得寫風險解除')
        elif o.get('status') == '風險解除' and worse: add(f'大漲日：程式顯示假設 {worse} 仍受損或已破壞，不得宣稱原始利空已解除')
    elif rv.get('direction') == 'down':
        o = dc.get('thesis_conditions_damaged') or {}
        if not (isinstance(o.get('damaged'), bool) and isinstance(o.get('which'), list) and nonempty(o.get('evidence'), 300)): add('大跌日：direction_check.thesis_conditions_damaged 必須回答 {damaged(bool), which[假設或條件 id], evidence}（支撐投資價值的條件是否被破壞）')
        elif o['damaged'] is False and worse: add(f'大跌日：程式顯示假設 {worse} 已受損或破壞，不得寫成沒有被破壞')
        elif o['damaged'] is True and not o['which']: add('大跌日：damaged=true 時 which 必須列出受損的假設或條件')
    else:
        q = [t['id'] for t in rv.get('triggers', []) if t['id'] in ('quiet_weakening', 'quiet_strengthening')]
        o = dc.get('flat_internal_change') or {}
        if q:
            want = '悄悄轉弱' if q[0] == 'quiet_weakening' else '悄悄轉強'
            if o.get('status') != want or not nonempty(o.get('evidence'), 300): add(f'盤整日：程式偵測到內部{want}，direction_check.flat_internal_change 必須回答 status＝「{want}」並附證據')
        elif not (o.get('status') in ('悄悄轉弱', '悄悄轉強', '無明顯變化') and nonempty(o.get('evidence'), 300)): add('盤整日：direction_check.flat_internal_change 必須回答 status（悄悄轉弱／悄悄轉強／無明顯變化）與證據（確認市場內部是否正在悄悄轉弱或轉強）')
    # 逐項重驗
    changed = {t['id'] for t in st['theses'] if t.get('changed_since_previous') or (t.get('previous_status') and fin[t['id']][0] != t['previous_status'])}
    need_rv = {t['id'] for t in st['theses']} if forced else changed
    reviews = {r.get('thesis_id'): r for r in tv.get('reviews') or [] if isinstance(r, dict)}
    for tid in sorted(need_rv):
        r = reviews.get(tid)
        if not r: add(f'假設 {tid} 必須重驗（{"漲跌分級或異常觸發" if forced else "狀態有變化"}）：thesis_view.reviews 缺這一項'); continue
        s, hc, why, _ = fin[tid]
        if r.get('status') != s: add(f'reviews {tid}：status 必須等於程式彙整結果「{s}」（{why}）')
        if r.get('horizon_assessment') != hc: add(f'reviews {tid}：horizon_assessment 必須等於程式判定「{hc}」（短期價格波動／中期趨勢轉弱／長期投資價值受損／無）')
        for k in ('supporting', 'counter', 'invalidation'):
            if not (isinstance(r.get(k), list) and r[k] and all(nonempty(x, 240) for x in r[k])): add(f'reviews {tid}：{k} 必須列出至少一項（支持證據、反方證據、失效條件；成立也要寫反方證據）')
        try:
            if dt.date.fromisoformat(r.get('next_check', '')) <= dt.date.fromisoformat(date): add(f'reviews {tid}：next_check 必須是 {date} 之後的日期（下一次驗證時間）')
        except ValueError: add(f'reviews {tid}：next_check 日期格式錯誤')
    # 不得事後改假設、不得把研究強度寫成買賣訊號
    for tid_, r_ in reviews.items():
        if 'original_text' in r_ or 'revised_text' in r_: add(f'reviews {tid_}：不得改寫原始假設文字')
    blob = json.dumps(tv, ensure_ascii=False)
    if REWRITE.search(blob): add('thesis_view 出現修改原始假設的說法；原始假設不得修改、不得事後改買進理由，要改看法請在 event_flags／reviews 說明證據，新假設要由使用者新增')
    if TRADE_WORDS.search(blob): add('thesis_view 不得出現買賣建議字樣；重驗只代表提高研究強度，未經回測驗證的門檻不得直接升級買賣決策')
    if not (nonempty(tv.get('research_only_note'), 240) and '研究' in tv['research_only_note']): add('thesis_view.research_only_note 必須註明重驗只是提高研究強度（含「研究」），不是買賣訊號')
    unv = [t['id'] for t in rv.get('triggers', []) if t.get('validation_status') != '已驗證']
    if tv.get('escalates_trade_decision') is not False: add('thesis_view.escalates_trade_decision 必須是 false（觸發門檻未經回測與樣本外驗證' + (f'：{unv}' if unv else '') + '，不得直接升級買賣決策）')
    # 大盤轉弱不可直接判定所有個股轉空
    reg_state = (rj(REGIME) or {}).get('state', {}).get('code')
    if worse or reg_state in ('yellow', 'green'):
        if not (nonempty(tv.get('stock_breadth_note'), 400) and has_num(tv.get('stock_breadth_note', ''))): add('thesis_view.stock_breadth_note 必須說明大盤轉弱時個股相對強弱與受影響程度（引用 thesis-status.json 的 sector_relative、market-depth.json 的廣度數字），不可直接判定所有個股轉空')
    return P


def validate(date, market):
    m = rj(Path(market)); ins = m.get('insight'); P = []; F2 = load_facts()
    add = lambda msg: P.append(msg)
    if not isinstance(ins, dict): return ['沒有 insight 欄位']
    st = ins.get('status') or {}
    if st.get('code') not in STATUS: add(f'status.code 必須是 {list(STATUS)} 之一')
    else:
        if st.get('label') != STATUS[st['code']]: add(f'status.label 應為「{STATUS[st["code"]]}」')
        if st.get('action') != ACTION[st['code']]: add(f'status.action 應為「{ACTION[st["code"]]}」')
    for k in ('confidence', 'data_completeness'):
        if st.get(k) not in ('高', '中', '低'): add(f'status.{k} 必須是 高／中／低')
    if not nonempty(st.get('reason'), 160): add('status.reason 必須是 160 字內的一句說明')
    c = ins.get('core') or {}
    if not nonempty(c.get('headline'), 120): add('core.headline 必須是 120 字內')
    for k in ('main_driver', 'biggest_risk', 'confidence_note'):
        if not nonempty(c.get(k), 200): add(f'core.{k} 缺少或超過 200 字')
    if not (isinstance(c.get('vs_yesterday'), list) and 1 <= len(c['vs_yesterday']) <= 4 and all(nonempty(x, 160) for x in c['vs_yesterday'])): add('core.vs_yesterday 需 1～4 條、每條 160 字內')
    for k in ('support', 'resistance'):
        v = c.get(k)
        if not (isinstance(v, list) and v and all(isinstance(x, dict) and isinstance(x.get('level'), (int, float)) and nonempty(x.get('basis'), 80) for x in v)): add(f'core.{k} 需為 [{{level:數字, basis:依據}}]')
    z = c.get('price_zone') or {}
    if not (isinstance(z.get('low'), (int, float)) and isinstance(z.get('high'), (int, float)) and z['low'] < z['high']): add('core.price_zone 需有 low<high 的數字')
    cond = c.get('conditions') or {}
    for k in ('add', 'reduce', 'exit'):
        if not (isinstance(cond.get(k), list) and cond[k] and all(nonempty(x, 160) for x in cond[k])): add(f'core.conditions.{k} 需有條件清單')
    if not (isinstance(c.get('invalidate'), list) and c['invalidate'] and all(nonempty(x, 160) for x in c['invalidate'])): add('core.invalidate 至少 1 條「什麼條件出現要推翻今日結論」')
    ca = ins.get('causes') or {}
    for k in ('surface', 'trigger', 'structural', 'key_variable', 'timing_check'):
        if not nonempty(ca.get(k), 220): add(f'causes.{k} 缺少或超過 220 字')
    if not (isinstance(ca.get('amplifiers'), list) and ca['amplifiers']): add('causes.amplifiers 至少 1 項')
    if not (isinstance(ca.get('alternatives'), list) and ca['alternatives'] and all(nonempty(x.get('explanation'), 200) and nonempty(x.get('test'), 200) for x in ca['alternatives'] if isinstance(x, dict))): add('causes.alternatives 每項需有 explanation 與 test（替代解釋與驗證方式）')
    adj = ca.get('adjustments')
    if not isinstance(adj, list): add('causes.adjustments 必須是清單（沒有特殊因素也要寫空清單並在 adjustments_note 說明查過哪些）')
    else:
        if not adj and not nonempty(ca.get('adjustments_note'), 200): add('causes.adjustments 為空時必須有 adjustments_note 說明已檢查哪些特殊因素')
        for x in adj:
            if not all(nonempty(x.get(k), 200) for k in ('item', 'raw', 'special_factor', 'adjusted', 'limit')): add('causes.adjustments 每項需有 item／raw／special_factor／adjusted／limit')
    ct = ins.get('contradictions')
    if not isinstance(ct, list) or len(ct) > 5: add('contradictions 必須是清單且不超過 5 項（沒有就空清單，不要硬湊）')
    else:
        for x in ct:
            if not (nonempty(x.get('phenomenon'), 160) and has_num(x.get('phenomenon')) and nonempty(x.get('why'), 200) and nonempty(x.get('verify'), 200) and isinstance(x.get('causes'), list) and x['causes']): add('contradictions 每項需有含數字的 phenomenon、why、causes、verify')
    ur = ins.get('unpriced_risks')
    if not isinstance(ur, list) or len(ur) > 5: add('unpriced_risks 必須是清單且不超過 5 項')
    else:
        for x in ur:
            if not (nonempty(x.get('risk'), 160) and nonempty(x.get('evidence'), 220) and has_num(x.get('evidence')) and x.get('stage') in ('預警', '確認') and nonempty(x.get('trigger'), 200)): add('unpriced_risks 每項需有 risk、含數字的 evidence、stage(預警/確認)、trigger')
    sc = ins.get('scenarios') or {}
    for k in ('bull', 'base', 'bear'):
        if not all(nonempty((sc.get(k) or {}).get(f), 200) for f in ('condition', 'zone', 'turning_point')): add(f'scenarios.{k} 需有 condition／zone／turning_point')
    dv = ins.get('devil') or {}
    for k in ('opposite_case', 'market_may_miss', 'if_down_10pct', 'if_big_up_missed', 'flip_evidence'):
        if not nonempty(dv.get(k), 220): add(f'devil.{k} 缺少或超過 220 字')
    # 預測
    pr = ins.get('predictions'); ids = set()
    if not (isinstance(pr, list) and 3 <= len(pr) <= 12): add('predictions 需 3～12 筆')
    else:
        hs = {p.get('horizon') for p in pr if isinstance(p, dict)}
        for h in ('1d', '5d', '20d'):
            if h not in hs: add(f'predictions 至少要有一筆 horizon={h}')
        for p in pr:
            if not isinstance(p, dict): add('predictions 每筆必須是物件'); continue
            pid = p.get('id', '')
            if not re.fullmatch(rf'{date.replace("-", "")}-\d{{2}}', str(pid)) or pid in ids: add(f'預測 id 必須是 {date.replace("-", "")}-NN 且不重複：{pid}')
            ids.add(pid)
            if p.get('horizon') not in HORIZONS or p.get('tag') not in TAGS: add(f'{pid} horizon／tag 不合法')
            if p.get('metric') not in METRICS or p.get('op') not in OPS or not isinstance(p.get('value'), (int, float)) or isinstance(p.get('value'), bool): add(f'{pid} 必須有可檢查的 metric／op／value（metric 只能是 {list(METRICS)}）')
            try:
                v = dt.date.fromisoformat(p.get('verify_on', ''))
                if v <= dt.date.fromisoformat(date) or v.weekday() >= 5: add(f'{pid} verify_on 必須是 {date} 之後的平日')
                elif v.isoformat() in known_closed(): add(f'{pid} verify_on {v} 是休市日（證交所公告），請改成下一個交易日')
            except ValueError: add(f'{pid} verify_on 日期格式錯誤')
            for k in ('statement', 'basis', 'counter_evidence', 'fail_condition'):
                if not nonempty(p.get(k), 220): add(f'{pid} 缺 {k}')
            if not has_num(p.get('basis', '')): add(f'{pid} basis 必須引用數字證據')
            if PROB.search(json.dumps(p, ensure_ascii=False)): add(f'{pid} 含假精確機率（禁止）')
    tw = ins.get('tomorrow_watch')
    if not (isinstance(tw, list) and len(tw) == 3 and all(nonempty(x.get('indicator'), 80) and nonempty(x.get('threshold'), 120) and nonempty(x.get('meaning'), 160) for x in tw)): add('tomorrow_watch 必須剛好 3 項（indicator／threshold／meaning）')
    if PROB.search(json.dumps({k: v for k, v in ins.items() if k != 'predictions'}, ensure_ascii=False)): add('內容含假精確機率（禁止）')
    # 覆盤必須與程式判定一致
    rv = ins.get('review')
    prev_files = [p for p in PRED.glob('*.json') if p.stem < date]
    rf = rj(REV / f'{date}.json', {'items': []})
    if prev_files:
        if not isinstance(rv, dict) or rv.get('reviewed_on') != date: add('review.reviewed_on 必須等於今天（有前一日預測時必填）')
        else:
            mine = {x.get('prediction_id'): x.get('result') for x in rv.get('items', [])}; truth = {x['prediction_id']: x['result'] for x in rf['items']}
            if mine != truth: add(f'review.items 必須與程式覆盤結果完全一致（reviews/{date}.json）；差異：{sorted(set(mine.items()) ^ set(truth.items()))[:4]}')
            if truth:
                cm = rv.get('commentary') or {}
                for k in ('right', 'wrong', 'ignored_signals'):
                    if not isinstance(cm.get(k), list): add(f'review.commentary.{k} 必須是清單（沒有就空清單）')
                for k in ('timing', 'error_source', 'improve'):
                    if not nonempty(cm.get(k), 220): add(f'review.commentary.{k} 缺少')
    P += signal_checks(date, ins, st)
    P += regime_checks(ins, st, m)
    P += v2_checks(date, ins, m, F2)
    P += thesis_checks(date, ins)
    import cause_analysis as CA; P += CA.check_msgs(date, ins)          # V2.2 原因追查（2026-12-29 起強制）
    saved = rj(PRED / f'{date}.json')
    if saved and any(saved.get(k) != ins.get(k) for k in ('predictions', 'tomorrow_watch')): add('今天已有存檔的預測：predictions／tomorrow_watch 必須與 analysis-history/predictions 內的原版完全相同（不可改寫，重跑時請原樣沿用）')
    bad = cmd_chain()
    if bad: add(f'預測檔雜湊鏈不完整：{bad[:2]}')
    return P


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('cmd', choices=['validate', 'save', 'review', 'scoreboard', 'chain']); ap.add_argument('--date'); ap.add_argument('--market', default=str(REPO / 'docs' / 'market-analysis.json'))
    a = ap.parse_args()
    if a.cmd == 'chain': sys.exit(1 if cmd_chain() else 0)
    if a.cmd == 'scoreboard': cmd_scoreboard(); return
    if not a.date: ap.error('--date 必填')
    if a.cmd == 'review': cmd_review(a.date)
    elif a.cmd == 'save': sys.exit(cmd_save(a.date, a.market))
    else:
        P = validate(a.date, a.market)
        print('自檢通過' if not P else '自檢未通過：\n- ' + '\n- '.join(P)); sys.exit(1 if P else 0)


if __name__ == '__main__':
    main()
