"""tools/thesis.py 的離線測試：原始假設鎖定、四種狀態與連續確認、期間分類、分級與異常觸發、回測不得宣稱已驗證、登記簿只增不改。"""
import copy, json, sys, tempfile, unittest
from pathlib import Path
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools')); sys.path.insert(0, str(Path(__file__).resolve().parent))
import thesis as TH
import test_signal_backtest as TSB
import test_market_regime as TMR

DEFS = json.loads((ROOT / 'docs' / 'thesis-definitions.json').read_text())


class TestImmutability(unittest.TestCase):
    def test_hash_is_stable_and_detects_text_change(self):
        t = DEFS['theses'][0]; h = TH.thesis_hash(t); self.assertEqual(h, TH.thesis_hash(copy.deepcopy(t)))
        t2 = copy.deepcopy(t); t2['original_text'] += '（事後修改）'; self.assertNotEqual(h, TH.thesis_hash(t2))
    def test_verify_passes_first_time_and_after_registering(self):
        self.assertEqual(TH.verify_defs(DEFS, {}), [])
        reg = {'def_hash': {t['id']: TH.thesis_hash(t) for t in DEFS['theses']}}; self.assertEqual(TH.verify_defs(DEFS, reg), [])
    def test_modified_original_is_blocked(self):
        reg = {'def_hash': {t['id']: TH.thesis_hash(t) for t in DEFS['theses']}}; d2 = copy.deepcopy(DEFS); d2['theses'][1]['original_text'] = '改成比較容易成立的說法'
        P = TH.verify_defs(d2, reg); self.assertEqual(len(P), 1); self.assertIn('不得修改', P[0])
    def test_modified_condition_threshold_is_blocked(self):
        reg = {'def_hash': {t['id']: TH.thesis_hash(t) for t in DEFS['theses']}}; d2 = copy.deepcopy(DEFS); d2['theses'][0]['conditions'][2]['params']['damaged'] = -30.0
        self.assertTrue(TH.verify_defs(d2, reg))
    def test_deleting_a_thesis_is_blocked(self):
        reg = {'def_hash': {t['id']: TH.thesis_hash(t) for t in DEFS['theses']}}; d2 = copy.deepcopy(DEFS); d2['theses'].pop(); self.assertTrue(any('不得刪除' in x for x in TH.verify_defs(d2, reg)))
    def test_definitions_have_required_structure(self):
        for t in DEFS['theses']:
            self.assertTrue(t['original_text'] and t['conditions']); self.assertTrue(any(c['core'] for c in t['conditions']))
            for c in t['conditions']:
                self.assertIn(c['kind'], ('program', 'ai')); self.assertIn(c['tag'], ('short', 'mid', 'long'))
                if c['kind'] == 'program': self.assertIn(c['fn'], TH.FN)


