#!/usr/bin/env python3
"""V2.2 每日原因追查、因果分析、矛盾分析、連動3日選股與「原因判斷」自動覆盤。

  cause_analysis.py daily  [--date YYYY-MM-DD]   收集當日個股資料（只留近10日）→ 產生 docs/cause-candidates.json（3日資金輪動候選、程式找到的矛盾）
  cause_analysis.py backfill --days N            回補最近 N 個交易日的個股資料
  cause_analysis.py review --date YYYY-MM-DD     用事實檔判定到期的「原因判斷」檢查（交易日後第1／3／5日），寫入 cause_reviews/

分工：數字（個股資金、3日漲跌、矛盾、覆盤結果）由程式算；導火線搜尋、傳導機制、假設由雲端 AI 寫；對錯由程式判。
鐵則（2026-12-28 使用者指示）：漲跌描述不等於原因分析；未證實的推論不得寫成事實；盤後消息不得當盤中原因；
查無原因也不能只寫查無，必須列出最多 3 項假設（支持／反方／信心／驗證／推翻條件）；方向猜對但原因錯，一樣要檢討。"""
import argparse, datetime as dt, json, re, sys
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import analysis_history as AH

REPO, HIST = AH.REPO, AH.HIST
STOCKS, CAUSES, CREV = HIST / 'stocks', HIST / 'causes', HIST / 'cause_reviews'
CAND = REPO / 'docs' / 'cause-candidates.json'
ACTIVE_FROM = '2026-12-29'                  # 第一個必須符合新規定的交易日（12/28 已發布，不回頭追溯）
KEEP_DAYS = 10
KINDS = ('政府公告', '財經媒體', '法人報告', '官方資料', '社群傳聞')
CLAIMS = ('已確認事實', '計算結果', '合理推論', '市場預期', '尚未證實')
HEDGE = ('可能', '推測', '疑似', '尚未證實', '傳聞', '預期', '恐', '或許', '似乎', '研判', '不排除', '市場認為', '若', '假設', '待確認', '待查', '無法確認')
CHAIN_KEYS = ('catalyst', 'transmission', 'flows', 'amplifiers', 'outcome', 'duration')
DURATIONS = ('短期情緒', '中長期基本面', '無法判斷')
RESOLUTIONS = ('可解釋', '部分可解釋', '無法解釋')
HORIZON_N = {'1d': 1, '3d': 3, '5d': 5}
CONF = ('高', '中', '低')
nonempty, has_num = AH.nonempty, AH.has_num


def rj(p, d=None): return AH.rj(p, d)


def wj(p, o): AH.wj(p, o)


# ───────── 個股資料收集（只留近 10 日；程式算，AI 不手算）─────────
def collect_stocks(day):
    import market_facts as MF
    ymd = day.replace('-', '')
    mi = MF.twse(f'afterTrading/MI_INDEX?date={ymd}&type=ALLBUT0999&response=json')
    if mi.get('date') != ymd: raise ValueError('MI_INDEX 日期不符（官方尚未公布）')
    px = {}
    for t in mi['tables']:
        if '每日收盤行情' in (t.get('title') or ''):
            fl = t['fields']; ic, iv, isg, idf = fl.index('收盤價'), fl.index('成交股數'), fl.index('漲跌(+/-)'), fl.index('漲跌價差')
            for r in t['data']:
                if MF.COMMON.match(r[0]) and r[ic] not in ('--', ''): px[r[0]] = [r[1].strip(), MF.num(r[ic]), MF.num(r[iv]), MF.sign_of(r[isg]) * MF.num(r[idf])]
    if len(px) < 500: raise ValueError('個股收盤行情筆數異常偏少')
    j = MF.twse(f'fund/T86?date={ymd}&selectType=ALL&response=json')
    if j.get('date') != ymd: raise ValueError('T86 日期不符（官方尚未公布）')
    fl = j['fields']; ifo, itr, itot = 4, next(i for i, x in enumerate(fl) if '投信買賣超' in x), len(fl) - 1
    inst = {r[0].strip(): [MF.num(r[ifo]), MF.num(r[itr]), MF.num(r[itot])] for r in j['data']}
    # code: [名稱, 收盤, 成交股數, 漲跌價差, 外資買賣超股數, 投信買賣超股數, 三大法人合計股數]
    return {'date': day, 'stocks': {c: v + inst.get(c, [0.0, 0.0, 0.0]) for c, v in px.items()}}


