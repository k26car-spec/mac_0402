"""tools/cause_analysis.py：每日原因追查的自檢、3日候選篩選、原因判斷覆盤。
驗收規則（使用者 2026-12-28）：只有漲跌描述→待改善；缺反方證據→待改善；引用過期消息或盤後消息→未通過；未證實推論寫成事實→未通過。"""
import copy, json, sys, tempfile, unittest
from pathlib import Path
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import analysis_history as AH
import cause_analysis as CA

DAY = '2026-12-29'
SAMPLE = json.loads((ROOT / 'tests' / 'market_fixtures' / 'cause_analysis_sample.json').read_text())
OPEN = {'items': [{'id': 'chip_export_act', 'current_status': '尚待確認'}]}
CAND = {'as_of': DAY, 'candidates': [{'code': '2603'}], 'auto_contradictions': [{'id': 'K1', 'text': 'x'}]}


class Base(unittest.TestCase):
    def setUp(self):
        self._fd = AH.facts_days; AH.facts_days = lambda: ['2026-12-23', '2026-12-24', '2026-12-28']      # 固定前3個交易日，不依賴 repo 資料量
    def tearDown(self): AH.facts_days = self._fd
    def run_checks(self, ins, cand=CAND, crev=None): return CA.checks(DAY, ins, cand, OPEN, crev)
    def mut(self, fn):
        ins = copy.deepcopy(SAMPLE); fn(ins['cause_analysis']); return ins
    def codes(self, ins, **kw): return {(x['code'], x['sev']) for x in self.run_checks(ins, **kw)}


class TestSample(Base):
    def test_valid_sample_passes(self): self.assertEqual(self.run_checks(copy.deepcopy(SAMPLE)), [])
    def test_not_active_before_start_date(self): self.assertEqual(CA.check_msgs('2026-12-28', {}), [])