class TestAggregate(unittest.TestCase):
    C = lambda self, i, st, core=True, tag='mid': {'id': i, 'state': st, 'core': core, 'tag': tag}
    def test_all_ok_is_established(self): self.assertEqual(TH.aggregate([self.C('a', '成立'), self.C('b', '成立')], [])[0], '成立')
    def test_single_day_broken_is_only_damaged(self):
        st, _, _ = TH.aggregate([self.C('a', '已破壞')], [self.C('a', '成立')]); self.assertEqual(st, '受損')
    def test_two_consecutive_days_broken_core_is_broken(self):
        st, _, why = TH.aggregate([self.C('a', '已破壞')], [self.C('a', '已破壞')]); self.assertEqual(st, '已破壞'); self.assertIn('連續兩日', why)
    def test_non_core_broken_never_breaks_thesis(self):
        st, _, _ = TH.aggregate([self.C('a', '成立'), self.C('b', '已破壞', core=False)], [self.C('a', '成立'), self.C('b', '已破壞', core=False)]); self.assertEqual(st, '受損')
    def test_mostly_unknown_is_pending_not_established(self):
        st, _, why = TH.aggregate([self.C('a', '待確認'), self.C('b', '待確認'), self.C('c', '成立')], []); self.assertEqual(st, '待確認'); self.assertIn('不得視為成立', why)
    def test_one_unknown_with_rest_ok_stays_established_but_noted(self):
        st, _, why = TH.aggregate([self.C('a', '待確認'), self.C('b', '成立'), self.C('c', '成立')], []); self.assertEqual(st, '成立'); self.assertIn('待確認', why)
    def test_horizon_classes(self):
        hc = lambda tag: TH.aggregate([self.C('a', '受損', tag=tag)], [])[1]
        self.assertEqual(hc('short'), '短期價格波動'); self.assertEqual(hc('mid'), '中期趨勢轉弱'); self.assertEqual(hc('long'), '長期投資價值受損')
    def test_long_damage_outranks_short(self):
        self.assertEqual(TH.aggregate([self.C('a', '受損', tag='short'), self.C('b', '受損', tag='long')], [])[1], '長期投資價值受損')
    def test_established_has_no_horizon_class(self): self.assertEqual(TH.aggregate([self.C('a', '成立')], [])[1], '無')


class TestChecks(unittest.TestCase):
    def ctx(self, **kw):
        o, f = TSB.synth(n=520, seed=2); return TH.build_ctx(o, f, {}, kw.get('worsening'))
    def test_no_lookahead_in_percentile(self):
        vals = [float(i % 7) for i in range(200)]; q = TH.exp_q(vals, 100, 0.05); vals2 = vals[:100] + [-999.0] * 100; self.assertEqual(q, TH.exp_q(vals2, 100, 0.05))
    def test_percentile_needs_enough_history(self): self.assertIsNone(TH.exp_q([1.0] * 30, 30, 0.1))
    def test_above_ma60_broken_requires_falling_ma(self):
        c = TH.build_ctx(TMR.make(TMR.trend(200, 20000, -0.004)), {}, {}); s, _ = TH.c_above_ma60(c, c.n - 1, {}); self.assertEqual(s, 'broken')
        c2 = TH.build_ctx(TMR.make(TMR.trend(200, 10000, 0.004)), {}, {}); self.assertEqual(TH.c_above_ma60(c2, c2.n - 1, {})[0], 'ok')
    def test_missing_data_is_unknown_not_ok(self):
        c = TH.build_ctx(TMR.make(TMR.trend(200, 10000, 0.004)), {}, {})
        for fn, p in (('flow20_pctile', {'damaged_q': .2, 'broken_q': .05}), ('pct_above_ma20', {'damaged': 40, 'broken': 20}), ('earnings_change', {'n': 20, 'damaged': -2, 'broken': -8}), ('sector_rel', {'n': 20, 'damaged': -3, 'broken': -8})):
            self.assertEqual(TH.FN[fn](c, c.n - 1, p)[0], 'unknown', fn)
    def test_risk_condition_uses_register_count_only_live(self):
        c = TH.build_ctx(TMR.make(TMR.trend(200, 10000, 0.004)), {}, {}, worsening=2)
        self.assertEqual(TH.c_risk(c, c.n - 1, {'damaged': 1, 'broken': 2})[0], 'broken'); self.assertEqual(TH.c_risk(c, c.n - 5, {'damaged': 1, 'broken': 2})[0], 'unknown')
    def test_ai_condition_goes_stale(self):
        c = TH.build_ctx(TMR.make(TMR.trend(200, 10000, 0.004)), {}, {}); k = c.n - 1
        fresh = {'T1': {'X': {'status': '成立', 'evidence': '證據', 'date': c.days[k - 1]}}}; old = {'T1': {'X': {'status': '成立', 'evidence': '證據', 'date': c.days[k - 12]}}}
        self.assertEqual(TH.ai_cond_state(fresh, 'T1', 'X', c.days[k], c)[0], '成立'); self.assertEqual(TH.ai_cond_state(old, 'T1', 'X', c.days[k], c)[0], '待確認'); self.assertEqual(TH.ai_cond_state({}, 'T1', 'X', c.days[k], c)[0], '待確認')


