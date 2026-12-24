"""tools/analysis_history.py 的離線測試：判定、不可改寫、雜湊鏈、計分板、發布前自檢。"""
import copy, datetime as dt, json, shutil, sys, tempfile, unittest
from pathlib import Path
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import analysis_history as ah

FIX = json.loads((ROOT / 'tests' / 'market_fixtures' / 'market_with_insight.json').read_text())

def facts(rows):
    """rows: {日期: (close, low, high, foreign, oi, margin_bal, margin_chg, turnover)}"""
    return {d: {'date': d, 'taiex': {'close': c, 'low': lo, 'high': hi, 'turnover': tv}, 'flows': {'foreign': fo, 'trust': 0.0, 'dealer': 0.0, 'total': fo}, 'tx_foreign_oi': oi, 'margin': {'balance': mb, 'change': mc}}
            for d, (c, lo, hi, fo, oi, mb, mc, tv) in rows.items()}

class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); h = Path(self.tmp.name) / 'analysis-history'
        self.old = (ah.HIST, ah.PRED, ah.REV, ah.FACTS, ah.INS)
        ah.HIST, ah.PRED, ah.REV, ah.FACTS, ah.INS = h, h / 'predictions', h / 'reviews', h / 'facts', h / 'insights'
        for p in (ah.PRED, ah.REV, ah.FACTS): p.mkdir(parents=True)
        self.market = Path(self.tmp.name) / 'market.json'
        self.old_sigbt = ah.SIGBT; ah.SIGBT = Path(self.tmp.name) / 'no_backtest.json'   # 預設不啟用預警有效性檢查
        self.old_rg0 = ah.REGIME; ah.REGIME = Path(self.tmp.name) / 'no_regime.json'     # 預設不啟用統一燈號檢查
        import thesis as _TH; self._TH = _TH; self.old_th = (ah.THESIS_STATUS, _TH.OUT, _TH.REG, _TH.DEFS)
        ah.THESIS_STATUS = Path(self.tmp.name) / 'no_thesis_status.json'; _TH.OUT = Path(self.tmp.name) / 'th_status.json'; _TH.REG = Path(self.tmp.name) / 'th_reg.json'   # 預設不啟用投資假設重驗檢查，也不寫真實登記簿
        self.old_hol = (ah.HOLIDAYS, ah.SUPPLEMENT); ah.HOLIDAYS = Path(self.tmp.name) / 'hol.json'; ah.SUPPLEMENT = Path(self.tmp.name) / 'supp.json'   # 預設不使用真實休市表
        self.old_v2 = (ah.DEPTH_JSON, ah.REGISTER); ah.DEPTH_JSON = Path(self.tmp.name) / 'no_depth.json'; ah.REGISTER = Path(self.tmp.name) / 'risk_register.json'   # 預設不啟用 V2 檢查
    def tearDown(self):
        ah.SIGBT = self.old_sigbt
        ah.REGIME = self.old_rg0
        ah.DEPTH_JSON, ah.REGISTER = self.old_v2
        ah.HOLIDAYS, ah.SUPPLEMENT = self.old_hol
        ah.THESIS_STATUS, self._TH.OUT, self._TH.REG, self._TH.DEFS = self.old_th
        ah.HIST, ah.PRED, ah.REV, ah.FACTS, ah.INS = self.old; self.tmp.cleanup()

    def write_market(self, m): self.market.write_text(json.dumps(m, ensure_ascii=False))
    def write_facts(self, rows):
        for d, f in facts(rows).items(): (ah.FACTS / f'{d}.json').write_text(json.dumps(f))


class TestEvaluate(Base):
    F = facts({'2026-12-23': (37271.13, 37263.14, 38658.49, 104.37, -98603, 4202.3, -41.03, 7329.87), '2026-12-24': (37500.0, 37100.0, 37700.0, 60.0, -97000, 4190.0, -12.3, 6500.0),
               '2026-12-25': (36600.0, 36500.0, 37600.0, -30.0, -99000, 4150.0, -40.0, 7000.0)})
    def ev(self, **k): return ah.evaluate({'verify_on': '2026-12-25', 'metric': 'taiex_close', 'op': 'gt', 'value': 0, **k}, '2026-12-23', self.F)
    def test_each_metric(self):
        self.assertEqual(self.ev(metric='taiex_close', op='lt', value=37000)[0:2], ('成立', 36600.0))
        self.assertEqual(self.ev(metric='taiex_low_min', op='lt', value=36743.82)[0], '成立')          # 期間最低 36,500
        self.assertEqual(self.ev(metric='taiex_high_max', op='gt', value=37700)[0], '不成立')          # 期間最高 37,700 不大於 37,700
        self.assertEqual(self.ev(metric='foreign_flow_sum', op='gt', value=0)[0:2], ('成立', 30.0))     # 60-30
        self.assertEqual(self.ev(metric='taiex_return_pct', op='lt', value=-1)[0], '成立')              # 36600/37271.13-1 = -1.8%
        self.assertEqual(self.ev(metric='tx_foreign_oi', op='lt', value=-98000)[0], '成立')
        self.assertEqual(self.ev(metric='margin_balance', op='lt', value=4200)[0], '成立')
        self.assertEqual(self.ev(metric='margin_change_sum', op='lt', value=-50)[0], '成立')
        self.assertEqual(self.ev(metric='turnover', op='ge', value=7000)[0], '成立')
    def test_pending_until_verify_date(self):
        self.assertEqual(ah.evaluate({'verify_on': '2026-12-30', 'metric': 'taiex_close', 'op': 'gt', 'value': 0}, '2026-12-23', self.F)[0], '待驗證')
    def test_missing_data_is_not_guessed(self):
        F = copy.deepcopy(self.F); F['2026-12-25']['flows']['foreign'] = None
        self.assertEqual(ah.evaluate({'verify_on': '2026-12-25', 'metric': 'foreign_flow_sum', 'op': 'gt', 'value': 0}, '2026-12-23', F)[0], '資料缺')