class TestSeverity(Base):
    def test_only_price_description_is_improve(self):
        c = self.codes({'status': {}}); self.assertIn(('E02', '待改善'), c); self.assertEqual({x[1] for x in c}, {'待改善'}); self.assertEqual({x[0] for x in c}, {'E01', 'E02', 'E03', 'E04', 'E05', 'E07', 'E08', 'E09'})
    def test_missing_counter_evidence_is_improve(self):
        c = self.codes(self.mut(lambda a: a.__setitem__('contradiction_checks', [])))
        self.assertIn(('E03', '待改善'), c); self.assertFalse([x for x in c if x[1] == '未通過'])
    def test_program_found_contradiction_must_be_answered(self):
        self.assertIn(('E03', '待改善'), self.codes(self.mut(lambda a: [x.pop('ref', None) for x in a['contradiction_checks']])))
    def test_after_hours_source_as_cause_fails(self):
        def f(a): a['chain']['catalyst']['source_ids'] = ['S3']
        self.assertIn(('E04', '未通過'), self.codes(self.mut(f)))
    def test_source_published_after_market_reaction_fails(self):
        def f(a): a['search']['sources'][1]['published_at'] = '2026-12-29 09:30'
        self.assertIn(('E04', '未通過'), self.codes(self.mut(f)))
    def test_stale_source_without_latest_progress_fails(self):
        def f(a): a['search']['sources'][0].pop('newest_progress')
        self.assertIn(('E04', '未通過'), self.codes(self.mut(f)))
    def test_unconfirmed_inference_as_fact_fails(self):
        def f(a): a['chain']['catalyst']['claim_type'] = '已確認事實'
        self.assertIn(('E05', '未通過'), self.codes(self.mut(f)))
    def test_inference_without_hedge_words_fails(self):
        def f(a): a['chain']['transmission']['text'] = '法案生效後出貨減少，電子權值股估值下修'
        self.assertIn(('E05', '未通過'), self.codes(self.mut(f)))
    def test_confirmed_with_single_outlet_fails(self):
        def f(a): a['catalyst_status'] = '已確認'; a['chain']['catalyst']['source_ids'] = ['S2']; a['chain']['catalyst']['claim_type'] = '已確認事實'
        self.assertIn(('E05', '未通過'), self.codes(self.mut(f)))
    def test_no_cause_found_cannot_be_just_none(self):
        def f(a): a['catalyst_status'] = '未確認'; a['hypotheses'] = []
        self.assertIn(('E06', '待改善'), self.codes(self.mut(f)))
    def test_unconfirmed_hypothesis_cannot_be_high_confidence(self):
        def f(a): a['catalyst_status'] = '未確認'; a['hypotheses'][0]['confidence'] = '高'
        self.assertIn(('E06', '未通過'), self.codes(self.mut(f)))
    def test_max_three_hypotheses(self):
        def f(a): a['hypotheses'] = a['hypotheses'] * 2
        self.assertIn(('E06', '待改善'), self.codes(self.mut(f)))
    def test_open_risk_must_not_vanish(self):
        self.assertIn(('E07', '待改善'), self.codes(self.mut(lambda a: a.__setitem__('risk_continuity', []))))
    def test_risk_cleared_without_number_fails(self):
        def f(a): a['risk_continuity'][0].update(status='風險解除', basis='市場反彈所以風險消失了')
        self.assertIn(('E07', '未通過'), self.codes(self.mut(f)))
    def test_invented_stock_fails_and_candidate_stock_passes(self):
        def f(code): return lambda a: a['rotation'].update(early_inflow=[{'code': code, 'name': 'x', 'evidence': '3日法人買超 2 億元，漲幅 1.2%'}])
        self.assertIn(('E08', '未通過'), self.codes(self.mut(f('9999'))))
        self.assertFalse([x for x in self.run_checks(self.mut(f('2603'))) if x['code'] == 'E08'])
    def test_cause_record_needs_all_three_horizons(self):
        def f(a): a['cause_record']['checks'] = [x for x in a['cause_record']['checks'] if x['horizon'] != '5d']
        self.assertIn(('E09', '待改善'), self.codes(self.mut(f)))
    def test_search_window_must_cover_three_prior_trading_days(self):
        def f(a): a['search']['window_start'] = '2026-12-28'
        self.assertIn(('E01', '待改善'), self.codes(self.mut(f)))
    def test_postmortem_required_when_direction_right_but_cause_wrong(self):
        crev = {'items': [{'made_on': '2026-12-29', 'horizon': '1d', 'needs_postmortem': True, 'mismatch': '方向猜對但原因未獲支持'}]}
        self.assertIn(('E10', '待改善'), self.codes(copy.deepcopy(SAMPLE), crev=crev))
        ins = copy.deepcopy(SAMPLE); ins['cause_review_commentary'] = [{'made_on': '2026-12-29', 'horizon': '1d', 'what_wrong': '把外資賣超歸因於法案，但隔日外資轉買，說明原因判斷過度依賴單一消息', 'improve': '下次同時列出作帳與避險的替代解釋並設定可驗證條件'}]
        self.assertFalse([x for x in self.run_checks(ins, crev=crev) if x['code'] == 'E10'])


def fake_stocks(days, rows):
    return {d: {'date': d, 'stocks': {c: r(i) for c, r in rows.items()}} for i, d in enumerate(days)}


