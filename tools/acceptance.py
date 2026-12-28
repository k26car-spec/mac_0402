#!/usr/bin/env python3
"""V2.0／投資假設重驗 驗收引擎。每條規則獨立判定，狀態只有五種：

  通過｜未通過｜未觸發｜資料不足｜待改善

  python3 tools/acceptance.py run [--date YYYY-MM-DD] [--no-write]   驗收「已發布的最新交易日」，並把結果累積進 acceptance_state.json
  python3 tools/acceptance.py show                                    顯示累積狀態

鐵則（使用者 2026-12-25 指示）
 1. 「未觸發」的規則（例如當天沒有反彈、沒有重大事件、沒有連假）永遠不得列為通過；它會一直保留為「未觸發（待驗）」，直到某個交易日真的觸發並通過驗證。
 2. 休市日（含雲端排程依規則略過）不算 V2 驗收：所有分析規則該日都是「未觸發」；休市日只驗證「正確略過、沒有半套發布」。
 3. 累積狀態：某規則曾經在觸發日通過，且之後沒有未通過，才算「已驗收」；曾未通過的，須之後重新觸發並通過才算解除。
 4. 驗收只驗「程式與規則能不能運作、輸出是否符合規格、數字是否與程式一致」，不證明 AI 的投資判斷正確。
"""
import argparse, datetime as dt, json, sys
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import analysis_history as AH

REPO = AH.REPO
HIST = AH.HIST
STATE = HIST / 'acceptance_state.json'
REPORT_DIR = HIST / 'acceptance'
S_PASS, S_FAIL, S_NOT, S_GAP, S_IMP = '通過', '未通過', '未觸發', '資料不足', '待改善'
# 分階段驗收（避免互相卡住）：
#  階段一（V2 核心功能、資料正確性、預測存檔）＝ A、B、D 系列；階段二（投資假設、分級重驗、反證機制）＝ C 系列。
#  「核心規則」＝只要是交易日且已發布就一定會觸發的規則；階段是否通過只看核心規則＋當天已觸發的規則，
#  不依賴任何「條件式」規則（反彈、重大事件、連假、不成立的預測…）。條件式規則永遠進「持續追蹤」，觸發後再驗，沒觸發不算通過。
CORE = {1: ('A01', 'A02', 'A03', 'A05', 'B06', 'B07', 'B08'), 2: ('C01', 'C02', 'C05', 'C06', 'C11'), 3: ('E01', 'E02', 'E03', 'E04', 'E05', 'E09')}   # 階段三＝V2.2 每日原因追查與因果分析


def phase_of(rule_id): return 3 if rule_id.startswith('E') else (2 if rule_id.startswith('C') else 1)


def rj(p, d=None): return json.loads(p.read_text()) if p.exists() else d


class Ctx:
    def __init__(self, day):
        self.day = day; self.closed = AH.is_closed(day)
        self.market = rj(REPO / 'docs' / 'market-analysis.json', {}); self.ins = self.market.get('insight') or {}
        self.regime = rj(REPO / 'docs' / 'market-regime.json', {}); self.depth = rj(REPO / 'docs' / 'market-depth.json', {}); self.thesis = rj(REPO / 'docs' / 'thesis-status.json')
        self.risk_reg = rj(AH.REGISTER, {'items': []}); self.thesis_reg = rj(REPO / 'docs' / 'analysis-history' / 'thesis_register.json', {})
        self.pred = rj(AH.PRED / f'{day}.json'); self.rev = rj(AH.REV / f'{day}.json', {'items': []}); self.score = rj(AH.HIST / 'scoreboard.json', {})
        self.published = self.ins.get('as_of') == day
        self._problems = None
    @property
    def problems(self):
        if self._problems is None: self._problems = [x for x in AH.validate(self.day, str(REPO / 'docs' / 'market-analysis.json')) if not x.startswith('[E')]   # E 系列由階段三自己判定，不拖累階段一
        return self._problems


def R(i, title, group, trig, check):
    return {'id': i, 'title': title, 'group': group, 'trigger': trig, 'check': check}


def P(detail): return S_PASS, detail
def F(detail): return S_FAIL, detail
def G(detail): return S_GAP, detail


