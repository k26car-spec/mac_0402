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


if __name__ == '__main__':
    unittest.main(verbosity=2)