class TestHistory(Base):
    def test_save_is_immutable_and_chain_detects_tampering(self):
        self.write_market(FIX); self.assertEqual(ah.cmd_save('2026-12-23', str(self.market)), 0)
        p = ah.PRED / '2026-12-23.json'; first = p.read_text()
        m2 = copy.deepcopy(FIX); m2['insight']['predictions'][0]['value'] = 99999; self.write_market(m2)            # 隔天（或重跑）想改掉預測
        self.assertEqual(ah.cmd_save('2026-12-23', str(self.market)), 2); self.assertEqual(p.read_text(), first)      # 保留原版，拒絕改寫
        m3 = copy.deepcopy(FIX); self.write_market(m3)
        # 第二天的檔（內容不同的預測 id）
        m4 = copy.deepcopy(FIX); m4['insight']['predictions'] = [dict(x, id=x['id'].replace('20261223', '20261224')) for x in FIX['insight']['predictions']]; self.write_market(m4)
        ah.cmd_save('2026-12-24', str(self.market)); self.assertEqual(ah.cmd_chain(), [])
        j = json.loads(p.read_text()); j['predictions'][0]['value'] = 1; p.write_text(json.dumps(j, ensure_ascii=False))   # 事後竄改第一天
        bad = ah.cmd_chain(); self.assertTrue(bad and bad[0][0] == '2026-12-23')
    def test_review_judges_once_and_never_rewrites(self):
        self.write_market(FIX); ah.cmd_save('2026-12-23', str(self.market))
        self.write_facts({'2026-12-23': (37271.13, 37263.14, 38658.49, 104.37, -98603, 4202.3, -41.03, 7329.87), '2026-12-24': (37500.0, 37100.0, 37700.0, 60.0, -97000, 4190.0, -12.3, 6500.0)})
        r = ah.cmd_review('2026-12-24'); res = {i['prediction_id']: i['result'] for i in r['items']}
        self.assertEqual(res, {'20261223-01': '成立'})                                                              # 只有 1 日預測到期；其他仍待驗證
        self.write_facts({'2026-12-23': (37271.13, 37263.14, 38658.49, 104.37, -98603, 4202.3, -41.03, 7329.87), '2026-12-24': (20000.0, 100.0, 20000.0, 60.0, -97000, 4190.0, -12.3, 6500.0)})   # 事後把資料改成相反
        r2 = ah.cmd_review('2026-12-24'); self.assertEqual({i['prediction_id']: i['result'] for i in r2['items']}, res)  # 已判定的不重判
    def test_scoreboard_hides_hit_rate_under_10_samples_and_reports_missed_warning(self):
        self.write_market(FIX); ah.cmd_save('2026-12-23', str(self.market))
        (ah.HIST / 'taiex_ohlc.json').write_text(json.dumps({'2026-12-22': [1, 1, 1, 100.0, 1], '2026-12-23': [1, 1, 1, 100.0, 1], '2026-12-31': [1, 1, 1, 95.0, 1], '2027-01-04': [1, 1, 1, 100.0, 1], '2027-01-05': [1, 1, 1, 96.0, 1]}))
        sb = ah.cmd_scoreboard()
        self.assertIsNone(sb['stats']['all']['hit_rate_pct']); self.assertIn('不足 10 筆', sb['stats']['all']['note'])
        miss = [x['date'] for x in sb['warnings']['missed_warnings']]
        self.assertIn('2027-01-05', miss)                  # 12/23 的預警預測只涵蓋到 12/30，1/5 的 -4% 沒有預警＝漏報
        self.assertIn('2026-12-31', miss)                  # 12/31 的 -5% 也不在涵蓋期內（預警 12/23 提出、12/30 到期）→ 漏報
        self.assertEqual(sb['warnings']['big_drop_days_tracked'], 2)


class TestRerun(Base):
    def test_rerun_must_reuse_saved_predictions_and_full_insight_is_archived(self):
        m = copy.deepcopy(FIX); (Path(self.tmp.name) / 'market.json').write_text(json.dumps(m, ensure_ascii=False)); ah.cmd_save('2026-12-23', str(Path(self.tmp.name) / 'market.json'))
        self.assertTrue((ah.INS / '2026-12-23.json').exists())                                                    # 完整分析也存了
        m2 = copy.deepcopy(FIX); m2['insight']['predictions'][0]['value'] = 1; (Path(self.tmp.name) / 'market.json').write_text(json.dumps(m2, ensure_ascii=False))
        P = ah.validate('2026-12-23', str(Path(self.tmp.name) / 'market.json')); self.assertTrue(any('完全相同' in x for x in P))   # 重跑時改了預測 → 擋下
        (Path(self.tmp.name) / 'market.json').write_text(json.dumps(m, ensure_ascii=False)); self.assertEqual(ah.validate('2026-12-23', str(Path(self.tmp.name) / 'market.json')), [])   # 原樣沿用 → 通過


class TestValidate(Base):
    def run_v(self, m, date='2026-12-23'):
        self.write_market(m); return ah.validate(date, str(self.market))
    def test_good_sample_passes(self): self.assertEqual(self.run_v(FIX), [])
    def test_validator_rejects_prediction_verified_on_a_holiday(self):
        ah.SUPPLEMENT.write_text(json.dumps({'2026-12-24': {}})); m = copy.deepcopy(FIX); p = m['insight']['predictions'][0]; p['verify_on'] = '2026-12-24'
        P = self.run_v(m); self.assertTrue(any('休市日' in x for x in P))
    def mutate(self, fn):
        m = copy.deepcopy(FIX); fn(m['insight']); return self.run_v(m)
    def test_rejects_fake_precision(self):
        P = self.mutate(lambda i: i['core'].update(confidence_note='上漲機率 73%，把握大')); self.assertTrue(any('假精確' in x for x in P))
    def test_rejects_uncheckable_prediction(self):
        P = self.mutate(lambda i: i['predictions'][0].update(metric='感覺', value='會漲')); self.assertTrue(any('可檢查' in x for x in P))
    def test_rejects_past_or_weekend_verify_date(self):
        P = self.mutate(lambda i: i['predictions'][0].update(verify_on='2026-12-27')); self.assertTrue(any('平日' in x for x in P))
    def test_requires_evidence_numbers(self):
        P = self.mutate(lambda i: i['unpriced_risks'][0].update(evidence='市場可能過度樂觀')); self.assertTrue(any('unpriced_risks' in x for x in P))
    def test_status_label_must_match_code(self):
        P = self.mutate(lambda i: i['status'].update(label='強勢多頭')); self.assertTrue(any('status.label' in x for x in P))
    def test_exactly_three_watch_items(self):
        P = self.mutate(lambda i: i.update(tomorrow_watch=i['tomorrow_watch'][:2])); self.assertTrue(any('tomorrow_watch' in x for x in P))
    def test_review_must_match_program_result(self):
        self.write_market(FIX); ah.cmd_save('2026-12-23', str(self.market))
        self.write_facts({'2026-12-23': (37271.13, 37263.14, 38658.49, 104.37, -98603, 4202.3, -41.03, 7329.87), '2026-12-24': (37500.0, 37100.0, 37700.0, 60.0, -97000, 4190.0, -12.3, 6500.0)})
        ah.cmd_review('2026-12-24')
        m = copy.deepcopy(FIX); m['insight']['predictions'] = [dict(x, id=x['id'].replace('20261223', '20261224'), verify_on={'2026-12-24': '2026-12-25', '2026-12-30': '2026-12-31', '2026-12-31': '2027-01-04', '2027-01-21': '2027-01-22'}[x['verify_on']]) for x in FIX['insight']['predictions']]
        m['insight']['review'] = {'reviewed_on': '2026-12-24', 'items': [{'prediction_id': '20261223-01', 'result': '不成立'}], 'commentary': {'right': [], 'wrong': [], 'ignored_signals': [], 'timing': 'x', 'error_source': 'x', 'improve': 'x'}}   # AI 想把成立改成不成立
        P = self.run_v(m, '2026-12-24'); self.assertTrue(any('完全一致' in x for x in P))
        m['insight']['review']['items'] = [{'prediction_id': '20261223-01', 'result': '成立'}]
        self.assertEqual(self.run_v(m, '2026-12-24'), [])


