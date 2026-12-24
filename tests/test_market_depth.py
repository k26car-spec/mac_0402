"""tools/market_depth.py 的離線測試（合成資料）：指數還原、廣度分類、估值拆解、反彈品質、事件日曆。"""
import datetime as dt, sys, unittest
from pathlib import Path
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import market_depth as D
import market_regime as MR


def depth_day(day, closes, shares, pe=None, cap_scale=1.0):
    """closes/shares: {code: x}；組出一天的 depth 檔（同 collect_depth 輸出格式）。pe: {code: 本益比}。"""
    rows = sorted(((c, shares[c] * closes[c]) for c in closes), key=lambda x: -x[1]); cap_total = sum(v for _, v in rows)
    pe = pe or {}; pe_rows = [(c, v) for c, v in rows if pe.get(c)]
    cap_pe = sum(v for _, v in pe_rows); earn = sum(v / pe[c] for c, v in pe_rows)
    return {'date': day, 'n_stocks': len(rows), 'cap_total': cap_total, 'top': [[c, c, shares[c], closes[c]] for c, _ in rows[:60]],
            'val': {'pe': round(cap_pe / earn, 2) if earn else None, 'pb': 2.0, 'yield_pct': 3.0, 'cap_pe': cap_pe, 'earn_total': earn, 'cap_pb': cap_total, 'book_total': cap_total / 2, 'pe_coverage_pct': 98.0, 'n_pe': len(pe_rows), 'n_loss_or_na': 0}}


def codes(n=12): return [str(1000 + i) for i in range(n)]


class TestDecompose(unittest.TestCase):
    def setUp(self):
        self.cs = codes(); self.sh = {c: 1e9 * (20 - i) for i, c in enumerate(self.cs)}           # 權重由大到小
        self.p0 = {c: 100.0 for c in self.cs}
        self.ohlc = {'2026-12-22': [100, 100, 100, 1000.0, 5000], '2026-12-23': [1000, 1000, 900, 900.0, 5000]}
    def make(self, rets, idx_close=900.0):
        p1 = {c: 100.0 * (1 + rets.get(c, 0.0)) for c in self.cs}
        Dd = {'2026-12-22': depth_day('2026-12-22', self.p0, self.sh), '2026-12-23': depth_day('2026-12-23', p1, self.sh)}
        self.ohlc['2026-12-23'][3] = idx_close; return Dd
    def facts(self, up, down, ew, med, otc, ma20=50, nh=10, nl=10):
        return {'2026-12-23': {'breadth': {'up': up, 'down': down, 'flat': 5, 'ew_return_pct': ew, 'ew_median_pct': med, 'pct_above_ma20': ma20, 'pct_above_ma60': 40, 'new_20d_high': nh, 'new_20d_low': nl}, 'otc': {'pct': otc}, 'sectors': {}}}
    def test_contribution_math(self):
        Dd = self.make({self.cs[0]: -0.10}, idx_close=900.0)                                      # 第一大權值股跌 10%
        d = D.decompose(Dd, self.ohlc, self.facts(300, 700, -1.0, -0.5, -1.0), '2026-12-23')
        tot = sum(self.sh[c] * 100.0 for c in self.cs); w0 = self.sh[self.cs[0]] * 100.0 / tot
        self.assertAlmostEqual(d['top10'][0]['points'], round(1000.0 * w0 * -0.10, 1), places=1)
        self.assertAlmostEqual(d['top10'][0]['weight_pct'], round(w0 * 100, 2), places=2)
        self.assertEqual(d['taiex_change_pts'], -100.0); self.assertAlmostEqual(d['rest_points_estimate'], round(-100.0 - d['top10_points'], 1), places=1)
    def test_near_flat_hides_shares(self):
        Dd = self.make({self.cs[0]: -0.001}, idx_close=999.0)
        d = D.decompose(Dd, self.ohlc, self.facts(500, 500, 0.0, 0.0, 0.0), '2026-12-23')
        self.assertTrue(d['near_flat']); self.assertNotIn('top10_share_pct', d); self.assertIn('share_note', d); self.assertIn('top10_points', d)
    def test_missing_previous_day_is_not_estimated(self):
        Dd = self.make({}); Dd.pop('2026-12-22'); d = D.decompose(Dd, self.ohlc, self.facts(500, 500, 0, 0, 0), '2026-12-23')
        self.assertIn('contribution_error', d); self.assertNotIn('top10_points', d)
    def test_classification_rules(self):
        Dd = self.make({self.cs[0]: 0.02}, idx_close=1030.0)
        c = lambda **k: D.decompose(Dd, self.ohlc, self.facts(**k), '2026-12-23')['classification']
        self.assertEqual(c(up=800, down=200, ew=1.5, med=1.0, otc=1.2, ma20=70)['primary'], '全面性多頭')
        self.assertEqual(c(up=300, down=700, ew=0.2, med=-0.2, otc=0.1)['primary'], '權值股集中上漲')
        Dd2 = self.make({self.cs[0]: -0.05}, idx_close=950.0); self.ohlc['2026-12-23'][3] = 950.0
        d = D.decompose(Dd2, self.ohlc, self.facts(up=100, down=900, ew=-2.0, med=-1.5, otc=-2.5), '2026-12-23'); self.assertEqual(d['classification']['primary'], '全面性空頭')
    def test_internal_weakness_when_index_up_but_median_down(self):
        Dd = self.make({self.cs[0]: 0.01}, idx_close=1010.0)
        d = D.decompose(Dd, self.ohlc, self.facts(up=450, down=550, ew=0.1, med=-0.3, otc=0.0, nl=50, nh=10), '2026-12-23'); self.assertIn('指數上漲但市場內部轉弱', [d['classification']['primary']] + d['classification']['also'])
    def test_missing_breadth_is_data_gap_not_guess(self):
        Dd = self.make({}); d = D.decompose(Dd, self.ohlc, {'2026-12-23': {}}, '2026-12-23'); self.assertEqual(d['classification']['primary'], '資料不足'); self.assertTrue(d['data_gap'])