def load_stocks():
    return {p.stem: rj(p) for p in sorted(STOCKS.glob('*.json'))}


def prune_stocks():
    for p in sorted(STOCKS.glob('*.json'))[:-KEEP_DAYS]: p.unlink()


def cmd_backfill(n):
    import market_facts as MF
    today = dt.datetime.now(ZoneInfo('Asia/Taipei')).strftime('%Y-%m-%d')
    for d in MF.trading_days_back(n, today):
        p = STOCKS / f'{d}.json'
        if p.exists(): continue
        try: MF.wjson(p, collect_stocks(d)); print(d, '完成', flush=True)
        except Exception as e: print(d, '缺：', str(e)[:70], flush=True)
    prune_stocks()


# ───────── 3 日資金輪動候選與程式找到的矛盾 ─────────
def sector_pct(f):
    """事實檔的類股指數單日漲跌幅（只取「…類指數」，排除加權、未含金融等組合指數）。"""
    return {k: v['pct'] for k, v in ((f or {}).get('sectors') or {}).items() if k.endswith('類指數') and isinstance(v, dict) and v.get('pct') is not None}


def screen(day, S=None, F=None):
    """S：{日期: 個股檔}；F：事實檔。回傳 docs/cause-candidates.json 內容。條件寫死、全部可由資料重算。"""
    S = S if S is not None else load_stocks(); F = F if F is not None else AH.load_facts()
    ds = [d for d in sorted(S) if d <= day][-4:]
    out = {'as_of': day, 'criteria': '近3個交易日外資＋投信合計買超≥2日為正、3日合計買超金額≥1億元、日均成交≥1000張、收盤≥10元、3日漲幅<5%（尚未大漲）；依買超占成交量比排序，最多8檔',
           'note': '資金輪動輔助觀察，只是「剛有法人進場、尚未大漲」的程式篩選，不是買賣建議；需配合基本面與個別風險再研究', 'days_used': ds, 'candidates': [], 'sector_3d': None, 'flows_3d': None, 'auto_contradictions': []}
    fd = [d for d in sorted(F) if d <= day][-3:]
    if len(fd) == 3:
        sec = {}
        for d in fd:
            for k, v in sector_pct(F[d]).items(): sec.setdefault(k, []).append(v)
        sec3 = {k: round(sum(v), 2) for k, v in sec.items() if len(v) == 3}
        if sec3:
            r = sorted(sec3.items(), key=lambda x: -x[1]); out['sector_3d'] = {'days': fd, 'method': '三日單日漲跌幅直接相加（近似，非複利）', 'top': r[:5], 'bottom': r[-5:]}
        fl = [F[d].get('flows') or {} for d in fd]
        if all(f.get('foreign') is not None for f in fl): out['flows_3d'] = {'days': fd, 'foreign': round(sum(f['foreign'] for f in fl), 1), 'trust': round(sum(f.get('trust') or 0 for f in fl), 1), 'total': round(sum(f.get('total') or 0 for f in fl), 1), 'unit': '億元'}
    f0 = F.get(day) or {}; tx = f0.get('taiex') or {}; prev = [d for d in sorted(F) if d < day]
    if tx.get('close') and prev and (F[prev[-1]].get('taiex') or {}).get('close'):
        ret = (tx['close'] / F[prev[-1]]['taiex']['close'] - 1) * 100; fl0 = f0.get('flows') or {}
        if ret <= -0.3 and (fl0.get('foreign') or 0) > 0: out['auto_contradictions'].append({'id': 'K1', 'text': f'指數 {ret:+.2f}% 但外資現貨買超 {fl0["foreign"]:+.1f} 億'})
        if ret >= 0.3 and (fl0.get('total') or 0) < 0: out['auto_contradictions'].append({'id': 'K2', 'text': f'指數 {ret:+.2f}% 但三大法人合計賣超 {fl0["total"]:+.1f} 億'})
        if ret <= -0.3 and (fl0.get('trust') or 0) > 0: out['auto_contradictions'].append({'id': 'K3', 'text': f'指數 {ret:+.2f}% 但投信買超 {fl0["trust"]:+.1f} 億'})
        sec = sector_pct(f0)
        if ret <= -0.3 and sec:
            fin = [v for k, v in sec.items() if '金融' in k]; ele = [v for k, v in sec.items() if '電子' in k or '半導體' in k]
            if fin and ele and min(fin) < min(ele) - 0.5: out['auto_contradictions'].append({'id': 'K4', 'text': f'電子類最大跌幅 {min(ele):+.2f}%，金融類 {min(fin):+.2f}% 跌得更重（若主因是電子業利空，為何金融更弱？）'})
    if len(ds) < 4: out['candidates_note'] = f'個股資料只有 {len(ds)} 日（需要 4 日才能算3日變化），資料不足，不列候選'; return out
    cand = []
    for c, v in S[ds[-1]]['stocks'].items():
        try: rows = [S[d]['stocks'][c] for d in ds]
        except KeyError: continue
        if rows[-1][1] < 10: continue
        nets = [r[4] + r[5] for r in rows[1:]]; vol = [r[2] for r in rows[1:]]
        if sum(1 for n in nets if n > 0) < 2 or sum(vol) / 3 < 1_000_000: continue
        val = sum(n * r[1] for n, r in zip(nets, rows[1:])) / 1e8
        ret3 = (rows[-1][1] / rows[0][1] - 1) * 100
        if val < 1 or ret3 >= 5: continue
        cand.append({'code': c, 'name': rows[-1][0], 'close': rows[-1][1], 'ret3d_pct': round(ret3, 2), 'net3d_yi': round(val, 2), 'buy_days': sum(1 for n in nets if n > 0), 'net_share_of_volume_pct': round(sum(nets) / sum(vol) * 100, 2)})
    out['candidates'] = sorted(cand, key=lambda x: -x['net_share_of_volume_pct'])[:8]
    return out