def need_published(c):
    return c.published


def rules():
    t = lambda c: (not c.closed)
    pub = lambda c: (not c.closed) and c.published
    thesis_on = lambda c: pub(c) and bool(c.thesis) and c.thesis.get('as_of') == c.day
    rb = lambda c: pub(c) and (c.depth.get('rebound') or {}).get('active') and c.depth.get('as_of') == c.day
    major = lambda c: pub(c) and (c.depth.get('major_event_required') or {}).get('required') and c.depth.get('as_of') == c.day
    hol = lambda c: pub(c) and c.depth.get('as_of') == c.day and bool((c.depth.get('calendar') or {}).get('long_holiday_within_10_trading_days'))
    rv_level = lambda n: (lambda c: thesis_on(c) and (c.thesis['reverify'].get('level') or 0) >= n and c.thesis['reverify'].get('required'))

    def a01(c): return P(f'已發布 {c.day} 的分析') if c.published else F(f'網站 insight.as_of 是 {c.ins.get("as_of")}，不是 {c.day}：交易日沒有發布')
    def a02(c): return P('自檢通過') if not c.problems else F('自檢未通過：' + '；'.join(c.problems[:3]))
    def a03(c):
        code, rg = (c.ins.get('status') or {}).get('code'), (c.regime.get('state') or {}).get('code')
        if not rg: return G('沒有程式燈號')
        return P(f'AI 燈號 {code} 與程式一致') if code == rg else (P(f'AI 燈號 {code} 與程式 {rg} 不同，但有 status_override 與理由') if (c.ins.get('status_override') or {}).get('reason') else F(f'AI 燈號 {code} ≠ 程式 {rg}，且沒有 override'))
    def a04_trig(c):
        gaps = (c.depth.get('data_gaps') or []) + ((c.ins.get('risk_basis') or {}).get('data_gaps') or [])
        return pub(c) and bool(gaps)
    def a04(c):
        conf = (c.ins.get('status') or {}).get('confidence'); gaps = (c.ins.get('risk_basis') or {}).get('data_gaps') or []
        return P(f'有資料缺口 {len(gaps)} 項，信心為「{conf}」未標高') if conf != '高' else F('有資料缺口但判斷信心仍是「高」')
    def a05(c):
        if not c.pred: return F('沒有存檔當天預測')
        bad = AH.cmd_chain(); h = {p['horizon'] for p in c.pred['predictions']}
        return P(f'存檔 {len(c.pred["predictions"])} 筆、雜湊鏈完整、涵蓋 {sorted(h)}') if not bad and {'1d', '5d', '20d'} <= h else F(f'雜湊鏈問題 {bad[:2]}；涵蓋 {sorted(h)}')
    def a06_trig(c): return pub(c) and bool(c.rev.get('items'))
    def a06(c):
        mine = {x.get('prediction_id'): x.get('result') for x in ((c.ins.get('review') or {}).get('items') or [])}; truth = {x['prediction_id']: x['result'] for x in c.rev['items']}
        return P(f'覆盤 {len(truth)} 筆，AI 填寫與程式判定一致') if mine == truth else F(f'AI 覆盤與程式不一致：{sorted(set(mine.items()) ^ set(truth.items()))[:3]}')
    def a07_trig(c): return pub(c) and any(x['result'] == '不成立' for x in c.rev.get('items', []))
    def a07(c):
        cm = ((c.ins.get('review') or {}).get('commentary') or {})
        ok = bool(cm.get('wrong')) and len(str(cm.get('error_source', ''))) >= 10 and len(str(cm.get('improve', ''))) >= 10
        return P('有錯誤檢討（錯在哪、錯因、改進）') if ok else F('有不成立的預測，但錯誤檢討不完整（wrong／error_source／improve）')
    def b01(c):
        rbk = c.depth['rebound']; n = len(rbk.get('checks') or []); rv = c.ins.get('rebound_view'); tag = any(p.get('tag') == 'rebound' for p in c.ins.get('predictions') or [])
        if n != 12: return F(f'程式只產生 {n} 項檢查（應為 12）')
        sc = rbk['score']
        return P(f'12 項檢查齊全（適用 {sc["applicable"]}、符合 {sc["passed"]}、待AI／不適用 {sc["unknown_or_ai"]}）；rebound_view 與反彈預測齊全') if rv and tag else F('反彈日缺 rebound_view 或 tag=rebound 預測')
    def b02_trig(c): return pub(c) and bool(c.ins.get('risk_tracking') or c.risk_reg.get('items'))
    def b02(c):
        ids = {r['id'] for r in c.ins.get('risk_tracking') or []}; open_prev = [x for x in c.risk_reg.get('items', []) if x.get('current_status') != '風險解除']
        miss = [x['id'] for x in open_prev if x['id'] not in ids]
        return P(f'追蹤清單 {len(c.risk_reg.get("items", []))} 項，未解除項目都有更新、下一驗證日齊全') if not miss and (AH.REGISTER.exists() or not c.ins.get('risk_tracking')) else F(f'未解除項目消失或清單檔缺：{miss}')
    def b03_trig(c): return pub(c) and any(r.get('status') == '風險解除' for r in c.ins.get('risk_tracking') or [])
    def b03(c): return P('標示風險解除的項目都有程式驗證成立的條件（自檢已核對）') if not [x for x in c.problems if '風險解除' in x] else F('風險解除缺充分證據：' + '；'.join(x for x in c.problems if '風險解除' in x)[:200])
    def b04(c):
        es = c.ins.get('event_scenarios') or []; ok = es and all(e.get('source_type') in AH.SOURCE_TYPES for e in es)
        return P(f'{len(es)} 項事件情境，來源分級完整') if ok else F('大幅波動日缺事件情境或來源分級')
    def b05(c):
        sc = c.ins.get('supply_chain') or []; ok = sc and all(isinstance(s.get('first_fallers_vs_most_damaged'), dict) for s in sc)
        return P(f'{len(sc)} 項供應鏈傳導，皆檢查「最先下跌 vs 基本面受損最大」') if ok else F('大幅波動日缺供應鏈傳導或未檢查最先下跌者')
    def b06_trig(c): return pub(c) and bool((c.depth.get('valuation') or {}).get('pe')) and c.depth.get('as_of') == c.day
    def b06(c):
        vv = c.ins.get('valuation_view') or {}; dr = vv.get('drivers') or {}; ok = all(k in dr for k in AH.DRIVERS)
        pe = str((c.depth['valuation'] or {}).get('pe'))
        return P(f'估值分析六類成因齊全，並引用程式加權本益比 {pe}') if ok and (pe in json.dumps(vv, ensure_ascii=False) or f'{float(pe):.1f}' in json.dumps(vv, ensure_ascii=False)) else F('估值分析缺成因或未引用程式本益比')
    def b07(c):
        bv = c.ins.get('breadth_view') or {}; prim = ((c.depth.get('index_decomposition') or {}).get('classification') or {}).get('primary')
        return P(f'廣度分類 {bv.get("classification")} 與程式一致並有調和說明') if (bv.get('classification') == prim or bv.get('classification_override')) and bv.get('reconcile') else F(f'廣度分類與程式（{prim}）不符或缺調和說明')
    def b08(c):
        tl = c.ins.get('timeline') or []; hs = {x.get('horizon') for x in tl}
        return P('八個期間齊全，程式日曆事件都已列入（自檢核對）') if set(AH.HORIZON_LABELS) <= hs and not [x for x in c.problems if '漏列程式日曆' in x] else F('時間軸缺期間或漏列程式日曆事件')
    def b09(c):
        ha = c.ins.get('holiday_analysis') or {}; lh = c.depth['calendar']['long_holiday_within_10_trading_days']
        return P(f'連休 {lh["closed_range"][0]}～{lh["closed_range"][1]} 的外部事件、海外市場、跳空風險分析齊全') if all(ha.get(k) for k in ('external_events', 'overseas_markets', 'gap_risk')) else F('未來10個交易日內有連續休市，但缺長假前跳空風險分析')
    def c01(c):
        days = [r for r in c.thesis_reg.get('days', []) if r['date'] == c.day]
        return P(f'登記簿已記錄 {len(days)} 條假設的當日狀態（含無變化）') if len(days) == len(c.thesis['theses']) else F(f'登記簿只記錄 {len(days)}／{len(c.thesis["theses"])} 條假設')
    def c02(c):
        need = {(x['thesis_id'], x['condition_id']) for x in c.thesis.get('ai_conditions_needed', [])}; got = {(u.get('thesis_id'), u.get('condition_id')) for u in (c.ins.get('thesis_view') or {}).get('ai_conditions', [])}
        return P(f'{len(need)} 個 AI 查證條件當日全部更新') if need <= got else F(f'AI 查證條件未更新：{sorted(need - got)}')
    def c03(n):
        def f(c):
            rv = {r.get('thesis_id') for r in (c.ins.get('thesis_view') or {}).get('reviews', [])}; allids = {t['id'] for t in c.thesis['theses']}
            return P(f'{n} 級重驗：全部 {len(allids)} 條假設都有支持／反方／失效條件／下次驗證') if allids <= rv and not [x for x in c.problems if 'reviews' in x] else F(f'{n} 級重驗缺 {sorted(allids - rv)} 或欄位不全')
        return f
    def c04_trig(c): return thesis_on(c) and any(x['type'] != 'move' for x in c.thesis['reverify']['triggers'])
    def c04(c): return P('異常觸發（' + '、'.join(x['id'] for x in c.thesis['reverify']['triggers'] if x['type'] != 'move') + '）已強制重驗') if not [x for x in c.problems if '必須重驗' in x] else F('異常觸發日未完成重驗')
    def c05(c):
        ok = all(t['status'] in ('成立', '受損', '已破壞', '待確認') and t['horizon_class'] in ('短期價格波動', '中期趨勢轉弱', '長期投資價值受損', '無') for t in c.thesis['theses'])
        return P('四種狀態與三種期間分類齊全') if ok else F('狀態或期間分類不在規格內')
    def c06(c):
        import thesis as TH; pr = TH.verify_defs(); return P('六條原始假設與登記簿雜湊一致') if not pr else F('；'.join(pr))
    dirp = lambda d: (lambda c: thesis_on(c) and c.thesis['reverify'].get('direction') == d)
    def c07(c): return P('大跌日已回答假設條件是否被破壞，且與程式狀態一致') if not [x for x in c.problems if '大跌日' in x] else F('；'.join(x for x in c.problems if '大跌日' in x)[:200])
    def c08(c): return P('大漲日已回答原利空是否消失，且未在假設受損時宣稱解除') if not [x for x in c.problems if '大漲日' in x] else F('；'.join(x for x in c.problems if '大漲日' in x)[:200])
    def c09(c): return P('盤整日已檢查市場內部是否悄悄轉弱／轉強') if not [x for x in c.problems if '盤整日' in x] else F('；'.join(x for x in c.problems if '盤整日' in x)[:200])
    def c10(c): return P(f'觸發事件已登記並追蹤（累計 {len(c.thesis_reg.get("events", []))} 筆）') if c.thesis_reg.get('events') and c.thesis_reg['events'][-1]['date'] == c.day else F('觸發日沒有寫入觸發事件登記')
    def c11(c):
        bad = [x for x in c.problems if '買賣' in x or 'escalates_trade' in x or '原始假設不得修改' in x]
        return P('未經回測驗證的門檻只提高研究強度，沒有買賣建議字樣，也沒有改寫原始假設') if not bad else F('；'.join(bad)[:200])
    import cause_analysis as CA
    e_on = lambda c: pub(c) and c.day >= CA.ACTIVE_FROM
    def e_res(code, ok_text):
        def f(c):
            ms = [x for x in CA.checks(c.day, c.ins, rj(CA.CAND, {}), c.risk_reg, rj(CA.CREV / f'{c.day}.json', {'items': []})) if x['code'] == code]
            if not ms: return P(ok_text)
            det = '；'.join(x['msg'] for x in ms)[:260]
            return (F(det) if any(x['sev'] == '未通過' for x in ms) else (S_IMP, det))
        return f
    e10_trig = lambda c: e_on(c) and any(x.get('needs_postmortem') for x in rj(CA.CREV / f'{c.day}.json', {'items': []})['items'])
    def d01_trig(c): return c.closed
    def d01(c):
        return P(f'{c.day} 休市：沒有發布當日分析、沒有存預測（正確略過）；注意：這不算 V2 驗收') if not c.published and not c.pred else F('休市日卻有當日分析或預測存檔')
    return [
        R('D01', '休市日正確略過（不算 V2 驗收）', '流程', d01_trig, d01),
        R('A01', '交易日已發布當日分析', '流程', t, a01), R('A02', '發布前自檢通過', '流程', pub, a02), R('A03', '燈號與程式一致', '流程', pub, a03),
        R('A04', '資料不足時降低判斷信心、列出缺口', '誠實度', a04_trig, a04), R('A05', '預測存檔與雜湊鏈', '預測與覆盤', pub, a05),
        R('A06', '自動覆盤與 AI 填寫一致', '預測與覆盤', a06_trig, a06), R('A07', '預測不成立時的錯誤檢討', '預測與覆盤', a07_trig, a07),
        R('B01', '12 項反彈品質檢查與 A~G 分類', 'V2', rb, b01), R('B02', '風險追蹤清單（未解除項目不消失）', 'V2', b02_trig, b02), R('B03', '風險解除需有程式可驗證的證據', 'V2', b03_trig, b03),
        R('B04', '重大事件情境（來源分級）', 'V2', major, b04), R('B05', '產業風險傳導（最先下跌 vs 受損最大）', 'V2', major, b05), R('B06', '估值變化分析（引用程式本益比）', 'V2', b06_trig, b06),
        R('B07', '指數還原與市場廣度分類', 'V2', lambda c: pub(c) and c.depth.get('as_of') == c.day, b07), R('B08', '未來事件時間軸八個期間', 'V2', lambda c: pub(c) and c.depth.get('as_of') == c.day, b08),
        R('B09', '連假前跳空風險分析', 'V2', hol, b09),
        R('C01', '投資假設每日狀態寫入登記簿（含無變化）', '假設重驗', thesis_on, c01), R('C02', 'AI 查證條件每日更新', '假設重驗', thesis_on, c02),
        R('C03a', '大盤 1 級（±1%）強制重驗', '假設重驗', rv_level(1), c03(1)), R('C03b', '大盤 2 級（±2%）強制重驗', '假設重驗', rv_level(2), c03(2)), R('C03c', '大盤 3 級（±3%）強制重驗', '假設重驗', rv_level(3), c03(3)),
        R('C04', '異常事件觸發強制重驗（不論漲跌幅）', '假設重驗', c04_trig, c04), R('C05', '四種狀態與短中長期分類', '假設重驗', thesis_on, c05), R('C06', '原始假設未被改動', '假設重驗', thesis_on, c06),
        R('C07', '大跌日：假設條件是否破壞', '假設重驗', dirp('down'), c07), R('C08', '大漲日：原利空是否消失', '假設重驗', dirp('up'), c08), R('C09', '盤整日：內部悄悄轉弱／轉強', '假設重驗', dirp('flat'), c09),
        R('E01', '導火線追查：前3個交易日＋休市期間、多來源交叉查證、市場反應時間', '原因追查', e_on, e_res('E01', '搜尋範圍、來源類型與市場反應時間齊全')),
        R('E02', '因果六段：導火線／傳導／資金／放大／結果／持續時間（不只描述漲跌）', '原因追查', e_on, e_res('E02', '因果六段齊全')),
        R('E03', '反方證據與矛盾分析（含程式找到的矛盾）', '原因追查', e_on, e_res('E03', '反方證據與矛盾分析齊全')),
        R('E04', '消息時序與新鮮度（早於市場反應、不用盤後消息、不引用過期消息）', '原因追查', e_on, e_res('E04', '消息時序與新鮮度合格')),
        R('E05', '未證實推論不得寫成事實', '原因追查', e_on, e_res('E05', '推論與事實分級合格')),
        R('E06', '查無明確原因時的假設（最多3項，支持／反方／信心／驗證／推翻）', '原因追查', lambda c: e_on(c) and (c.ins.get('cause_analysis') or {}).get('catalyst_status') not in (None, '已確認'), e_res('E06', '假設齊全，未編造因果')),
        R('E07', '風險延續追蹤（反彈不等於風險消失）', '原因追查', e_on, e_res('E07', '未解除風險持續追蹤')),
        R('E08', '連動3日資金輪動與選股（只用程式候選）', '原因追查', e_on, e_res('E08', '3日輪動與候選齊全')),
        R('E09', '原因判斷存檔（供1／3／5日覆盤）', '原因追查', e_on, e_res('E09', '原因判斷已存檔且可由程式覆盤')),
        R('E10', '原因判斷與方向預測不一致時的檢討', '原因追查', e10_trig, e_res('E10', '已檢討原因判斷的偏差')),
        R('C10', '重驗觸發事件登記與後續追蹤', '假設重驗', lambda c: thesis_on(c) and c.thesis['reverify'].get('required'), c10), R('C11', '未驗證門檻只提高研究強度（無買賣訊號）', '假設重驗', thesis_on, c11),
    ]