class TestSignalGuards(Base):
    """預警有效性守則：未驗證不得升級、資料不足降信心、與昨日比較、大戶散戶不可等同。"""
    def setUp(self):
        super().setUp(); self.old_sb = ah.SIGBT; ah.SIGBT = Path(self.tmp.name) / 'sb.json'
        sig = lambda i, s: {'id': i, 'status': s}
        self.sb = {'signals': [sig('T1', '低於基準'), sig('I2', '未驗證'), sig('F1', '已驗證')], 'today': {'active_validated': ['F1'], 'n_unknown': 0, 'unknown_signal_ids': []}}
        ah.SIGBT.write_text(json.dumps(self.sb))
        self.ins = copy.deepcopy(FIX['insight']); self.st = self.ins['status']; self.st['confidence'] = '中'; self.st['data_completeness'] = '高'
        self.ins['risk_basis'] = {'escalated': False, 'validated_signal_ids': [], 'auxiliary_signal_ids': ['I2'], 'data_gaps': [], 'note': '今天只有未驗證訊號，僅作輔助，不升級'}
        self.ins['core']['judgement_change'] = {'changed': False, 'previous_code': None, 'evidence': ['外資賣超 100 億，與昨日相同方向']}
    def tearDown(self): ah.SIGBT = self.old_sb; super().tearDown()
    def chk(self): return ah.signal_checks('2026-12-24', self.ins, self.st)
    def test_clean_passes(self): self.assertEqual(self.chk(), [])
    def test_unvalidated_cannot_escalate(self):
        self.ins['risk_basis']['escalated'] = True; self.assertTrue(any('升級風險' in x for x in self.chk()))
    def test_unvalidated_signal_cannot_be_basis(self):
        self.ins['risk_basis'].update(escalated=True, validated_signal_ids=['I2']); self.assertTrue(any('不得列為升級依據' in x for x in self.chk()))
    def test_below_base_cannot_be_basis(self):
        self.ins['risk_basis'].update(escalated=True, validated_signal_ids=['T1']); self.assertTrue(any('低於基準' in x for x in self.chk()))
    def test_validated_must_be_active_today(self):
        self.sb['today']['active_validated'] = []; ah.SIGBT.write_text(json.dumps(self.sb))
        self.ins['risk_basis'].update(escalated=True, validated_signal_ids=['F1']); self.assertTrue(any('今天沒有啟動' in x for x in self.chk()))
    def test_validated_active_can_escalate(self):
        self.ins['risk_basis'].update(escalated=True, validated_signal_ids=['F1']); self.assertEqual(self.chk(), [])
    def test_data_gap_forbids_high_confidence(self):
        self.sb['today'].update(n_unknown=2, unknown_signal_ids=['I1', 'M1']); ah.SIGBT.write_text(json.dumps(self.sb)); self.st['confidence'] = '高'
        r = self.chk(); self.assertTrue(any('confidence 不得為「高」' in x for x in r)); self.assertTrue(any('data_gaps' in x for x in r))
    def test_incomplete_data_forbids_high_confidence(self):
        self.st['data_completeness'] = '低'; self.st['confidence'] = '高'; self.assertTrue(any('confidence 不得為「高」' in x for x in self.chk()))
    def test_whale_retail_label_required(self):
        self.ins['core']['main_driver'] = '散戶融資增加'; self.assertTrue(any('不可直接等同大戶' in x for x in self.chk()))
        self.ins['core']['main_driver'] = '散戶融資增加（輔助觀察，不可直接等同大戶動向）'; self.assertEqual(self.chk(), [])
    def test_judgement_change_must_match_yesterday(self):
        ah.INS.mkdir(parents=True, exist_ok=True); (ah.INS / '2026-12-23.json').write_text(json.dumps({'insight': {'status': {'code': 'orange'}}}))
        self.st['code'] = 'yellow'; self.ins['core']['judgement_change'].update(changed=False, previous_code='orange')
        self.assertTrue(any('changed 與實際不符' in x for x in self.chk()))
        self.ins['core']['judgement_change'].update(changed=True); self.assertEqual(self.chk(), [])
        self.ins['core']['judgement_change'].update(previous_code='red'); self.assertTrue(any('previous_code' in x for x in self.chk()))
    def test_missing_blocks_rejected(self):
        self.ins.pop('risk_basis'); self.assertTrue(any('risk_basis' in x for x in self.chk()))
        self.ins['risk_basis'] = {'escalated': False, 'validated_signal_ids': [], 'auxiliary_signal_ids': [], 'data_gaps': [], 'note': '無'}; self.ins['core'].pop('judgement_change')
        self.assertTrue(any('judgement_change' in x for x in self.chk()))


