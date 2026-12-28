"""tools/acceptance.py：未觸發永遠不算通過、休市日不算 V2 驗收、累計狀態規則、報告格式。"""
import json, sys, unittest
from pathlib import Path
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import acceptance as AC


class FakeCtx:
    """最小化的假環境，讓規則可離線評估。"""
    def __init__(self, day, closed=False, published=False, pred=None):
        self.day, self.closed, self.published, self.pred = day, closed, published, pred
        self.ins = {'as_of': day} if published else {}; self.market = {'insight': self.ins}; self.regime = {}; self.depth = {}; self.thesis = None
        self.risk_reg = {'items': []}; self.thesis_reg = {}; self.rev = {'items': []}; self.score = {}; self.problems = []


def evaluate_with(ctx):
    old = AC.Ctx; AC.Ctx = lambda day: ctx
    try: return {r['id']: r for r in AC.evaluate(ctx.day)}
    finally: AC.Ctx = old


class TestHoliday(unittest.TestCase):
    def test_holiday_never_counts_as_v2_acceptance(self):
        r = evaluate_with(FakeCtx('2026-12-25', closed=True))
        self.assertEqual(r['D01']['status'], '通過')                                    # 只驗「正確略過」
        for i, x in r.items():
            if i != 'D01': self.assertEqual(x['status'], '未觸發', i); self.assertIn('休市日', x['detail'])
    def test_holiday_with_half_published_data_fails_d01(self):
        self.assertEqual(evaluate_with(FakeCtx('2026-12-25', closed=True, pred={'predictions': []}))['D01']['status'], '未通過')


class TestTradingDay(unittest.TestCase):
    def test_trading_day_without_publication_fails_a01_and_everything_else_is_not_triggered(self):
        r = evaluate_with(FakeCtx('2026-12-28'))
        self.assertEqual(r['A01']['status'], '未通過')
        for i, x in r.items():
            if i != 'A01': self.assertEqual(x['status'], '未觸發', i)
    def test_untriggered_rules_never_pass(self):
        for ctx in (FakeCtx('2026-12-25', closed=True), FakeCtx('2026-12-28'), FakeCtx('2026-12-28', published=True)):
            for i, x in evaluate_with(ctx).items():
                if x['status'] == '通過': self.assertNotIn('今天沒有符合觸發條件', x['detail'])
    def test_rule_ids_unique_and_have_titles(self):
        rs = AC.rules(); ids = [r['id'] for r in rs]; self.assertEqual(len(ids), len(set(ids)))
        for r in rs: self.assertTrue(r['title'] and r['group'])
    def test_required_user_items_are_covered(self):
        text = ' '.join(r['title'] for r in AC.rules())
        for k in ('12 項反彈品質', '風險追蹤清單', '產業風險傳導', '估值變化', '連假前跳空風險', '預測存檔', '自動覆盤', '錯誤檢討', '1 級', '2 級', '3 級', '異常事件觸發'): self.assertIn(k, text)


class TestState(unittest.TestCase):
    def res(self, status): return [{'id': 'X1', 'title': 't', 'group': 'g', 'status': status, 'detail': 'd'}]
    def test_never_triggered_stays_pending(self):
        s = {}
        for d in ('2026-12-28', '2026-12-29'): AC.merge_state(s, d, self.res('未觸發'))
        self.assertEqual(AC.overall(s['rules']['X1']), '未觸發（待驗）'); self.assertEqual(s['rules']['X1']['passed_days'], [])
    def test_pass_then_later_fail_becomes_failed(self):
        s = {}; AC.merge_state(s, 'd1', self.res('通過')); self.assertTrue(AC.overall(s['rules']['X1']).startswith('已驗收'))
        AC.merge_state(s, 'd2', self.res('未通過')); self.assertTrue(AC.overall(s['rules']['X1']).startswith('未通過'))
    def test_fail_then_repass_is_marked_with_history(self):
        s = {}; AC.merge_state(s, 'd1', self.res('未通過')); AC.merge_state(s, 'd2', self.res('通過')); self.assertIn('曾有未通過', AC.overall(s['rules']['X1']))
    def test_untriggered_day_does_not_overwrite_last_result(self):
        s = {}; AC.merge_state(s, 'd1', self.res('通過')); AC.merge_state(s, 'd2', self.res('未觸發')); self.assertEqual(s['rules']['X1']['last_triggered_status'], '通過'); self.assertEqual(len(s['rules']['X1']['history']), 2)
    def test_same_day_twice_is_idempotent(self):
        s = {}; AC.merge_state(s, 'd1', self.res('通過')); AC.merge_state(s, 'd1', self.res('通過')); self.assertEqual(len(s['rules']['X1']['history']), 1)
    def test_data_gap_is_its_own_status_not_a_pass(self):
        s = {}; AC.merge_state(s, 'd1', self.res('資料不足')); self.assertIn('資料不足', AC.overall(s['rules']['X1']))
    def test_report_renders_all_five_status_words(self):
        s = {}; res = [{'id': f'R{i}', 'title': 't', 'group': 'g', 'status': st, 'detail': 'd'} for i, st in enumerate(('通過', '未通過', '未觸發', '資料不足', '待改善'))]
        AC.merge_state(s, 'd1', res); md = AC.render('d1', res, s)
        for w in ('通過', '未通過', '未觸發', '資料不足', '待改善'): self.assertIn(w, md)
        self.assertIn('「未觸發」不算通過', md)