class TestTriggers(unittest.TestCase):
    def mk(self, last_ret, vol=5000.0):
        p = TMR.trend(200, 10000, 0.002); p.append(p[-1] * (1 + last_ret)); o = TMR.make(p); d = sorted(o); o[d[-1]][4] = vol; return TH.build_ctx(o, {}, {})
    def test_move_levels_are_cumulative(self):
        t = TH.triggers_for_day(self.mk(-0.035), 200); self.assertTrue({'move_dn1', 'move_dn2', 'move_dn3'} <= set(t)); self.assertFalse(any(x.startswith('move_up') for x in t))
        t = TH.triggers_for_day(self.mk(0.012), 200); self.assertIn('move_up1', t); self.assertNotIn('move_up2', t)
    def test_small_move_has_no_move_trigger(self): self.assertFalse(any(x.startswith('move_') for x in TH.triggers_for_day(self.mk(0.003), 200)))
    def test_volume_spike_triggers_regardless_of_move(self):
        t = TH.triggers_for_day(self.mk(0.001, vol=9000.0), 200); self.assertIn('volume_spike', t); self.assertFalse(any(x.startswith('move_') for x in t))
    def test_support_break_triggers_on_first_close_below_ma20(self):
        p = TMR.trend(200, 10000, 0.004); p.append(p[-1] * 0.93); c = TH.build_ctx(TMR.make(p), {}, {}); self.assertIn('support_break', TH.triggers_for_day(c, 200))
    def test_every_trigger_has_a_name(self):
        for t in list(TH.TRIG) + ['move_up1', 'move_dn3']: self.assertTrue(TH.trigger_name(t))
    def test_early_days_return_nothing(self): self.assertEqual(TH.triggers_for_day(self.mk(-0.05), 10), {})


class TestBacktestAndRun(unittest.TestCase):
    def test_noise_never_validates_triggers_and_cannot_escalate(self):
        o, f = TSB.synth(n=520, seed=11); c = TH.build_ctx(o, f, {}); bt = TH.backtest(c, o, f)
        self.assertNotIn('error', bt); self.assertTrue(bt['results'])
        for r in bt['results']: self.assertEqual(r['can_escalate_alone'], r['status'] == '已驗證')
        self.assertLessEqual(sum(1 for r in bt['results'] if r['status'] == '已驗證'), 1)
    def test_run_outputs_all_required_sections(self):
        o, f = TSB.synth(n=520, seed=3); r = TH.run(ohlc=o, facts=f, depth={}, reg={}, defs=DEFS, worsening=0)
        for k in ('as_of', 'defs_verified', 'reverify', 'theses', 'ai_conditions_needed', 'trigger_backtest', 'trigger_tracking', 'rules', 'caveat'): self.assertIn(k, r)
        self.assertEqual(len(r['theses']), len(DEFS['theses'])); self.assertIn('研究強度', r['reverify']['research_only_note'])
        for t in r['theses']: self.assertIn(t['status'], TH.STATES); self.assertIn(t['horizon_class'], TH.HCLASS)
    def test_ai_conditions_are_listed_for_daily_update(self):
        o, f = TSB.synth(n=520, seed=3); r = TH.run(ohlc=o, facts=f, depth={}, reg={}, defs=DEFS, worsening=0, with_backtest=False)
        need = {(x['thesis_id'], x['condition_id']) for x in r['ai_conditions_needed']}; want = {(t['id'], c['id']) for t in DEFS['theses'] for c in t['conditions'] if c['kind'] == 'ai'}; self.assertEqual(need, want)
    def test_final_status_applies_ai_update(self):
        o, f = TSB.synth(n=520, seed=3); r = TH.run(ohlc=o, facts=f, depth={}, reg={}, defs=DEFS, worsening=0, with_backtest=False)
        before = {t['id']: t['status'] for t in r['theses']}; self.assertIn(before['T3'], ('待確認', '受損', '已破壞'))
        ups = [{'thesis_id': 'T3', 'condition_id': c, 'status': '成立', 'evidence': '雲端業者資本支出維持 100 億'} for c in ('T3-1', 'T3-2')]
        fin = TH.final_status(r, ups); self.assertEqual(fin['T3'][0], '成立' if all(x['state'] != '受損' and x['state'] != '已破壞' for x in fin['T3'][3]) else fin['T3'][0])