class TestRegimeGuards(Base):
    """統一燈號守則：燈號等於程式結果、五項操作條件含價位與量能、風險等級對照、高檔反轉級別一致。"""
    def setUp(self):
        super().setUp(); self.old_rg = ah.REGIME; ah.REGIME = Path(self.tmp.name) / 'rg.json'
        self.rg = {'state': {'code': 'green', 'label': '空頭確認', 'allowed_risk_levels': ['高風險', '警戒', '高']},
                   'top_reversal': {'level': 3, 'label': '確認', 'validation': {'status': '低於基準'}}}
        ah.REGIME.write_text(json.dumps(self.rg))
        self.ins = copy.deepcopy(FIX['insight']); self.st = self.ins['status']; self.st['code'] = 'green'
        self.ins['core']['conditions'] = {'hold': ['停損參考 36,033'], 'add': ['禁止加碼，站回 MA20 38,986 且成交額 ≥ 9,000 億才評估'], 'reduce': ['反彈到 38,000 附近成交額低於 6,500 億'],
                                          'exit': ['收盤跌破 36,033'], 'reenter': ['收盤站回 38,986 連 3 日且成交額 ≥ 9,000 億']}
        self.ins['risk_basis'] = {'top_reversal_level': 3, 'note': '高檔反轉為停利紀律，非預測'}
        self.market = {'risk_level': '高風險'}
    def tearDown(self): ah.REGIME = self.old_rg; super().tearDown()
    def chk(self): return ah.regime_checks(self.ins, self.st, self.market)
    def test_clean_passes(self): self.assertEqual(self.chk(), [])
    def test_status_must_match_program(self):
        self.st['code'] = 'yellow'; self.assertTrue(any('必須等於程式燈號' in x for x in self.chk()))
    def test_override_needs_reason_with_number(self):
        self.st['code'] = 'yellow'; self.ins['status_override'] = {'regime_code': 'green', 'reason': '外資連 2 日買超，暫不翻空'}; self.assertEqual(self.chk(), [])
        self.ins['status_override'] = {'regime_code': 'green', 'reason': '感覺還好'}; self.assertTrue(any('必須等於程式燈號' in x for x in self.chk()))
        self.ins['status_override'] = {'regime_code': 'red', 'reason': '理由 1'}; self.assertTrue(any('必須等於程式燈號' in x for x in self.chk()))
    def test_five_condition_groups_required(self):
        for k in ('hold', 'add', 'reduce', 'exit', 'reenter'):
            bad = copy.deepcopy(self.ins); bad['core']['conditions'].pop(k)
            self.assertTrue(any(f'conditions.{k}' in x for x in ah.regime_checks(bad, self.st, self.market)), k)
    def test_conditions_need_numbers_and_volume(self):
        self.ins['core']['conditions']['exit'] = ['跌破支撐就走']; self.assertTrue(any('conditions.exit' in x for x in self.chk()))
        self.ins['core']['conditions']['exit'] = ['收盤跌破 36,033']; self.ins['core']['conditions']['add'] = ['站回 38,986 就加碼']
        self.assertTrue(any('量能條件' in x for x in self.chk()))
    def test_risk_level_must_not_contradict_light(self):
        self.market['risk_level'] = '正常'; self.assertTrue(any('risk_level' in x for x in self.chk()))
        self.st['reason'] = '風險等級維持正常是因為資料延遲 1 日'; self.assertEqual(self.chk(), [])
    def test_top_reversal_level_must_match(self):
        self.ins['risk_basis']['top_reversal_level'] = 0; self.assertTrue(any('top_reversal_level' in x for x in self.chk()))
    def test_unvalidated_top_warning_must_be_called_discipline(self):
        self.ins['risk_basis']['note'] = '高檔反轉已發出警示'; self.assertTrue(any('停利' in x for x in self.chk()))


class TestWindows(Base):
    def setUp(self):
        super().setUp()
        self.od = [f'2026-{m:02d}-{d:02d}' for m in (11, 12) for d in range(1, 29) if dt.date(2026, m, d).weekday() < 5]
        self.ohlc = {d: [100, 101, 99, 100 + i * 0.1, 5000] for i, d in enumerate(self.od)}
        self.F = {d: {'taiex': {'low': 98.0 if i % 7 else 90.0, 'high': 102.0, 'close': 100.0, 'turnover': 5000}} for i, d in enumerate(self.od)}
    def pred(self, i, made_i, verify_i, tag='warning', metric='taiex_low_min', op='lt', value=95.0):
        return {'id': f'P{i}', 'made_on': self.od[made_i], 'verify_on': self.od[verify_i], 'tag': tag, 'metric': metric, 'op': op, 'value': value, 'horizon': '5d'}
    def test_small_sample_hides_rates(self):
        preds = [self.pred(1, 20, 25)]; done = {'P1': {'result': '成立'}}
        w = ah.window_stats(preds, done, self.F, self.od, self.ohlc, 20); self.assertIsNone(w['accuracy_pct']); self.assertIn('不足 10 筆', w['note'])
    def test_rates_and_lead_days_with_enough_samples(self):
        preds = []; done = {}
        for i in range(12):                                                    # 12 筆預警：前 9 筆命中（低點 90 出現在第 7 的倍數日）、後 3 筆誤報
            preds.append(self.pred(i, 10 + i, 10 + i + 5)); done[f'P{i}'] = {'result': '成立' if i < 9 else '不成立'}
        w = ah.window_stats(preds, done, self.F, self.od, self.ohlc, 60)
        self.assertEqual(w['n_resolved'], 12); self.assertEqual(w['warning']['hit_rate_pct'], 75.0); self.assertEqual(w['warning']['false_alarm_rate_pct'], 25.0)
        self.assertEqual(round(w['accuracy_pct'], 1), 75.0); self.assertIsNotNone(w['avg_lead_days']); self.assertGreaterEqual(w['avg_lead_days'], 1)
    def test_window_only_counts_predictions_inside_it(self):
        old = self.pred(1, 0, 5); new = self.pred(2, len(self.od) - 8, len(self.od) - 3)
        w = ah.window_stats([old, new], {'P1': {'result': '成立'}, 'P2': {'result': '成立'}}, self.F, self.od, self.ohlc, 20)
        self.assertEqual(w['n_made'], 1)
    def test_miss_rate_counts_big_drop_without_warning(self):
        od = self.od; ohlc = {d: [100, 101, 99, 100.0, 5000] for d in od}; ohlc[od[30]] = [100, 100, 90, 95.0, 5000]   # 單日 -5%
        p = self.pred(1, 2, 6); w = ah.window_stats([p], {'P1': {'result': '成立'}}, self.F, od, ohlc, 60)
        self.assertEqual(w['big_drop_days'], 1); self.assertEqual(w['missed'], 1); self.assertEqual(w['miss_rate_pct'], 100.0)