def evaluate(day):
    c = Ctx(day); out = []
    for r in rules():
        try:
            trig = bool(r['trigger'](c))
        except Exception as e:
            out.append({'id': r['id'], 'title': r['title'], 'group': r['group'], 'phase': phase_of(r['id']), 'core': r['id'] in CORE[phase_of(r['id'])], 'status': S_GAP, 'detail': f'觸發條件資料不足：{str(e)[:80]}'}); continue
        if not trig:
            why = '休市日' if c.closed and r['id'] != 'D01' else ('當日尚未發布分析' if not c.published and not c.closed and r['id'] != 'A01' else '今天沒有符合觸發條件')
            out.append({'id': r['id'], 'title': r['title'], 'group': r['group'], 'phase': phase_of(r['id']), 'core': r['id'] in CORE[phase_of(r['id'])], 'status': S_NOT, 'detail': why}); continue
        try: st, d = r['check'](c)
        except Exception as e: st, d = S_GAP, f'檢查時資料不足：{str(e)[:100]}'
        out.append({'id': r['id'], 'title': r['title'], 'group': r['group'], 'phase': phase_of(r['id']), 'core': r['id'] in CORE[phase_of(r['id'])], 'status': st, 'detail': d})
    return out



def stage_verdict(results, phase):
    """單日階段判定。回傳 (結論, 說明)。結論：通過／未通過／待驗（今天無法判定，例如休市日、尚未啟用）。
    通過＝該階段所有核心規則都通過，且該階段當天已觸發的規則沒有任何未通過／資料不足／待改善。條件式規則沒觸發不影響、也不算通過。"""
    rs = [r for r in results if r.get('phase', 1) == phase]; core = [r for r in rs if r.get('core')]
    if not core or all(r['status'] == S_NOT for r in core):
        return '待驗', ('今天沒有符合觸發條件的核心規則（休市日、未發布或尚未啟用）' if phase == 1 else '尚未啟用或今天沒有核心規則觸發')
    bad = [r for r in rs if r['status'] in (S_FAIL, S_GAP, S_IMP)]
    if bad: return '未通過', '；'.join(f'{r["id"]}{r["status"]}' for r in bad)
    notrun = [r['id'] for r in core if r['status'] == S_NOT]
    if notrun: return '待驗', '核心規則未全部觸發：' + '、'.join(notrun)
    pend = [r['id'] for r in rs if not r.get('core') and r['status'] == S_NOT]
    return '通過', f'核心規則 {len(core)} 條全部通過；條件式規則 {len(pend)} 條今天未觸發，轉為持續追蹤（不算通過）'


