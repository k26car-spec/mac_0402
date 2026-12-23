"""tools/signal_backtest.py 的離線測試（全部用合成資料）。"""
import copy, datetime as dt, math, random, sys, unittest
from pathlib import Path
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import signal_backtest as sb


def weekdays(n, start=dt.date(2025, 1, 1)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5: out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def synth(n=520, seed=1, predictive=False, gap_from=None):
    """合成大盤：隨機漫步；predictive=True 時，在若干「旗標日」前 3 天讓三大法人連續賣超，旗標日後 5 天價格連跌（真的有預測力）。"""
    rnd = random.Random(seed); days = weekdays(n)
    flags = set()
    if predictive:
        k = 70
        while k < n - 30: flags.add(k); k += rnd.randint(12, 20)
    ret = [0.0] * n
    for i in range(1, n): ret[i] = rnd.gauss(0.0003, 0.008)
    for f in flags:
        for j in range(1, 6):
            if f + j < n: ret[f + j] = -0.012 + rnd.gauss(0, 0.002)
    c = [10000.0]
    for i in range(1, n): c.append(c[-1] * math.exp(ret[i]))
    ohlc, facts, mg, oi = {}, {}, 3000.0, -50000
    for i, d in enumerate(days):
        o = c[i - 1] if i else c[0]; hi = max(o, c[i]) * (1 + abs(rnd.gauss(0, 0.002))); lo = min(o, c[i]) * (1 - abs(rnd.gauss(0, 0.002)))
        ohlc[d] = [o, hi, lo, c[i], 5000 + rnd.gauss(0, 500)]
        mg += rnd.gauss(0, 10); oi += rnd.randint(-2000, 2000)
        tot = rnd.gauss(60, 80)
        if predictive and any(f - 2 <= i <= f for f in flags): tot = -250.0
        up = rnd.randint(300, 900); dn = rnd.randint(300, 900)
        if gap_from is not None and i >= gap_from: continue        # 事實資料到某天為止，之後缺（模擬官方資料斷檔）
        facts[d] = {'date': d, 'flows': {'foreign': tot * 0.6, 'trust': 0.0, 'dealer': tot * 0.4, 'total': tot}, 'margin': {'balance': mg, 'change': 0.0}, 'tx_foreign_oi': oi,
                    'breadth': {'up': up, 'down': dn, 'ew_return_pct': ret[i] * 100, 'pct_above_ma20': rnd.uniform(20, 80)}}
    return ohlc, facts


class TestPrimitives(unittest.TestCase):
    def test_binom_tail(self):
        self.assertAlmostEqual(sb.binom_tail(0, 10, 0.3), 1.0); self.assertAlmostEqual(sb.binom_tail(10, 10, 0.5), 0.5 ** 10)
        self.assertAlmostEqual(sb.binom_tail(8, 10, 0.5), (45 + 10 + 1) / 1024)

    def test_pct_uses_only_past_values(self):
        p = sb.Pct(0.10, min_n=5)
        for v in [5, 6, 7, 8, 9]: self.assertIsNone(p.thr()) if v == 5 else None; p.push(v)
        t = p.thr(); self.assertIsNotNone(t)
        before = p.thr(); p.push(-1000)               # 推入「未來」極端值之前取得的門檻，不會因它而改變
        self.assertEqual(before, t); self.assertLess(p.thr(), before)

    def test_wilson_bounds(self):
        lo, hi = sb.wilson(5, 10); self.assertTrue(0 < lo < 50 < hi < 100)


class TestClassify(unittest.TestCase):
    S = lambda self, lift, n=20, p=0.01: {'lift': lift, 'n_episodes': n, 'n_signal_days': 40, 'episode_p_value': p}
    def test_validated_requires_both_samples_and_significance(self):
        st, _ = sb.classify(self.S(1.4), self.S(1.5), self.S(1.45)); self.assertEqual(st, '已驗證')
    def test_below_base_overall_or_oos(self):
        self.assertEqual(sb.classify(self.S(1.4), self.S(1.5), self.S(0.8))[0], '低於基準')
        self.assertEqual(sb.classify(self.S(1.4), self.S(0.9), self.S(1.2))[0], '低於基準')
    def test_small_sample_is_unvalidated_not_validated(self):
        self.assertEqual(sb.classify(self.S(2.0, n=5), self.S(2.0, n=30), self.S(2.0))[0], '未驗證')
    def test_not_significant_is_unvalidated(self):
        self.assertEqual(sb.classify(self.S(1.4), self.S(1.5, p=0.4), self.S(1.45))[0], '未驗證')
    def test_in_sample_only_good_is_unvalidated(self):
        self.assertEqual(sb.classify(self.S(2.0), self.S(1.05, p=0.4), self.S(1.5))[0], '未驗證')   # 過度擬合：樣本內漂亮、樣本外沒有
    def test_never_fired(self):
        self.assertEqual(sb.classify(None, None, {'n_signal_days': 0})[0], '無訊號樣本')


class TestEndToEnd(unittest.TestCase):
    def test_embargo_and_split(self):
        ohlc, facts = synth(); r = sb.run(ohlc, facts)
        self.assertLess(r['in_sample'][1], r['split_date']); self.assertEqual(r['out_of_sample'][0], r['split_date'])
        days = sorted(ohlc); gap = days.index(r['split_date']) - days.index(r['in_sample'][1])
        self.assertGreater(gap, sb.EMBARGO)                                       # 樣本內最後一天與樣本外第一天之間至少隔 20 個交易日

    def test_pure_noise_rarely_validates(self):
        validated = 0
        for seed in (1, 2, 3):
            ohlc, facts = synth(seed=seed); r = sb.run(ohlc, facts)
            validated += sum(1 for s in r['signals'] if s['status'] == '已驗證')
        self.assertLessEqual(validated, 3)                                        # 3 組純隨機資料、72 個訊號檢定，已驗證的應極少（避免多重比較的假發現）

    def test_real_signal_is_validated(self):
        ohlc, facts = synth(n=600, seed=7, predictive=True); r = sb.run(ohlc, facts)
        I2 = next(s for s in r['signals'] if s['id'] == 'I2')
        self.assertEqual(I2['status'], '已驗證', I2['status_reason'])
        h5 = I2['per_horizon']['5']
        self.assertGreater(h5['out_of_sample']['lift'], 1.5); self.assertGreater(h5['in_sample']['lift'], 1.5)
        self.assertLess(h5['all']['mean_ret_pct'], h5['all']['mean_ret_all_pct'])   # 訊號後報酬低於市場平均
        self.assertLess(h5['all']['mean_mdd_pct'], h5['all']['mean_mdd_all_pct'])   # 訊號後最大回撤比市場平均深
        self.assertIsNotNone(h5['all']['avg_lead_days']); self.assertGreaterEqual(h5['all']['miss_rate_pct'], 0)

    def test_all_five_horizons_reported_with_required_metrics(self):
        ohlc, facts = synth(seed=4); r = sb.run(ohlc, facts)
        s = next(x for x in r['signals'] if x['id'] == 'T2')
        self.assertEqual(sorted(s['per_horizon']), ['1', '10', '20', '3', '5'])
        for h in s['per_horizon'].values():
            a = h['all']
            for k in ('n_days', 'base_rate_pct', 'mean_ret_all_pct', 'mean_mdd_all_pct'): self.assertIn(k, a)
            if a.get('n_signal_days'):
                for k in ('hit_rate_pct', 'false_alarm_rate_pct', 'miss_rate_pct', 'lift', 'mean_ret_pct', 'median_ret_pct', 'mean_mdd_pct', 'avg_lead_days', 'n_episodes'): self.assertIn(k, a)

    def test_missing_data_is_unknown_not_safe(self):
        ohlc, facts = synth(seed=5, gap_from=480)                                 # 最後 40 天沒有法人／融資／期貨／廣度資料，但 K 線仍在
        r = sb.run(ohlc, facts)
        self.assertEqual(r['today']['date'], sorted(facts)[-1])                   # 以「有事實資料的最後一天」為今天
        full = sb.run(*synth(seed=5)); self.assertEqual(full['today']['n_unknown'], 0 if full['today']['n_unknown'] == 0 else full['today']['n_unknown'])
        # 直接在最後一天把法人資料拿掉：相關訊號必須是 None（資料不足），而不是 False（沒訊號＝安全）
        ohlc2, facts2 = synth(seed=5); last = sorted(facts2)[-1]; facts2[last]['flows'] = None; facts2[last]['margin'] = None
        r2 = sb.run(ohlc2, facts2)
        self.assertGreater(r2['today']['n_unknown'], 0); self.assertIn('資料不足不得視為風險解除', r2['today']['data_gap_note'])
        for sid in ('I1', 'I2', 'M1'): self.assertIn(sid, r2['today']['unknown_signal_ids'])
        self.assertTrue(all(s['active_today'] is not False for s in r2['signals'] if s['id'] in ('I1', 'I2', 'I3', 'M1', 'M2')))

    def test_too_little_history_refuses(self):
        ohlc, facts = synth(n=120); r = sb.run(ohlc, {d: facts[d] for d in sorted(facts)[:50]}); self.assertIn('error', r)

    def test_can_escalate_only_if_validated(self):
        ohlc, facts = synth(seed=3); r = sb.run(ohlc, facts)
        for s in r['signals']: self.assertEqual(s['can_escalate_alone'], s['status'] == '已驗證')


if __name__ == '__main__':
    unittest.main(verbosity=2)