class TestStages(unittest.TestCase):
    """分階段驗收：階段是否通過只看核心規則與當天已觸發的規則，不依賴任何條件式（未觸發）規則，避免互相卡住。"""
    def r(self, i, status, phase=1, core=False): return {'id': i, 'title': i, 'group': 'g', 'phase': phase, 'core': core, 'status': status, 'detail': 'd'}
    def stage1(self, **over):
        s = {i: '通過' for i in AC.CORE[1]}; s.update(over)
        res = [self.r(i, st, 1, True) for i, st in s.items()] + [self.r('B01', '未觸發'), self.r('B09', '未觸發'), self.r('A07', '未觸發')]
        return AC.stage_verdict(res, 1)
    def test_stage1_passes_when_core_pass_even_if_conditional_rules_untriggered(self):
        v, why = self.stage1(); self.assertEqual(v, '通過'); self.assertIn('持續追蹤', why); self.assertIn('不算通過', why)
    def test_stage1_fails_if_any_core_rule_fails(self): self.assertEqual(self.stage1(A02='未通過')[0], '未通過')
    def test_stage1_fails_if_a_triggered_conditional_rule_fails(self):
        res = [self.r(i, '通過', 1, True) for i in AC.CORE[1]] + [self.r('B01', '未通過')]; self.assertEqual(AC.stage_verdict(res, 1)[0], '未通過')
    def test_stage1_pending_on_holiday_never_passes(self):
        res = [self.r(i, '未觸發', 1, True) for i in AC.CORE[1]]; self.assertEqual(AC.stage_verdict(res, 1)[0], '待驗')
    def test_core_not_all_triggered_is_pending_not_pass(self):
        res = [self.r(i, '通過', 1, True) for i in AC.CORE[1][:-1]] + [self.r(AC.CORE[1][-1], '未觸發', 1, True)]; self.assertEqual(AC.stage_verdict(res, 1)[0], '待驗')
    def test_stage2_is_independent_of_stage1_and_pending_until_activated(self):
        res = [self.r(i, '通過', 1, True) for i in AC.CORE[1]] + [self.r(i, '未觸發', 2, True) for i in AC.CORE[2]]
        self.assertEqual(AC.stage_verdict(res, 1)[0], '通過'); self.assertEqual(AC.stage_verdict(res, 2)[0], '待驗')
    def test_gap_or_improve_blocks_pass(self):
        for st in ('資料不足', '待改善'): self.assertEqual(self.stage1(B06=st)[0], '未通過')
    def test_core_rules_are_always_on_rules(self):
        by = {r['id']: r for r in AC.rules()}
        for ph in (1, 2):
            for i in AC.CORE[ph]: self.assertIn(i, by)
        for i in ('B01', 'B02', 'B03', 'B04', 'B05', 'B09', 'A04', 'A06', 'A07', 'C03a', 'C03b', 'C03c', 'C04', 'C07', 'C08', 'C09', 'C10'): self.assertNotIn(i, AC.CORE[1] + AC.CORE[2])   # 條件式規則不得當核心
    def test_state_records_stage_history_and_first_pass(self):
        s = {}; ok = [self.r(i, '通過', 1, True) for i in AC.CORE[1]]
        AC.merge_state(s, 'd1', [self.r(i, '未觸發', 1, True) for i in AC.CORE[1]]); self.assertIsNone(s['stages']['1']['first_passed_on'])
        AC.merge_state(s, 'd2', ok); self.assertEqual(s['stages']['1']['first_passed_on'], 'd2'); AC.merge_state(s, 'd3', ok); self.assertEqual(s['stages']['1']['first_passed_on'], 'd2')
    def test_report_shows_stage_table_and_pending_list(self):
        s = {}; res = [self.r(i, '通過', 1, True) for i in AC.CORE[1]] + [self.r('B01', '未觸發')]; AC.merge_state(s, 'd1', res); md = AC.render('d1', res, s)
        self.assertIn('階段一', md); self.assertIn('階段二', md); self.assertIn('持續追蹤（尚未觸發、不算通過）', md); self.assertIn('B01', md)