class TestValuation(unittest.TestCase):
    def series(self, n, pe_start=15.0, pe_step=0.05, earn_growth=0.0):
        cs = codes(); sh = {c: 1e9 for c in cs}; out = {}; base = dt.date(2026, 1, 1); i = 0; k = 0
        while k < n:
            d = base + dt.timedelta(days=i); i += 1
            if d.weekday() >= 5: continue
            pe = pe_start + pe_step * k; eps = 5.0 * (1 + earn_growth) ** k; price = pe * eps
            out[d.isoformat()] = depth_day(d.isoformat(), {c: price for c in cs}, sh, {c: pe for c in cs}); k += 1
        return out
    @staticmethod
    def oh(series): return {d: [1, 1, 1, 100.0 + i, 5000] for i, d in enumerate(sorted(series))}
    def test_percentile_hidden_when_history_short(self):
        s = self.series(40); v = D.valuation(s, self.oh(s), []); self.assertIsNone(v['pe_percentile']); self.assertIn('歷史只有', v['percentile_note'])
    def test_percentile_with_enough_history(self):
        s = self.series(80); v = D.valuation(s, self.oh(s), []); self.assertGreater(v['pe_percentile'], 95); self.assertIsNotNone(v['pe_p25_p50_p75'])
    def test_decomposition_identity(self):
        s = self.series(80, earn_growth=0.002); v = D.valuation(s, self.oh(s), [])
        for n, x in v['decomposition'].items():
            lhs = 1 + x['price_change_pct'] / 100; rhs = (1 + x['earnings_effect_pct'] / 100) * (1 + x['valuation_multiple_effect_pct'] / 100); self.assertAlmostEqual(lhs, rhs, places=2)
    def test_decomposition_uses_real_trading_days_not_file_positions(self):
        s = self.series(130); o = self.oh(s); days = sorted(s)
        for d in days[100:125]: s.pop(d)                                        # 近期缺 25 天（模擬回補中斷）
        v = D.valuation(s, o, [])
        self.assertTrue(v['decomposition']['20'].get('data_gap')); self.assertIn('不推算', v['decomposition']['20']['error'])
        self.assertGreater(v['history_missing_days_of_last_250'], 0); self.assertIn('缺檔', v['percentile_note'])
    def test_decomposition_works_when_contiguous(self):
        s = self.series(80); v = D.valuation(s, self.oh(s), []); self.assertNotIn('error', v['decomposition']['20']); self.assertNotIn('error', v['decomposition']['60'])
    def test_implied_growth_formula(self):
        s = self.series(80); v = D.valuation(s, self.oh(s), []); ey = 100 / v['pe']; self.assertAlmostEqual(v['implied_growth']['by_required_return_pct']['8'], round(8 - ey, 2), places=2)
    def test_erp_proxy_uses_us10y(self):
        s = self.series(80); v = D.valuation(s, self.oh(s), [('2026-05-01', 4.5)]); self.assertAlmostEqual(v['equity_risk_premium_proxy_pct'], round(100 / v['pe'] - 4.5, 2), places=2)
    def test_no_forward_estimates_are_invented(self):
        s = self.series(80); v = D.valuation(s, self.oh(s), []); self.assertTrue(any('預期獲利' in x for x in v['not_available']))