class TestV2Guards(Base):
    """V2.0 第16～22項守則：風險不得自行解除、事件來源分級、供應鏈傳導、估值、指數還原、反彈品質、事件時間軸。"""
    D = {'index_decomposition': {'taiex_return_pct': -3.61, 'near_flat': False, 'classification': {'primary': '全面性空頭'}},
         'rebound': {'active': False}, 'valuation': {'pe': 17.69, 'pe_percentile': None},
         'calendar': {'events': [{'date': '2027-01-20', 'name': '期貨／月選擇權結算日（每月第三個週三）', 'category': '期貨結算', 'trading_days_ahead': 18}], 'long_holiday_within_10_trading_days': None},
         'major_event_required': {'required': True, 'reasons': ['加權指數單日 -3.61%（≥2%）']}}
    def setUp(self):
        super().setUp(); ah.DEPTH_JSON.write_text(json.dumps(self.D))
        self.write_facts({'2026-12-22': (38000, 37900, 38900, 10.0, -100000, 4243.0, -1.0, 7300.0), '2026-12-23': (37271.13, 37263.14, 38658.49, 104.37, -98603, 4202.3, -41.03, 7329.87)})
        self.ins = {'predictions': [], 'risk_tracking': [{'id': 'chip-export', 'title': '晶片出口管制法案', 'original_risk': '美國通過晶片出口管制，電子權值股重挫', 'status': '風險延後', 'evidence': '法案送交簽署，尚未生效；電子類指數單日 -4.28%',
                       'next_check': '2026-12-30', 'answers': {'original_resolved': False, 'delayed_only': True, 'impact_reduced': False, 'new_risk': None, 'sentiment_overreaction': '尚無證據顯示過度反應'}, 'resolve_condition': None}],
            'event_scenarios': [{'event': '晶片出口管制法案', 'decision_maker': '美國總統', 'stage': '國會已通過，待簽署', 'deadline': '簽署期限 10 日', 'source_type': '正式法規', 'source': '美國國會網站 https://www.congress.gov 2026-12-21', 'next_actions': ['簽署', '否決'],
                       'timeline': [{'date': '2026-12-20', 'item': '參議院通過'}, {'date': '2026-12-21', 'item': '眾議院通過'}],
                       'scenarios': [{'name': '簽署生效', 'condition': '總統簽署', 'next_step': '商務部訂施行細則', 'direct_affected': ['輝達供應鏈'], 'indirect_affected': ['台灣封測'], 'priced_in': '電子類指數已跌 4.28%', 'verify': '看簽署公告'},
                                     {'name': '否決', 'condition': '總統否決', 'next_step': '國會覆議', 'direct_affected': ['輝達供應鏈'], 'indirect_affected': [], 'priced_in': '尚未反映', 'verify': '看白宮公告'}]}],
            'supply_chain': [{'event': '晶片出口管制法案', 'first_hit': ['電子零組件'], 'cost_bearer': ['品牌客戶'], 'pass_through': '部分可轉嫁', 'switch_possible': '短期不易', 'order_delay_risk': '中', 'capacity_reallocation': '可重分配', 'final_impact': '毛利率與估值',
                              'direct': ['台積電'], 'indirect': ['日月光'], 'substitute_beneficiaries': [], 'potential_victims': ['聯發科'], 'first_fallers_vs_most_damaged': {'first_fallers': ['台積電'], 'most_damaged': ['聯發科'], 'match': False, 'note': '最先下跌的是權值股，最受傷的是中國業務比重高者'}}],
            'valuation_view': {'drivers': {k: {'assessment': '說明', 'data_status': '資料不足'} for k in ('企業獲利變化', '未來成長預期變化', '估值倍數變化', '市場流動性變化', '風險溢酬變化', '短期情緒與籌碼變化')},
                               'implied_growth_note': '加權本益比 17.69，隱含成長依假設而定', 'expectation_gap_note': '資料不足', 'shrink_note': '歷史樣本不足，不推算', 'repair_conditions_note': '需 +33% 才回60日高', 'future_expectation_check': '資料不足', 'cyclicals_note': '資料不足'},
            'breadth_view': {'classification': '全面性空頭', 'reconcile': '漲 187／跌 830，櫃買 -4.63%，與電子權值股集中下跌並存：前十大貢獻 67.7%，其餘 32.3%'},
            'timeline': [{'horizon': h, 'events': [], 'none_note': '已查證官方來源，無重大事件'} for h in ('1個交易日', '3個交易日', '5個交易日', '10個交易日', '20個交易日', '30天', '60天', '90天')]}
        self.ins['timeline'][4] = {'horizon': '20個交易日', 'events': [{'date': '2027-01-20', 'name': '期貨／月選擇權結算日', 'confidence': '官方契約規格', 'direction': '波動放大', 'sectors': '全市場', 'market_expectation': '正常', 'expectation_gap': '無', 'resolve_condition': '結算後量能回復', 'next_check': '2027-01-21'}]}
    def chk(self): return ah.v2_checks('2026-12-23', self.ins, {}, ah.load_facts())
    def test_clean_passes(self): self.assertEqual(self.chk(), [])
    def test_cannot_resolve_risk_without_evidence_condition(self):
        self.ins['risk_tracking'][0]['status'] = '風險解除'; self.assertTrue(any('不得自行解除' in x for x in self.chk()))
    def test_resolve_with_failing_condition_is_rejected(self):
        self.ins['risk_tracking'][0].update(status='風險解除', resolve_condition={'metric': 'taiex_close', 'op': 'gt', 'value': 40000, 'verify_on': '2026-12-23'})
        self.assertTrue(any('經程式驗證為' in x for x in self.chk()))
    def test_resolve_with_true_condition_allowed(self):
        self.ins['risk_tracking'][0].update(status='風險解除', resolve_condition={'metric': 'taiex_close', 'op': 'lt', 'value': 40000, 'verify_on': '2026-12-23'})
        self.assertFalse(any('解除' in x and '不得' in x for x in self.chk()))
    def test_open_risk_cannot_silently_disappear(self):
        ah.REGISTER.write_text(json.dumps({'items': [{'id': 'tariff', 'title': '關稅談判', 'current_status': '尚待確認', 'opened_on': '2026-12-01', 'history': [], 'conditions': []}]}))
        self.assertTrue(any('不可默默移除' in x for x in self.chk()))
    def test_major_event_requires_scenarios_and_supply_chain(self):
        self.ins['event_scenarios'] = []; self.assertTrue(any('event_scenarios 與 supply_chain 都必須' in x for x in self.chk()))
    def test_official_source_needs_url(self):
        self.ins['event_scenarios'][0]['source'] = '新聞報導'; self.assertTrue(any('官方文件網址' in x for x in self.chk()))
    def test_speculation_cannot_be_written_as_certain(self):
        e = self.ins['event_scenarios'][0]; e['source_type'] = '市場推測'; e['stage'] = '國會已通過，法案已生效'; self.assertTrue(any('不得寫成已確定' in x for x in self.chk()))
    def test_supply_chain_must_check_first_fallers(self):
        self.ins['supply_chain'][0].pop('first_fallers_vs_most_damaged'); self.assertTrue(any('最先下跌' in x for x in self.chk()))
    def test_valuation_cannot_invent_percentile(self):
        self.ins['valuation_view']['shrink_note'] = '本益比處於第 85 百分位'; self.assertTrue(any('百分位' in x for x in self.chk()))
    def test_breadth_must_match_program_or_override(self):
        self.ins['breadth_view']['classification'] = '權值股集中上漲'; self.assertTrue(any('必須等於程式分類' in x for x in self.chk()))
        self.ins['breadth_view']['classification_override'] = {'reason': '前十大貢獻 67.7%，仍屬權值股集中'}; self.assertEqual(self.chk(), [])
    def test_rebound_requires_view_and_prediction(self):
        d = dict(self.D); d['rebound'] = {'active': True, 'primary_class': {'code': 'A'}, 'classes': {'F': {'eligible': False}}}; ah.DEPTH_JSON.write_text(json.dumps(d))
        r = self.chk(); self.assertTrue(any('缺 rebound_view' in x for x in r)); self.assertTrue(any('tag=rebound' in x for x in r))
        self.ins['rebound_view'] = {'primary_class': 'F', 'original_risk_check': {'status': '尚待確認', 'evidence': '法案尚未簽署，電子類 -4.28%'}, 'supporting': ['站回 MA20'], 'against': ['連 2 日未達']}
        self.ins['predictions'] = [{'tag': 'rebound'}]; r = self.chk(); self.assertTrue(any('必須等於程式分類' in x for x in r)); self.assertTrue(any('eligible' in x or '不得判定為反轉' in x for x in r))
    def test_timeline_needs_all_horizons_and_program_events(self):
        self.ins['timeline'].pop(); self.assertTrue(any('八個期間' in x for x in self.chk()))
    def test_timeline_must_include_program_calendar_events(self):
        self.ins['timeline'][4]['events'][0]['date'] = '2027-01-21'; self.assertTrue(any('漏列程式日曆事件' in x for x in self.chk()))
    def test_long_holiday_needs_analysis(self):
        d = json.loads(json.dumps(self.D)); d['calendar']['long_holiday_within_10_trading_days'] = {'closed_range': ['2027-02-04', '2027-02-10'], 'closed_days': 7}; ah.DEPTH_JSON.write_text(json.dumps(d))
        self.assertTrue(any('holiday_analysis' in x for x in self.chk()))
        self.ins['holiday_analysis'] = {'external_events': '春節期間可能有 FOMC', 'overseas_markets': '美股照常交易', 'gap_risk': '復市可能跳空'}; self.assertFalse(any('holiday_analysis' in x for x in self.chk()))
    def test_rebounding_day_requires_six_question_answers(self):
        d = json.loads(json.dumps(self.D)); d['index_decomposition']['taiex_return_pct'] = 2.1; ah.DEPTH_JSON.write_text(json.dumps(d)); self.ins['risk_tracking'][0]['answers'] = {'original_resolved': False}
        self.assertTrue(any('answers.' in x for x in self.chk()))
    def test_missing_blocks_are_reported(self):
        self.ins.pop('risk_tracking'); self.ins.pop('breadth_view'); r = self.chk(); self.assertTrue(any('risk_tracking' in x for x in r)); self.assertTrue(any('breadth_view' in x for x in r))
    def test_review_picks_up_register_conditions_automatically(self):
        ah.REGISTER.write_text(json.dumps({'items': [{'id': 'tariff', 'title': '關稅談判', 'current_status': '風險延後', 'opened_on': '2026-12-22', 'history': [],
                                                      'conditions': [{'made_on': '2026-12-22', 'metric': 'taiex_close', 'op': 'lt', 'value': 38000, 'verify_on': '2026-12-23'}]}]}))
        today = ah.cmd_review('2026-12-23'); it = [x for x in today['items'] if x['prediction_id'].startswith('RISK-tariff')]
        self.assertEqual(len(it), 1); self.assertEqual(it[0]['result'], '成立'); self.assertEqual(it[0]['tag'], 'risk')
        sc = ah.cmd_scoreboard(); self.assertIn('tag:risk', sc['stats'])
    def test_register_update_is_append_only_and_feeds_review(self):
        m = Path(self.tmp.name) / 'm.json'; ins = self.ins; ins['risk_tracking'][0].update(resolve_condition={'metric': 'taiex_close', 'op': 'gt', 'value': 39000, 'verify_on': '2026-12-30'})
        m.write_text(json.dumps({'insight': ins})); ah.cmd_register_update('2026-12-23', str(m)); ah.cmd_register_update('2026-12-23', str(m))      # 同日重跑不重複
        reg = ah.register(); self.assertEqual(len(reg['items']), 1); self.assertEqual(len(reg['items'][0]['history']), 1); self.assertEqual(len(reg['items'][0]['conditions']), 1)
        rp = ah.register_predictions(); self.assertEqual(rp[0]['tag'], 'risk'); self.assertEqual(rp[0]['verify_on'], '2026-12-30')
        ins['risk_tracking'][0]['status'] = '風險緩和'; m.write_text(json.dumps({'insight': ins})); ah.cmd_register_update('2026-12-24', str(m))
        self.assertEqual([h['status'] for h in ah.register()['items'][0]['history']], ['風險延後', '風險緩和'])


