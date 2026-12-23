"""tools/market_regime.py 的離線測試（全部用合成資料）：五種燈號判定、連續確認、操作條件含數字、高檔反轉預警、預警驗證狀態。"""
import datetime as dt, math, random, sys, unittest
from pathlib import Path
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import market_regime as M


def weekdays(n, start=dt.date(2025, 1, 1)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5: out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def make(path, vol=5000.0):
    """path：每日收盤列表。開高低由收盤推出，成交額固定（可覆寫）。"""
    days = weekdays(len(path)); o = {}
    for i, d in enumerate(days):
        c = path[i]; p = path[i - 1] if i else c
        o[d] = [p, max(p, c) * 1.003, min(p, c) * 0.997, c, vol]
    return o


def trend(n, start, daily):
    out = [start]
    for _ in range(n - 1): out.append(out[-1] * (1 + daily))
    return out


class TestStates(unittest.TestCase):
    def state(self, path, **k):
        r = M.build(make(path, **k)); return r['state']['code'], r

    def test_steady_uptrend_is_red(self):
        code, r = self.state(trend(200, 10000, 0.004)); self.assertEqual(code, 'red'); self.assertEqual(r['state']['label'], '強勢多頭')

    def test_steady_downtrend_is_green(self):
        code, r = self.state(trend(200, 20000, -0.004)); self.assertEqual(code, 'green'); self.assertEqual(r['state']['action'], '降低曝險、評估退出')

    def test_below_ma60_with_ma20_above_ma60_is_yellow(self):
        # 長期上升後急跌：收盤跌破 MA60，但 MA20 尚在 MA60 之上、MA60 仍上彎 → 趨勢轉弱而非空頭確認
        path = trend(150, 10000, 0.004) + trend(8, 10000 * 1.004 ** 149, -0.02)[1:]
        code, _ = self.state(path); self.assertIn(code, ('yellow', 'green'))
        rows = M.run_series(M.Series(make(path))); raw = [r['raw'] for r in rows if r['raw']]
        self.assertIn('yellow', raw)

    def test_single_day_shock_does_not_flip_confirmed_state(self):
        path = trend(200, 10000, 0.004); up = M.run_series(M.Series(make(path)))[-1]['state']
        path2 = path[:-1] + [path[-1] * 0.93]                                  # 最後一天單日暴跌 7%
        rows = M.run_series(M.Series(make(path2)))
        self.assertEqual(up, 'red'); self.assertEqual(rows[-1]['state'], 'red'); self.assertNotEqual(rows[-1]['raw'], 'red')   # 原始判定變了，但確認後燈號沒翻

    def test_two_consecutive_days_flip_state(self):
        path = trend(200, 10000, 0.004); path2 = path[:-2] + [path[-3] * 0.95, path[-3] * 0.90]
        rows = M.run_series(M.Series(make(path2))); self.assertNotEqual(rows[-1]['state'], 'red')

    def test_insufficient_history(self):
        self.assertIn('error', M.build(make(trend(30, 100, 0.01))))

    def test_every_state_has_label_action_and_risk_mapping(self):
        for c, (ico, label, action) in M.STATE.items(): self.assertTrue(ico and label and action); self.assertTrue(M.RISK_OK[c])


class TestConditions(unittest.TestCase):
    def test_all_states_give_five_condition_groups_with_numbers_and_volume(self):
        S = M.Series(make(trend(200, 10000, 0.002))); k = S.n - 1; lv, vol = M.levels(S, k)
        for code in M.STATE:
            cond, prot = M.conditions(code, lv, vol, 0)
            self.assertEqual(sorted(cond), ['add', 'exit', 'hold', 'reduce', 'reenter'], code)
            for g, items in cond.items():
                self.assertTrue(items, f'{code}.{g}')
                if code != 'green' or g != 'add': self.assertTrue(all(any(ch.isdigit() for ch in x) for x in items), f'{code}.{g} 要含數字')
            for g in ('add', 'reenter'):
                if code != 'green' or g != 'add': self.assertTrue(all(('量' in x or '成交' in x) for x in cond[g]), f'{code}.{g} 要含量能條件')
            self.assertEqual(sorted(prot), ['確認', '觀察', '預警'])

    def test_levels_match_data(self):
        S = M.Series(make(trend(200, 10000, 0.002))); k = S.n - 1; lv, vol = M.levels(S, k)
        self.assertAlmostEqual(lv['MA20'], sum(S.c[k - 19:k + 1]) / 20, places=1); self.assertAlmostEqual(lv['前20日最低'], min(S.l[k - 20:k]), places=1)
        self.assertAlmostEqual(vol['量縮門檻(5日均額×0.8)'], vol['5日均額'] * 0.8, places=1)


class TestTopReversal(unittest.TestCase):
    def peak_series(self, drop_days=8, drop=-0.012, top_vol=True):
        path = trend(150, 10000, 0.004); peak = path[-1]
        path += [peak * (1 + drop * (i + 1)) for i in range(drop_days)]
        return path

    def test_no_warning_in_steady_uptrend(self):
        r = M.build(make(trend(200, 10000, 0.004))); self.assertEqual(r['top_reversal']['level'], 0)

    def test_level_rises_as_drawdown_deepens(self):
        lv = []
        for n in (1, 3, 6, 10):
            r = M.build(make(self.peak_series(drop_days=n))); lv.append(r['top_reversal']['level'])
        self.assertEqual(lv, sorted(lv)); self.assertEqual(lv[-1], 3); self.assertGreaterEqual(lv[1], 1)

    def test_warning_comes_before_deep_drawdown(self):
        path = self.peak_series(drop_days=12); S = M.Series(make(path)); rows = M.run_series(S); peak_k = 149
        first2 = next(k for k in range(peak_k, S.n) if rows[k]['top'] >= 2)
        self.assertGreater(S.c[first2] / S.c[peak_k] - 1, -0.08)              # 預警出現時，自高點回落還不到 8%

    def test_unvalidated_warning_cannot_escalate_alone(self):
        r = M.build(make(self.peak_series(drop_days=10))); self.assertFalse(r['top_reversal']['validation']['can_escalate_alone'])
        self.assertIn(r['top_eval']['validation_status'], ('低於基準', '未驗證', '待樣本外驗證')); self.assertNotEqual(r['top_eval']['validation_status'], '已驗證')

    def test_aux_evidence_does_not_change_level(self):
        S = M.Series(make(trend(200, 10000, 0.004)))
        a = M.build(make(trend(200, 10000, 0.004)), signal_bt=None)['top_reversal']['level']
        b = M.build(make(trend(200, 10000, 0.004)), signal_bt={'today': {'active': [{'id': 'I2', 'name': 'x', 'status': '未驗證'}]}})
        self.assertEqual(a, b['top_reversal']['level']); self.assertEqual(len(b['top_reversal']['aux_evidence_unvalidated']), 1)

    def test_eval_reports_false_alarms_and_base_rate(self):
        rnd = random.Random(3); c = [10000.0]
        for _ in range(450): c.append(c[-1] * (1 + rnd.gauss(0.0004, 0.01)))
        r = M.build(make(c)); e = r['top_eval']
        for k in ('n_warning_events', 'hit_rate_pct', 'false_alarm_rate_pct', 'base_rate_pct', 'lift', 'validation_status'): self.assertIn(k, e)
        self.assertAlmostEqual(e['hit_rate_pct'] + e['false_alarm_rate_pct'], 100.0, places=0)

    def test_state_stats_have_downside_lift(self):
        rnd = random.Random(5); c = [10000.0]
        for _ in range(450): c.append(c[-1] * (1 + rnd.gauss(0.0003, 0.01)))
        r = M.build(make(c))
        for code, v in r['state_stats'].items(): self.assertIn('downside_lift', v)


if __name__ == '__main__':
    unittest.main(verbosity=2)