def merge_state(state, day, results):
    """累積：某規則的總體狀態＝最近一次「觸發日」的結果；從未觸發＝未觸發（待驗）。"""
    rules_ = state.setdefault('rules', {})
    for r in results:
        s = rules_.setdefault(r['id'], {'title': r['title'], 'group': r['group'], 'history': [], 'first_triggered_on': None, 'last_triggered_status': None, 'passed_days': [], 'failed_days': []})
        s['title'] = r['title']; s['group'] = r['group']
        if not any(h['day'] == day for h in s['history']): s['history'].append({'day': day, 'status': r['status'], 'detail': r['detail']})
        if r['status'] != S_NOT:
            s['first_triggered_on'] = s['first_triggered_on'] or day; s['last_triggered_status'] = r['status']
            if r['status'] == S_PASS and day not in s['passed_days']: s['passed_days'].append(day)
            if r['status'] == S_FAIL and day not in s['failed_days']: s['failed_days'].append(day)
    st = state.setdefault('stages', {})
    for ph in (1, 2, 3):
        st.setdefault(str(ph), {'history': [], 'first_passed_on': None})
        v, why = stage_verdict(results, ph); s = st[str(ph)]
        if not any(h['day'] == day for h in s['history']): s['history'].append({'day': day, 'verdict': v, 'detail': why})
        s['latest'] = {'day': day, 'verdict': v, 'detail': why}
        if v == '通過' and not s['first_passed_on']: s['first_passed_on'] = day
    state['updated_on'] = day; return state