class TestV2Example(Base):
    """範例檔（雲端 AI 的格式範例）照著寫就必須能通過 V2 檢查，避免範例本身與規則矛盾。"""
    def test_example_passes_v2_checks(self):
        sample = ROOT / 'tests' / 'market_fixtures' / 'market_depth_sample.json'
        if not sample.exists(): self.skipTest('沒有 market_depth_sample.json')
        ah.DEPTH_JSON = sample
        self.assertEqual(ah.v2_checks('2026-12-23', FIX['insight'], {}, {}), [])
    def test_example_has_all_v2_blocks(self):
        for k in ('risk_tracking', 'event_scenarios', 'supply_chain', 'valuation_view', 'breadth_view', 'timeline'): self.assertIn(k, FIX['insight'], k)


class TestThesisGuards(Base):
    """每次漲跌都重驗原始假設：AI 查證條件每日更新、方向檢查、逐項重驗必須有支持／反方／失效條件／下次驗證、不得改寫原始假設、研究強度不得寫成買賣訊號。"""
    def cond(self, i, kind='program', state='成立', core=True, tag='mid', prev=None):
        return {'id': i, 'text': i, 'kind': kind, 'tag': tag, 'core': core, 'state': state, 'prev_state': prev or state, 'value': '範例 1'}
    def status(self, direction='flat', required=False, triggers=None, t1='成立', t3_ai='成立'):
        return {'as_of': '2026-12-24', 'reverify': {'required': required, 'direction': direction, 'level': 2 if required else 0, 'ret_pct': -2.5 if direction == 'down' else 2.5 if direction == 'up' else 0.2,
                                                   'triggers': triggers or []},
                'theses': [{'id': 'T1', 'title': 't1', 'status': t1, 'previous_status': t1, 'changed_since_previous': False, 'conditions': [self.cond('T1-1', state=t1 if t1 != '成立' else '成立')]},
                           {'id': 'T3', 'title': 't3', 'status': '成立', 'previous_status': '成立', 'changed_since_previous': False, 'conditions': [self.cond('T3-1', 'ai', t3_ai), self.cond('T3-2', 'ai', t3_ai)]}],
                'ai_conditions_needed': [{'thesis_id': 'T3', 'condition_id': 'T3-1'}, {'thesis_id': 'T3', 'condition_id': 'T3-2'}]}
    def view(self, **k):
        v = {'direction_check': {'direction': 'flat', 'summary': '指數 +0.2%，重新檢查 6 條假設', 'flat_internal_change': {'status': '無明顯變化', 'evidence': '站上月線 48%→47%'}},
             'ai_conditions': [{'thesis_id': 'T3', 'condition_id': c, 'status': '成立', 'evidence': '雲端業者資本支出 100 億（2026-12-20 法說）', 'next_check': '2026-12-31'} for c in ('T3-1', 'T3-2')],
             'reviews': [], 'event_flags': [], 'stock_breadth_note': '', 'research_only_note': '重驗只代表提高研究強度，不是買賣訊號', 'escalates_trade_decision': False}
        v.update(k); return v
    def setUp(self):
        super().setUp(); self.st = self.status(); ah.THESIS_STATUS.write_text(json.dumps(self.st)); self.ins = {'thesis_view': self.view()}
    def put(self, st): ah.THESIS_STATUS.write_text(json.dumps(st))
    def chk(self): return ah.thesis_checks('2026-12-24', self.ins)
    def rv(self, tid, status, hc='無', **k):
        r = {'thesis_id': tid, 'status': status, 'horizon_assessment': hc, 'supporting': ['支持 1'], 'counter': ['反方 1'], 'invalidation': ['跌破 36,000'], 'next_check': '2026-12-31'}; r.update(k); return r
    def test_quiet_day_passes_without_reviews(self): self.assertEqual(self.chk(), [])
    def test_missing_view_is_reported(self): self.ins = {}; self.assertTrue(any('缺 thesis_view' in x for x in self.chk()))
    def test_ai_conditions_must_be_updated_every_day(self):
        self.ins['thesis_view']['ai_conditions'].pop(); self.assertTrue(any('每天都要更新' in x for x in self.chk()))
    def test_insufficient_evidence_cannot_be_marked_established(self):
        self.ins['thesis_view']['ai_conditions'][0]['evidence'] = '資料不足，未查到'; self.assertTrue(any('不得標「成立」' in x for x in self.chk()))
        self.ins['thesis_view']['ai_conditions'][0]['status'] = '待確認'; self.assertFalse(any('不得標「成立」' in x for x in self.chk()))
    def test_ai_next_check_must_be_future(self):
        self.ins['thesis_view']['ai_conditions'][0]['next_check'] = '2026-12-24'; self.assertTrue(any('next_check' in x for x in self.chk()))
    def test_direction_must_match_program(self):
        self.put(self.status(direction='down', required=True, triggers=[{'id': 'move_dn2', 'validation_status': '未驗證'}])); self.assertTrue(any('direction_check.direction' in x for x in self.chk()))
    def test_up_day_requires_original_cause_check_and_forced_reviews(self):
        self.put(self.status(direction='up', required=True, triggers=[{'id': 'move_up2', 'validation_status': '未驗證'}])); self.ins['thesis_view']['direction_check'] = {'direction': 'up', 'summary': '大漲 +2.5%，回頭檢查原利空'}
        r = self.chk(); self.assertTrue(any('original_causes_resolved' in x for x in r)); self.assertTrue(any('必須重驗' in x for x in r))
    def test_up_day_cannot_declare_resolved_while_thesis_damaged(self):
        self.put(self.status(direction='up', required=True, t1='已破壞', triggers=[{'id': 'move_up2', 'validation_status': '未驗證'}]))
        self.ins['thesis_view']['direction_check'] = {'direction': 'up', 'summary': '大漲 +2.5%', 'original_causes_resolved': {'status': '風險解除', 'evidence': '法案撤回 1 項'}}
        self.assertTrue(any('不得宣稱原始利空已解除' in x for x in self.chk()))
    def test_down_day_cannot_claim_no_damage_when_program_shows_damage(self):
        self.put(self.status(direction='down', required=True, t1='受損', triggers=[{'id': 'move_dn2', 'validation_status': '未驗證'}]))
        self.ins['thesis_view']['direction_check'] = {'direction': 'down', 'summary': '大跌 -2.5%', 'thesis_conditions_damaged': {'damaged': False, 'which': [], 'evidence': '條件都在'}}
        self.assertTrue(any('不得寫成沒有被破壞' in x for x in self.chk()))
    def test_forced_review_requires_all_fields_and_program_status(self):
        self.put(self.status(direction='down', required=True, triggers=[{'id': 'move_dn2', 'validation_status': '未驗證'}]))
        self.ins['thesis_view']['direction_check'] = {'direction': 'down', 'summary': '大跌 -2.5%', 'thesis_conditions_damaged': {'damaged': False, 'which': [], 'evidence': '條件都在'}}
        self.ins['thesis_view']['stock_breadth_note'] = ''; r = self.chk(); self.assertTrue(any('T1' in x and '必須重驗' in x for x in r))
        self.ins['thesis_view']['reviews'] = [self.rv('T1', '受損'), self.rv('T3', '成立')]; r = self.chk(); self.assertTrue(any('status 必須等於程式彙整結果' in x for x in r))
        bad = self.rv('T1', '成立'); bad['counter'] = []; self.ins['thesis_view']['reviews'] = [bad, self.rv('T3', '成立')]; self.assertTrue(any('counter 必須列出' in x for x in self.chk()))
    def test_event_flags_force_review_even_on_quiet_day(self):
        self.ins['thesis_view']['event_flags'] = ['美國晶片出口管制法案通過']; self.assertTrue(any('必須重驗' in x for x in self.chk()))
    def test_full_valid_forced_review_passes(self):
        self.put(self.status(direction='down', required=True, triggers=[{'id': 'move_dn2', 'validation_status': '未驗證'}]))
        self.ins['thesis_view'].update(direction_check={'direction': 'down', 'summary': '大跌 -2.5%，逐條檢查', 'thesis_conditions_damaged': {'damaged': False, 'which': [], 'evidence': '6 條假設中 T1 成立'}},
                                       reviews=[self.rv('T1', '成立'), self.rv('T3', '成立')])
        r = [x for x in self.chk() if 'stock_breadth_note' not in x]; self.assertEqual(r, [])
    def test_original_thesis_cannot_be_rewritten(self):
        self.ins['thesis_view']['direction_check']['summary'] = '指數 +0.2%，因此重新定義原始假設以符合現況'; self.assertTrue(any('原始假設不得修改' in x for x in self.chk()))
        self.ins['thesis_view']['direction_check']['summary'] = '指數 +0.2%'; self.ins['thesis_view']['reviews'] = [self.rv('T1', '成立', original_text='改過的')]; self.assertTrue(any('不得改寫原始假設文字' in x for x in self.chk()))
    def test_research_intensity_is_not_a_trade_signal(self):
        self.ins['thesis_view']['direction_check']['summary'] = '指數 +0.2%，建議立即買進'; self.assertTrue(any('買賣建議' in x for x in self.chk()))
        self.ins['thesis_view']['escalates_trade_decision'] = True; self.assertTrue(any('escalates_trade_decision' in x for x in self.chk()))
        self.ins['thesis_view']['research_only_note'] = '看起來可以'; self.assertTrue(any('研究強度' in x for x in self.chk()))
    def test_market_weakness_requires_stock_level_nuance_note(self):
        self.put(self.status(t1='受損')); self.assertTrue(any('stock_breadth_note' in x for x in self.chk()))
        self.ins['thesis_view']['stock_breadth_note'] = '類股 20 日：生技 +21 個百分點，塑膠 −15；8／12 類股優於大盤，不可直接判定全部個股轉空'; self.assertFalse(any('stock_breadth_note' in x for x in self.chk()))
    def test_flat_day_requires_internal_change_answer_and_matches_program(self):
        self.put(self.status(triggers=[{'id': 'quiet_weakening', 'validation_status': '低於基準'}], required=True)); self.ins['thesis_view']['direction_check']['flat_internal_change'] = {'status': '無明顯變化', 'evidence': '持平 1 項'}
        self.assertTrue(any('悄悄轉弱' in x for x in self.chk()))
    def test_stale_status_file_blocks_publish(self):
        st = self.status(); st['as_of'] = '2026-12-23'; self.put(st); self.assertTrue(any('不是 2026-12-24 的資料' in x for x in self.chk()))