class TestRebound(unittest.TestCase):
    def path(self, bounce=0.02, extra_up=False):
        c = [10000.0]
        for i in range(70): c.append(c[-1] * 1.004)
        for r in (-0.03, -0.03, -0.025, -0.02, -0.02, bounce): c.append(c[-1] * (1 + r))
        return c
    def ohlc(self, c, vol_last=6000.0):
        days = [(dt.date(2025, 1, 1) + dt.timedelta(days=i)) for i in range(len(c) * 2)]; days = [d for d in days if d.weekday() < 5][:len(c)]
        return {d.isoformat(): [c[i - 1] if i else c[0], max(c[i], c[i - 1] if i else c[0]) * 1.003, min(c[i], c[i - 1] if i else c[0]) * 0.997, c[i], vol_last if i == len(c) - 1 else 5000.0] for i, d in enumerate(days)}
    def go(self, c, **k):
        o = self.ohlc(c, **k); S = MR.Series(o); days = sorted(o)
        F = {d: {'breadth': {'up': 400, 'down': 600}, 'otc': {'pct': 0.5}, 'flows': {'foreign': -10.0}, 'tx_foreign_oi': -90000, 'margin': {'balance': 4200.0}, 'sectors': {}} for d in days[-8:]}
        F[days[-1]]['breadth'] = {'up': 800, 'down': 200}; F[days[-1]]['flows'] = {'foreign': 50.0}; F[days[-1]]['tx_foreign_oi'] = -85000
        return D.rebound(S, F, {'top10_share_pct': 80, 'equal_weight_pct': 0.3}, {'state': {'code': 'yellow', 'label': '趨勢轉弱'}}, ['晶片出口管制'])
    def test_not_active_on_normal_day(self):
        c = self.path(bounce=0.002); self.assertFalse(self.go(c)['active'])
    def test_active_after_drop_and_big_bounce(self):
        r = self.go(self.path(bounce=0.03)); self.assertTrue(r['active']); self.assertEqual(len(r['checks']), 12)
    def test_check10_is_left_for_ai(self):
        r = self.go(self.path(bounce=0.03)); c10 = next(x for x in r['checks'] if x['id'] == 10); self.assertEqual(c10['result'], '待AI查證'); self.assertIn('晶片出口管制', c10['value'])
    def test_missing_data_is_not_counted_as_pass(self):
        r = self.go(self.path(bounce=0.03)); s = r['score']; self.assertEqual(s['applicable'] + s['unknown_or_ai'], 12)
        for x in r['checks']:
            if x['result'] == '資料不足／不適用': self.assertNotEqual(x['result'], '符合')
    def test_single_day_bounce_never_confirms_reversal(self):
        r = self.go(self.path(bounce=0.03)); self.assertNotIn(r['primary_class']['code'], ('F', 'G')); self.assertFalse(r['classes']['G']['eligible'])
    def test_every_class_has_support_and_against_lists(self):
        r = self.go(self.path(bounce=0.03))
        for k, v in r['classes'].items(): self.assertIn('supporting', v); self.assertIn('against', v); self.assertIn('eligible', v)
    def test_news_bounce_class_requires_ai(self):
        r = self.go(self.path(bounce=0.03)); self.assertTrue(any('AI' in x for x in r['classes']['C']['supporting']))
    def test_concentrated_bounce_detected(self):
        r = self.go(self.path(bounce=0.03)); self.assertTrue(any('前十大' in x for x in r['classes']['D']['supporting']))