class TestStage3Causes(unittest.TestCase):
    """V2.2 原因追查：啟用日前不觸發；啟用日後依嚴重度判「待改善」或「未通過」；階段三獨立，不拖累階段一。"""
    def setUp(self):
        import cause_analysis as CA; self.CA = CA; self._fd = AC.AH.facts_days; AC.AH.facts_days = lambda: ['2026-12-23', '2026-12-24', '2026-12-28']
        self.sample = json.loads((ROOT / 'tests' / 'market_fixtures' / 'cause_analysis_sample.json').read_text())
    def tearDown(self): AC.AH.facts_days = self._fd
    def ctx(self, day, ins_extra):
        c = FakeCtx(day, published=True); c.ins.update(ins_extra); c.risk_reg = {'items': [{'id': 'chip_export_act', 'current_status': '尚待確認'}]}; return c
    def test_not_triggered_before_activation_date(self):
        r = evaluate_with(self.ctx('2026-12-28', {}))
        for i in ('E01', 'E02', 'E05', 'E09'): self.assertEqual(r[i]['status'], '未觸發')
    def test_only_price_description_is_improve_not_pass(self):
        r = evaluate_with(self.ctx('2026-12-29', {}))
        self.assertEqual(r['E02']['status'], '待改善'); self.assertEqual(r['E03']['status'], '待改善')
    def test_valid_cause_analysis_passes_core_e_rules(self):
        r = evaluate_with(self.ctx('2026-12-29', {'cause_analysis': self.sample['cause_analysis'], 'predictions': [{'id': '20261229-01'}]}))
        for i in ('E01', 'E02', 'E03', 'E04', 'E05', 'E07', 'E09'): self.assertEqual(r[i]['status'], '通過', (i, r[i]['detail']))
        self.assertEqual(r['E06']['status'], '通過'); self.assertEqual(r['E10']['status'], '未觸發')
    def test_stale_news_is_fail_and_unconfirmed_as_fact_is_fail(self):
        import copy; ca = copy.deepcopy(self.sample['cause_analysis']); ca['search']['sources'][0].pop('newest_progress'); ca['chain']['catalyst']['claim_type'] = '已確認事實'
        r = evaluate_with(self.ctx('2026-12-29', {'cause_analysis': ca, 'predictions': [{'id': '20261229-01'}]}))
        self.assertEqual(r['E04']['status'], '未通過'); self.assertEqual(r['E05']['status'], '未通過')
    def test_stage3_is_independent_of_stage1(self):
        res = [{'id': i, 'title': i, 'group': 'g', 'phase': 3, 'core': True, 'status': '未通過', 'detail': 'd'} for i in AC.CORE[3]] + [{'id': i, 'title': i, 'group': 'g', 'phase': 1, 'core': True, 'status': '通過', 'detail': 'd'} for i in AC.CORE[1]]
        self.assertEqual(AC.stage_verdict(res, 1)[0], '通過'); self.assertEqual(AC.stage_verdict(res, 3)[0], '未通過')
    def test_e_rules_registered_and_core_are_always_on(self):
        ids = {r['id'] for r in AC.rules()}; self.assertTrue({f'E{n:02d}' for n in range(1, 11)} <= ids)
        for i in ('E06', 'E10'): self.assertNotIn(i, AC.CORE[3])        # 條件式規則不得當核心


if __name__ == '__main__':
    unittest.main(verbosity=2)