def overall(s):
    if s['first_triggered_on'] is None: return '未觸發（待驗）'
    ls = s['last_triggered_status']
    return {S_PASS: '已驗收' + ('（曾有未通過，已重新通過）' if s['failed_days'] else ''), S_FAIL: '未通過（待修正後重新觸發驗證）', S_GAP: '資料不足（待補）', S_IMP: '待改善'}[ls]


def render(day, results, state):
    cnt = {}
    for r in results: cnt[r['status']] = cnt.get(r['status'], 0) + 1
    st = state.get('stages', {})
    stage = ['| 驗收階段 | 今日判定 | 首次通過日 | 說明 |', '|---|---|---|---|']
    for ph, name in ((1, '階段一：V2 核心功能、資料正確性、預測存檔'), (2, '階段二：投資假設、分級重驗、反證機制（啟用後）'), (3, '階段三：每日原因追查與因果分析（2026-12-29 起）')):
        s = st.get(str(ph), {}); lt = s.get('latest', {}); stage.append(f'| {name} | {lt.get("verdict", "—")} | {s.get("first_passed_on") or "—"} | {lt.get("detail", "")[:90]} |')
    pend = [i for i, s in state['rules'].items() if s['first_triggered_on'] is None]
    L = [f'# 驗收報告 {day}', '', *stage, '', f'持續追蹤（尚未觸發、不算通過）：{len(pend)} 條——' + ('、'.join(pend) if pend else '無'), '', f'今日（{day}）：' + '、'.join(f'{k} {v}' for k, v in cnt.items()), '',
         '| 規則 | 今日狀態 | 累計總體狀態 | 說明 |', '|---|---|---|---|']
    for r in results:
        s = state['rules'][r['id']]; L.append(f'| {r["id"]} {r["title"]} | {r["status"]} | {overall(s)} | {r["detail"][:110]} |')
    tot = {}
    for s in state['rules'].values(): tot[overall(s).split('（')[0]] = tot.get(overall(s).split('（')[0], 0) + 1
    L += ['', '累計：' + '、'.join(f'{k} {v}' for k, v in tot.items()), '「未觸發」不算通過：必須等到符合條件的交易日再驗。休市日不算 V2 驗收。']
    return '\n'.join(L)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('cmd', choices=['run', 'show']); ap.add_argument('--date'); ap.add_argument('--no-write', action='store_true'); a = ap.parse_args()
    state = rj(STATE, {'rules': {}})
    if a.cmd == 'show':
        for i, s in state['rules'].items(): print(f'{i:5}{s["title"][:30]:<32}{overall(s)}')
        return
    day = a.date or dt.datetime.now(ZoneInfo('Asia/Taipei')).strftime('%Y-%m-%d')
    res = evaluate(day); state = merge_state(state, day, res); md = render(day, res, state)
    if not a.no_write:
        STATE.parent.mkdir(parents=True, exist_ok=True); STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1)); REPORT_DIR.mkdir(parents=True, exist_ok=True)
        (REPORT_DIR / f'{day}.md').write_text(md); (REPORT_DIR / f'{day}.json').write_text(json.dumps({'day': day, 'results': res}, ensure_ascii=False, indent=1))
    print(md)


if __name__ == '__main__':
    main()
