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
    def tearDown(self):
        ah.SIGBT = self.old_sigbt
        ah.REGIME = self.old_rg0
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
        m = copy.deepcopy(FIX); m['insight']['predictions'] = [dict(x, id=x['id'].replace('20261223', '20261224'), verify_on={'2026-12-24': '2026-12-25', '2026-12-30': '2026-12-31', '2027-01-21': '2027-01-22'}[x['verify_on']]) for x in FIX['insight']['predictions']]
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

if __name__ == '__main__':
    unittest.main(verbosity=2)