def cmd_daily(day):
    import market_facts as MF
    p = STOCKS / f'{day}.json'
    if not p.exists():
        try: MF.wjson(p, collect_stocks(day))
        except Exception as e: print(day, '個股資料缺：', str(e)[:80])
    prune_stocks(); out = screen(day); wj(CAND, out)
    print(f'{day} 候選 {len(out["candidates"])} 檔、程式矛盾 {len(out["auto_contradictions"])} 項、個股資料 {len(out["days_used"])} 日')


# ───────── 自檢：回傳 [{code, sev, msg}]；sev：待改善／未通過 ─────────
def _dtm(s):
    try: return dt.datetime.strptime(s, '%Y-%m-%d %H:%M')
    except (ValueError, TypeError): return None


def search_window(date):
    """今天往前 3 個交易日的起點，與是否跨休市（日曆上距離上一個交易日超過 1 天）。"""
    prev = [d for d in AH.facts_days() if d < date]
    start = prev[-3] if len(prev) >= 3 else (prev[0] if prev else date)
    gap = bool(prev) and (dt.date.fromisoformat(date) - dt.date.fromisoformat(prev[-1])).days > 1
    return start, (prev[-1] if prev else None), gap


def checks(date, ins, cand=None, risk_reg=None, crev=None):
    P = []
    def add(code, sev, msg): P.append({'code': code, 'sev': sev, 'msg': msg})
    ca = ins.get('cause_analysis')
    if not isinstance(ca, dict):
        for code in ('E01', 'E02', 'E03', 'E04', 'E05', 'E07', 'E08', 'E09'): add(code, '待改善', 'cause_analysis 缺少：只有漲跌描述、沒有原因分析，無法驗證（不得因為「沒有錯誤」而判通過）')
        return P
    start, prevday, gap = search_window(date)
    # ── E01 導火線追查範圍與交叉查證 ──
    s = ca.get('search') or {}
    if not (isinstance(s.get('queries'), list) and len(s['queries']) >= 3 and all(nonempty(x, 120) for x in s['queries'])): add('E01', '待改善', 'search.queries 至少 3 條實際搜尋關鍵字（當日、前3個交易日、休市期間）')
    if not (s.get('window_start') and s['window_start'] <= start and s.get('window_end') == date): add('E01', '待改善', f'search.window_start 必須 ≤ {start}（前3個交易日起點）、window_end 必須等於 {date}')
    if gap and not (isinstance(s.get('closed_period_events'), list) and nonempty(s.get('closed_period_note'), 200)): add('E01', '待改善', f'{prevday} 到 {date} 之間有休市：search.closed_period_events（可空陣列）與 closed_period_note（說明查了什麼）必填')
    src = s.get('sources'); ids = {}
    if not (isinstance(src, list) and len(src) >= 3): add('E01', '待改善', 'search.sources 至少 3 筆（國內外財經媒體、政府公告、法人報告交叉查證）'); src = src if isinstance(src, list) else []
    for x in src:
        if not isinstance(x, dict): continue
        if not (nonempty(x.get('id'), 8) and nonempty(x.get('outlet'), 60) and x.get('kind') in KINDS and _dtm(x.get('published_at')) and nonempty(x.get('key_fact'), 220) and isinstance(x.get('confirmed'), bool)):
            add('E01', '待改善', f'來源 {x.get("id")} 需有 id／outlet／kind（{list(KINDS)}）／published_at（YYYY-MM-DD HH:MM 台北時間）／key_fact／confirmed(true/false)')
        ids[x.get('id')] = x
    if src and len({x.get('kind') for x in src if isinstance(x, dict)} - {'社群傳聞'}) < 2: add('E01', '待改善', 'search.sources 至少涵蓋 2 種以上來源類型（不含社群傳聞），才算交叉查證')
    mr = s.get('market_reaction') or {}
    react = _dtm(f'{date} {mr.get("start_time", "")}') if mr.get('session') in ('盤前', '盤中') else None
    if not (react and nonempty(mr.get('basis'), 160)): add('E01', '待改善', 'search.market_reaction 必須有 session（盤前／盤中）、start_time（HH:MM，市場開始反應的時間）、basis（怎麼判斷的）；盤後才反應的不是今天盤面的原因')
    status = ca.get('catalyst_status')
    if status not in ('已確認', '部分確認', '未確認'): add('E01', '待改善', 'catalyst_status 必須是 已確認／部分確認／未確認')
    # ── E02 因果六段 ──
    ch = ca.get('chain') or {}
    for k in CHAIN_KEYS:
        v = ch.get(k)
        if not (isinstance(v, dict) and nonempty(v.get('text'), 300) and v.get('claim_type') in CLAIMS): add('E02', '待改善', f'chain.{k} 需有 text 與 claim_type（{list(CLAIMS)}）：導火線／傳導機制／資金反應／放大因素／市場結果／持續時間缺一不可')
    if isinstance(ch.get('flows'), dict) and not has_num(ch['flows'].get('text', '')): add('E02', '待改善', 'chain.flows 必須含數字（誰在買、誰在賣，引用程式資料）')
    oc = ch.get('outcome') if isinstance(ch.get('outcome'), dict) else {}
    if not (isinstance(oc.get('sectors_hurt'), list) and isinstance(oc.get('sectors_benefit'), list) and (oc['sectors_hurt'] or oc['sectors_benefit'])): add('E02', '待改善', 'chain.outcome 需列出 sectors_hurt／sectors_benefit（至少一邊有產業或股票）')
    du = ch.get('duration') if isinstance(ch.get('duration'), dict) else {}
    if du.get('kind') not in DURATIONS: add('E02', '待改善', f'chain.duration.kind 必須是 {list(DURATIONS)}')
    # ── E04 時序與新鮮度；E05 未證實推論不得寫成事實 ──
    for k in ('catalyst', 'transmission'):
        v = ch.get(k) if isinstance(ch.get(k), dict) else {}
        for sid in v.get('source_ids') or []:
            x = ids.get(sid)
            if not x: add('E05', '未通過', f'chain.{k} 引用不存在的來源 {sid}'); continue
            pt = _dtm(x.get('published_at'))
            if not pt: continue
            if pt.date().isoformat() > date or (pt.date().isoformat() == date and pt.hour * 60 + pt.minute >= 13 * 60 + 30): add('E04', '未通過', f'來源 {sid}（{x["published_at"]}）是盤後或之後才發布，不得當成今天盤中下跌／上漲的原因')
            elif react and pt >= react: add('E04', '未通過', f'來源 {sid}（{x["published_at"]}）不早於市場開始反應的時間 {react:%H:%M}：不能當原因（可能是結果）')
            if pt.date().isoformat() < start:
                pg = x.get('newest_progress') or {}
                if not (pg.get('checked_at', '') >= (prevday or date) and nonempty(pg.get('note'), 220)): add('E04', '未通過', f'來源 {sid}（{x["published_at"]}）早於搜尋範圍，必須附 newest_progress（checked_at 為最近交易日以後、note 寫最新進展），不得引用過期消息而忽略最新進展')
        if v.get('claim_type') in ('已確認事實', '計算結果') and k == 'catalyst' and not v.get('source_ids'): add('E05', '未通過', 'chain.catalyst 標示已確認事實／計算結果，卻沒有 source_ids')
    cat = ch.get('catalyst') if isinstance(ch.get('catalyst'), dict) else {}
    cited = {i for i in cat.get('source_ids') or [] if i in ids}
    if status == '已確認' and len({ids[i].get('outlet') for i in cited}) < 2: add('E05', '未通過', 'catalyst_status 寫「已確認」但導火線只有一個來源／媒體：沒有交叉查證，只能寫「部分確認」')
    if status != '已確認' and cat.get('claim_type') == '已確認事實': add('E05', '未通過', f'catalyst_status 是「{status}」，chain.catalyst 卻標示為已確認事實：把未證實的推論寫成事實')
    for k in CHAIN_KEYS:
        v = ch.get(k)
        if isinstance(v, dict) and v.get('claim_type') in ('合理推論', '市場預期', '尚未證實') and not any(h in v.get('text', '') for h in HEDGE): add('E05', '未通過', f'chain.{k} 標示為「{v["claim_type"]}」，文字卻沒有任何推測語氣（可能／推測／預期／若…）：未證實的推論不得寫成事實')
    # ── E03 矛盾分析與反方證據 ──
    cc = ca.get('contradiction_checks')
    if not (isinstance(cc, list) and len(cc) >= 2): add('E03', '待改善', 'contradiction_checks 至少 2 項：主動找出無法支持原判斷的證據（例如政策衝擊電子業為何金融跌更重、指數跌為何外資買超、利多為何下跌）')
    else:
        for x in cc:
            if not (isinstance(x, dict) and nonempty(x.get('question'), 200) and nonempty(x.get('against_evidence'), 300) and has_num(x.get('against_evidence', '')) and x.get('resolution') in RESOLUTIONS and nonempty(x.get('explanation'), 300)): add('E03', '待改善', 'contradiction_checks 每項需有 question、含數字的 against_evidence、resolution（可解釋／部分可解釋／無法解釋）、explanation')
            elif x['resolution'] != '可解釋' and not nonempty(x.get('verify'), 200): add('E03', '待改善', f'contradiction_checks「{x["question"][:20]}…」未完全解釋時必須有 verify（怎麼驗證）')
    auto = [a['id'] for a in ((cand or {}).get('auto_contradictions') or [])] if (cand or {}).get('as_of') == date else []
    refs = {x.get('ref') for x in cc or [] if isinstance(x, dict)}
    for a in auto:
        if a not in refs: add('E03', '待改善', f'程式找到矛盾 {a}（見 docs/cause-candidates.json auto_contradictions），contradiction_checks 必須用 ref="{a}" 回應，不得只挑支持自己判斷的數據')
    # ── E06 查無明確原因：最多 3 項假設 ──
    hy = ca.get('hypotheses')
    if status != '已確認':
        if not (isinstance(hy, list) and 1 <= len(hy) <= 3): add('E06', '待改善', f'catalyst_status 是「{status}」：必須列出 1～3 項假設，不得只寫查無新聞或無法歸因')
        else:
            for x in hy:
                if not (isinstance(x, dict) and all(nonempty(x.get(k), 220) for k in ('h', 'support', 'counter', 'verify', 'refute')) and x.get('confidence') in CONF): add('E06', '待改善', 'hypotheses 每項需有 h／support／counter／confidence(高中低)／verify／refute（推翻條件）')
            if status == '未確認' and any(isinstance(x, dict) and x.get('confidence') == '高' for x in hy): add('E06', '未通過', '導火線「未確認」時，任何假設的信心都不得為「高」（證據不足必須明確標示，禁止編造因果）')
    elif hy is not None and not isinstance(hy, list): add('E06', '待改善', 'hypotheses 必須是清單')
    # ── E07 風險延續追蹤 ──
    rc = ca.get('risk_continuity')
    openr = [x['id'] for x in (risk_reg or {}).get('items', []) if x.get('current_status') != '風險解除']
    if not isinstance(rc, list): add('E07', '待改善', 'risk_continuity 必須是清單（大漲確認先前下跌原因是否解除、大跌確認原始價值是否受損；未解除的重大事件持續追蹤）')
    else:
        got = {x.get('id'): x for x in rc if isinstance(x, dict)}
        for i in openr:
            if i not in got: add('E07', '待改善', f'risk_register 未解除事件 {i} 沒有出現在 risk_continuity：不得因為反彈或沒新聞就讓風險消失')
        for x in rc:
            if not (isinstance(x, dict) and x.get('status') in AH.RISK_STATUS and nonempty(x.get('basis'), 300) and x.get('auto_cleared') is False): add('E07', '待改善', 'risk_continuity 每項需有 id、status（五類風險狀態）、basis、auto_cleared=false')
            elif x['status'] == '風險解除' and not has_num(x['basis']): add('E07', '未通過', f'risk_continuity {x.get("id")} 標示風險解除卻沒有含數字的證據：不得因市場反彈就自行認定風險消失')
    # ── E08 連動3日選股 ──
    ro = ca.get('rotation') if isinstance(ca.get('rotation'), dict) else {}
    if not (ro.get('window') == '3d' and nonempty(ro.get('flow_shift'), 300) and isinstance(ro.get('benefit_sectors'), list) and isinstance(ro.get('hurt_sectors'), list) and (ro['benefit_sectors'] or ro['hurt_sectors']) and ro.get('not_advice') is True):
        add('E08', '待改善', 'rotation 需有 window="3d"、benefit_sectors／hurt_sectors（至少一邊有內容）、flow_shift（資金是否轉向其他族群）、not_advice=true')
    for x in (ro.get('benefit_sectors') or []) + (ro.get('hurt_sectors') or []):
        if not (isinstance(x, dict) and nonempty(x.get('name'), 40) and has_num(x.get('evidence', ''))): add('E08', '待改善', 'rotation 產業項目需有 name 與含數字的 evidence（引用 cause-candidates.json 的 sector_3d／flows_3d）')
    ei = ro.get('early_inflow')
    if not (isinstance(ei, list) and len(ei) <= 5): add('E08', '待改善', 'rotation.early_inflow 必須是清單（最多5檔；資料不足就空陣列並在 data_note 說明）')
    else:
        codes = {c['code'] for c in (cand or {}).get('candidates', [])} if (cand or {}).get('as_of') == date else set()
        for x in ei:
            if not (isinstance(x, dict) and nonempty(x.get('code'), 8) and nonempty(x.get('name'), 20) and has_num(x.get('evidence', ''))): add('E08', '待改善', 'early_inflow 每檔需有 code、name、含數字的 evidence')
            elif x['code'] not in codes: add('E08', '未通過', f'early_inflow {x["code"]} 不在程式篩選的 cause-candidates.json 候選內：不得自行編造個股')
        if not ei and not nonempty(ro.get('data_note'), 200): add('E08', '待改善', 'early_inflow 為空時，rotation.data_note 必須說明原因（例如程式候選為空、個股資料不足）')
    # ── E09 原因判斷存檔（供 1／3／5 日覆盤）──
    cr = ca.get('cause_record') if isinstance(ca.get('cause_record'), dict) else {}
    if not (nonempty(cr.get('primary_cause'), 260) and cr.get('direction') in ('漲', '跌', '平') and cr.get('confidence') in CONF and isinstance(cr.get('direction_prediction_ids'), list) and cr['direction_prediction_ids']):
        add('E09', '待改善', 'cause_record 需有 primary_cause、direction（漲／跌／平）、confidence（高中低）、direction_prediction_ids（對應今天方向預測的 id）')
    else:
        pids = {p.get('id') for p in ins.get('predictions') or [] if isinstance(p, dict)}
        if not set(cr['direction_prediction_ids']) <= pids: add('E09', '待改善', 'cause_record.direction_prediction_ids 必須是今天 predictions 裡存在的 id')
    cks = cr.get('checks')
    if not (isinstance(cks, list) and {x.get('horizon') for x in cks if isinstance(x, dict)} >= set(HORIZON_N)): add('E09', '待改善', 'cause_record.checks 必須涵蓋 1d、3d、5d 三個覆盤時點（每項 {id, horizon, metric, op, value, supports}：條件成立＝原因判斷獲支持）')
    else:
        for x in cks:
            if not (isinstance(x, dict) and nonempty(x.get('id'), 20) and x.get('horizon') in HORIZON_N and x.get('metric') in AH.METRICS and x.get('op') in AH.OPS and isinstance(x.get('value'), (int, float)) and not isinstance(x.get('value'), bool) and nonempty(x.get('supports'), 200)): add('E09', '待改善', f'cause_record.checks 每項需可由程式檢查（metric 只能是 {list(AH.METRICS)}）並說明成立代表什麼')
    # ── E10 原因判斷錯誤檢討 ──
    need = [x for x in (crev or {}).get('items', []) if x.get('needs_postmortem')]
    if need:
        cm = ins.get('cause_review_commentary')
        have = {(x.get('made_on'), x.get('horizon')) for x in cm or [] if isinstance(x, dict) and nonempty(x.get('what_wrong'), 300) and len(x.get('what_wrong', '')) >= 20 and nonempty(x.get('improve'), 300)}
        for x in need:
            if (x['made_on'], x['horizon']) not in have: add('E10', '待改善', f'{x["made_on"]} 的原因判斷（{x["horizon"]}）與方向預測結果不一致（{x["mismatch"]}），必須在 cause_review_commentary 檢討：{{made_on, horizon, what_wrong, improve}}')
    return P