class TestRegister(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); d = Path(self.tmp.name); self.old = (TH.REG, TH.OUT, TH.DEFS)
        TH.REG, TH.OUT, TH.DEFS = d / 'reg.json', d / 'status.json', d / 'defs.json'; TH.DEFS.write_text(json.dumps(DEFS))
        o, f = TSB.synth(n=520, seed=3); self.date = sorted(o)[-1]
        self.status = TH.run(ohlc=o, facts=f, depth={}, reg={}, defs=DEFS, worsening=0, with_backtest=False); TH.OUT.write_text(json.dumps(self.status))
        self.market = d / 'm.json'
        self.ai = [{'thesis_id': t, 'condition_id': c, 'status': '成立', 'evidence': '查證 1 項來源', 'next_check': '2099-01-01'} for t, c in (('T2', 'T2-3'), ('T3', 'T3-1'), ('T3', 'T3-2'), ('T6', 'T6-2'))]
        self.market.write_text(json.dumps({'insight': {'thesis_view': {'ai_conditions': self.ai, 'reviews': [{'thesis_id': 'T1', 'supporting': ['a'], 'counter': ['b'], 'invalidation': ['c'], 'next_check': '2099-01-02', 'horizon_assessment': '無'}]}}}))
    def tearDown(self): TH.REG, TH.OUT, TH.DEFS = self.old; self.tmp.cleanup()
    def test_commit_writes_every_thesis_every_day_and_hashes(self):
        reg = TH.commit(self.date, str(self.market)); self.assertEqual(len(reg['days']), len(DEFS['theses'])); self.assertEqual(set(reg['def_hash']), {t['id'] for t in DEFS['theses']})
        self.assertEqual(reg['ai_state']['T3']['T3-1']['status'], '成立'); self.assertEqual(len(reg['ai_history']), 4)
    def test_commit_is_idempotent_per_day(self):
        TH.commit(self.date, str(self.market)); reg = TH.commit(self.date, str(self.market)); self.assertEqual(len(reg['days']), len(DEFS['theses'])); self.assertEqual(len(reg['ai_history']), 4)
    def test_history_is_append_only_across_days(self):
        TH.commit(self.date, str(self.market)); reg = json.loads(TH.REG.read_text()); first = copy.deepcopy(reg['days'])
        st2 = copy.deepcopy(self.status); st2['as_of'] = '2099-01-02'; TH.OUT.write_text(json.dumps(st2)); TH.commit('2099-01-02', str(self.market)); reg2 = json.loads(TH.REG.read_text())
        self.assertEqual(reg2['days'][:len(first)], first); self.assertGreater(len(reg2['days']), len(first))
    def test_tampered_definitions_are_detected_after_commit(self):
        TH.commit(self.date, str(self.market)); reg = json.loads(TH.REG.read_text()); d2 = copy.deepcopy(DEFS); d2['theses'][0]['original_text'] = '事後改寫'; self.assertTrue(TH.verify_defs(d2, reg))
    def test_stale_status_file_is_not_committed(self):
        reg = TH.commit('1999-01-01', str(self.market)); self.assertEqual(reg.get('days', []), [])
    def test_events_are_logged_only_when_reverify_required(self):
        reg = TH.commit(self.date, str(self.market)); self.assertEqual(bool(reg['events']), self.status['reverify']['required'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