class TestCalendar(unittest.TestCase):
    HOL = {'2027': [['2027-01-01', '中華民國開國紀念日', '依規定放假1日。'], ['2027-01-04', '國曆新年開始交易日', '國曆新年開始交易。'],
                    ['2027-02-01', '農曆春節前最後交易日', '農曆春節前最後交易。'], ['2027-02-02', '市場無交易，僅辦理結算交割作業。', ''], ['2027-02-03', '市場無交易，僅辦理結算交割作業。', ''],
                    ['2027-02-04', '農曆除夕及春節', '依規定於2月4日至2月10日放假7日。']] + [[f'2027-02-{d:02d}', '春節', '放假'] for d in range(5, 11)]}
    def setUp(self): self.old = D.load_holidays; D.load_holidays = lambda years: self.HOL
    def tearDown(self): D.load_holidays = self.old
    def test_closed_dates_exclude_first_and_last_trading_days(self):
        cl = D.closed_dates(self.HOL); self.assertIn('2027-01-01', cl); self.assertNotIn('2027-01-04', cl); self.assertNotIn('2027-02-01', cl); self.assertIn('2027-02-02', cl)
    def test_long_holiday_detected_with_last_trading_day(self):
        c = D.calendar('2027-01-25'); lh = c['long_holiday_within_10_trading_days']; self.assertIsNotNone(lh); self.assertEqual(lh['last_trading_day_before'], '2027-02-01'); self.assertGreaterEqual(lh['closed_days'], 7)
        self.assertTrue(any(e['category'] == '連續假期' for e in c['events']))
    def test_monthly_settlement_is_third_wednesday(self):
        c = D.calendar('2027-01-04'); m = [e for e in c['events'] if '每月第三個週三' in e['name']]; self.assertTrue(m)
        for e in m: self.assertEqual(dt.date.fromisoformat(e['date']).weekday() in (1, 2), True)   # 週三，遇休市提前
    def test_uncertain_dates_are_labeled_for_verification(self):
        c = D.calendar('2027-01-04'); inferred = [e for e in c['events'] if '規律推算' in e['name']]; self.assertTrue(inferred)
        for e in inferred: self.assertIn('需查證', e['confidence'])
    def test_events_are_bucketed_by_horizon(self):
        c = D.calendar('2027-01-04'); self.assertTrue(c['by_horizon']); self.assertTrue(all(k.endswith('個交易日') or k.endswith('天') for k in c['by_horizon']))



class TestHolidayLoading(unittest.TestCase):
    def test_regroup_uses_row_years_not_query_years(self):
        old = {'2026': [['2027-01-01', 'a', '放假'], ['2027-02-04', 'b', '放假']], '2027': [['2027-01-01', 'a', '放假']]}
        r = D.regroup(old); self.assertEqual(list(r), ['2027']); self.assertEqual(len(r['2027']), 2)
    def test_supplement_closes_a_day_the_api_does_not_cover(self):
        import tempfile, json as j
        with tempfile.TemporaryDirectory() as d:
            old = D.SUPPLEMENT; D.SUPPLEMENT = Path(d) / 's.json'; D.SUPPLEMENT.write_text(j.dumps({'2026-12-25': {'name': '行憲紀念日'}}))
            try:
                cl = D.closed_dates({'2027': [['2027-01-01', '開國紀念日', '放假']]}); self.assertIn('2026-12-25', cl); self.assertIn('2027-01-01', cl)
                orig = D.load_holidays; D.load_holidays = lambda years=None: {'2027': [['2027-01-01', '開國紀念日', '放假']]}
                try:
                    c = D.calendar('2026-12-24'); first = [e for e in c['events'] if e['category'] == '期貨結算'][0]
                    self.assertEqual(c['calendar_days_check'] if 'calendar_days_check' in c else 0, 0)
                    nxt = dict((e['date'], e['trading_days_ahead']) for e in c['events'] if e['trading_days_ahead'])
                    self.assertNotIn('2026-12-25', nxt)                                    # 休市日不會被當成交易日
                    self.assertEqual(nxt.get('2026-12-30'), 3)                             # 12/28、12/29、12/30 → 第 3 個交易日
                finally: D.load_holidays = orig
            finally: D.SUPPLEMENT = old

if __name__ == '__main__':
    unittest.main(verbosity=2)