def check_msgs(date, ins):
    """給 analysis_history.validate 用：只在啟用日之後檢查；全部不合格都會擋下發布。"""
    if date < ACTIVE_FROM: return []
    return [f'[{x["code"]}｜{x["sev"]}] {x["msg"]}' for x in checks(date, ins, rj(CAND, {}), rj(AH.REGISTER, {'items': []}), rj(CREV / f'{date}.json', {'items': []}))]


# ───────── 存檔與 1／3／5 日覆盤 ─────────
def trading_after(day, n):
    d = dt.date.fromisoformat(day); k = 0
    while k < n:
        d += dt.timedelta(days=1)
        if not AH.is_closed(d.isoformat()): k += 1
    return d.isoformat()


def save_record(date, ins):
    ca = ins.get('cause_analysis')
    if date < ACTIVE_FROM or not isinstance(ca, dict): return False
    p = CAUSES / f'{date}.json'
    if p.exists(): return False                      # 只新增、不改寫
    cr = ca.get('cause_record') or {}
    wj(p, {'date': date, 'catalyst_status': ca.get('catalyst_status'), 'primary_cause': cr.get('primary_cause'), 'direction': cr.get('direction'), 'confidence': cr.get('confidence'), 'direction_prediction_ids': cr.get('direction_prediction_ids'),
           'checks': cr.get('checks'), 'hypotheses': ca.get('hypotheses') or [], 'sources': (ca.get('search') or {}).get('sources')})
    return True