class TestThesisExample(Base):
    """範例檔照著寫必須能通過投資假設重驗檢查，並且不含任何個人持股資訊。"""
    def test_example_passes_thesis_checks(self):
        sample = ROOT / 'tests' / 'market_fixtures' / 'thesis_status_sample.json'
        if not sample.exists(): self.skipTest('沒有 thesis_status_sample.json')
        ah.THESIS_STATUS = sample; self.assertEqual(ah.thesis_checks('2026-12-24', FIX['insight']), [])
    def test_public_files_contain_no_personal_holdings(self):
        banned = ('成本價', '持有張數', '張數', '自選股', '停損價', '我的持股', '持股成本')
        for rel in ('docs/thesis-definitions.json', 'docs/thesis-status.json'):
            p = ROOT / rel
            if p.exists():
                txt = p.read_text()
                for w in banned: self.assertNotIn(w, txt, f'{rel} 含個人持股用語：{w}')


class TestHolidayHandling(Base):
    """休市日處理：驗證日落在休市日時改以下一個交易日判定，不可永遠「資料缺」；預測的驗證日不得是休市日。"""
    def pred(self, v): return {'verify_on': v, 'metric': 'taiex_close', 'op': 'gt', 'value': 37000}
    F = facts({'2026-12-24': (38040.0, 37460.0, 38215.0, 253.0, -99484, 4204.0, 1.7, 5883.0), '2026-12-28': (38500.0, 38000.0, 38600.0, 10.0, -99000, 4200.0, -4.0, 7000.0)})
    def test_weekend_or_supplemented_holiday_maps_to_next_trading_day(self):
        ah.SUPPLEMENT.write_text(json.dumps({'2026-12-25': {'name': '行憲紀念日'}}))
        r, actual, detail = ah.evaluate(self.pred('2026-12-25'), '2026-12-24', self.F)
        self.assertEqual((r, actual), ('成立', 38500.0)); self.assertIn('休市，改以下一個交易日 2026-12-28 判定', detail)
    def test_waits_until_next_trading_day_exists(self):
        ah.SUPPLEMENT.write_text(json.dumps({'2026-12-25': {}})); F = {k: v for k, v in self.F.items() if k <= '2026-12-24'}
        self.assertEqual(ah.evaluate(self.pred('2026-12-25'), '2026-12-24', F)[0], '待驗證')
    def test_missing_data_on_a_trading_day_is_still_reported_as_missing(self):
        F = dict(self.F); r = ah.evaluate(self.pred('2026-12-26'), '2026-12-24', F); self.assertIn(r[0], ('成立', '不成立'))     # 週六：改下一交易日
        F2 = {'2026-12-24': self.F['2026-12-24'], '2026-12-29': self.F['2026-12-28']}; self.assertEqual(ah.evaluate(self.pred('2026-12-28'), '2026-12-24', F2)[0], '資料缺')   # 12/28 是交易日卻沒資料→資料缺，不靜默平移
    def test_known_closed_combines_official_and_supplement(self):
        ah.HOLIDAYS.write_text(json.dumps({'2027': [['2027-01-01', '中華民國開國紀念日', '依規定放假1日。'], ['2027-01-04', '國曆新年開始交易日', '開始交易。']]})); ah.SUPPLEMENT.write_text(json.dumps({'2026-12-25': {}}))
        c = ah.known_closed(); self.assertIn('2027-01-01', c); self.assertIn('2026-12-25', c); self.assertNotIn('2027-01-04', c)

if __name__ == '__main__':
    unittest.main(verbosity=2)