class TestScreen(unittest.TestCase):
    def test_candidates_need_inflow_not_yet_risen_and_liquidity(self):
        days = ['2026-12-23', '2026-12-24', '2026-12-28', '2026-12-29']
        # [名稱, 收盤, 成交股數, 漲跌, 外資, 投信, 合計]
        rows = {'1111': lambda i: ['進場股', [100, 100.5, 101, 101.5][i], 3_000_000, 0.5, 400_000 if i else 0, 100_000 if i else 0, 0],
                '2222': lambda i: ['已大漲', [100, 104, 108, 112][i], 3_000_000, 4, 400_000 if i else 0, 100_000 if i else 0, 0],
                '3333': lambda i: ['冷門股', [100, 100.5, 101, 101.5][i], 100_000, 0.5, 400_000 if i else 0, 0, 0],
                '4444': lambda i: ['賣超股', [100, 100.5, 101, 101.5][i], 3_000_000, 0.5, -400_000 if i else 0, 0, 0]}
        mk = lambda c, fo, sec: {'taiex': {'close': c}, 'flows': {'foreign': fo, 'trust': 1.0, 'total': 6.0}, 'sectors': {k: {'pct': v} for k, v in sec.items()}}
        F = {'2026-12-24': mk(101.0, 3.0, {'電子工業類指數': 0.1, '金融保險類指數': 0.3}), '2026-12-28': mk(100.0, 4.0, {'電子工業類指數': -0.5, '金融保險類指數': 0.2}), '2026-12-29': mk(98.0, 5.0, {'電子工業類指數': -0.2, '金融保險類指數': -1.5})}
        out = CA.screen('2026-12-29', fake_stocks(days, rows), F)
        self.assertEqual([c['code'] for c in out['candidates']], ['1111'])
        self.assertTrue(out['auto_contradictions'] and out['auto_contradictions'][0]['id'] == 'K1')
        self.assertTrue(any(a['id'] == 'K4' for a in out['auto_contradictions']))     # 金融比電子跌更重
    def test_not_enough_days_lists_no_candidates(self):
        out = CA.screen('2026-12-24', fake_stocks(['2026-12-23', '2026-12-24'], {'1111': lambda i: ['x', 100, 3_000_000, 0, 0, 0, 0]}), {})
        self.assertEqual(out['candidates'], []); self.assertIn('資料不足', out['candidates_note'])


class TestReview(unittest.TestCase):
    def test_review_separates_direction_and_cause(self):
        tmp = Path(tempfile.mkdtemp()); old = (CA.CAUSES, CA.CREV, AH.REV, AH.load_facts, AH.is_closed, CA.cmd_scoreboard, AH.HIST)
        try:
            CA.CAUSES, CA.CREV, AH.REV = tmp / 'c', tmp / 'cr', tmp / 'rv'; AH.HIST = tmp
            made = '2026-12-29'; v1 = CA.trading_after(made, 1)
            AH.is_closed = lambda d: __import__('datetime').date.fromisoformat(d).weekday() >= 5
            AH.load_facts = lambda: {made: {'taiex': {'close': 100.0}, 'flows': {'foreign': 1.0}}, v1: {'taiex': {'close': 101.0}, 'flows': {'foreign': 5.0}}}
            CA.cmd_scoreboard = lambda: None
            AH.wj(CA.CAUSES / f'{made}.json', {'date': made, 'primary_cause': '外資賣壓', 'confidence': '中', 'direction_prediction_ids': ['P1'],
                  'checks': [{'id': 'C1', 'horizon': '1d', 'metric': 'foreign_flow_sum', 'op': 'lt', 'value': 0, 'supports': 's'}]})
            AH.wj(AH.REV / f'{v1}.json', {'items': [{'prediction_id': 'P1', 'result': '成立'}]})
            CA.cmd_review(v1); out = AH.rj(CA.CREV / f'{v1}.json')
            it = [x for x in out['items'] if x['horizon'] == '1d'][0]
            self.assertEqual(it['cause_verdict'], '原因未獲支持'); self.assertTrue(it['needs_postmortem']); self.assertEqual(it['mismatch'], '方向猜對但原因未獲支持')
            CA.cmd_review(v1); self.assertEqual(len(AH.rj(CA.CREV / f'{v1}.json')['items']), len(out['items']))      # 重跑不重複
        finally: CA.CAUSES, CA.CREV, AH.REV, AH.load_facts, AH.is_closed, CA.cmd_scoreboard, AH.HIST = old
    def test_save_record_is_append_only_and_gated(self):
        tmp = Path(tempfile.mkdtemp()); old = CA.CAUSES
        try:
            CA.CAUSES = tmp / 'c'; ins = copy.deepcopy(SAMPLE)
            self.assertFalse(CA.save_record('2026-12-28', ins))              # 啟用日以前不存
            self.assertTrue(CA.save_record(DAY, ins)); ins['cause_analysis']['cause_record']['primary_cause'] = '改寫'
            self.assertFalse(CA.save_record(DAY, ins)); self.assertNotEqual(AH.rj(CA.CAUSES / f'{DAY}.json')['primary_cause'], '改寫')
        finally: CA.CAUSES = old


if __name__ == '__main__':
    unittest.main(verbosity=2)