def cmd_review(date):
    F = AH.load_facts(); done = set()
    for p in CREV.glob('*.json'):
        for it in rj(p, {'items': []})['items']: done.add((it['made_on'], it['horizon']))
    cur = rj(CREV / f'{date}.json', {'items': []}); items = cur['items']
    for cp in sorted(CAUSES.glob('*.json')):
        c = rj(cp); mo = c['date']
        for h, n in HORIZON_N.items():
            v = trading_after(mo, n)
            if v > date or (mo, h) in done: continue
            res = []
            for ck in [x for x in c.get('checks') or [] if x['horizon'] == h]:
                r, actual, detail = AH.evaluate({'metric': ck['metric'], 'op': ck['op'], 'value': ck['value'], 'verify_on': v}, mo, F); res.append({'id': ck['id'], 'result': r, 'actual': actual, 'detail': detail})
            if not res or any(x['result'] in ('待驗證', '資料缺') for x in res): continue
            okn = sum(1 for x in res if x['result'] == '成立'); verdict = '原因獲支持' if okn == len(res) else ('原因未獲支持' if okn == 0 else '部分支持')
            # 方向預測：用該原因判斷對應的方向預測在 reviews/ 的結果
            dres = []
            for pid in c.get('direction_prediction_ids') or []:
                for rp in AH.REV.glob('*.json'):
                    for it in rj(rp, {'items': []})['items']:
                        if it['prediction_id'] == pid: dres.append(it['result'])
            dir_ok = bool(dres) and all(x == '成立' for x in dres); dir_bad = any(x == '不成立' for x in dres)
            mism = '方向猜對但原因未獲支持' if dir_ok and verdict == '原因未獲支持' else ('方向猜錯但原因獲支持' if dir_bad and verdict == '原因獲支持' else '')
            items.append({'made_on': mo, 'horizon': h, 'verify_on': v, 'primary_cause': c.get('primary_cause'), 'confidence': c.get('confidence'), 'checks': res, 'cause_verdict': verdict, 'direction_results': dres, 'needs_postmortem': bool(mism), 'mismatch': mism})
    wj(CREV / f'{date}.json', {'date': date, 'items': items}); cmd_scoreboard()
    print(f'{date} 原因判斷覆盤：本日到期 {len([i for i in items])} 筆（累計）')


def cmd_scoreboard():
    n = {}
    for p in sorted(CREV.glob('*.json')):
        for it in rj(p, {'items': []})['items']:
            b = n.setdefault(it['horizon'], {'原因獲支持': 0, '部分支持': 0, '原因未獲支持': 0, '方向對原因錯': 0, '方向錯原因對': 0})
            b[it['cause_verdict']] += 1
            if it['mismatch'] == '方向猜對但原因未獲支持': b['方向對原因錯'] += 1
            if it['mismatch'] == '方向猜錯但原因獲支持': b['方向錯原因對'] += 1
    wj(HIST / 'cause_scoreboard.json', {'note': '「原因判斷」準確度，與方向預測分開計算；樣本不足 10 筆不得解讀為準確率', 'by_horizon': n})


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('cmd', choices=['daily', 'backfill', 'review']); ap.add_argument('--date'); ap.add_argument('--days', type=int, default=5)
    a = ap.parse_args(); today = dt.datetime.now(ZoneInfo('Asia/Taipei')).strftime('%Y-%m-%d')
    if a.cmd == 'backfill': cmd_backfill(a.days)
    elif a.cmd == 'daily': cmd_daily(a.date or today)
    else: cmd_review(a.date or today)


if __name__ == '__main__':
    main()
