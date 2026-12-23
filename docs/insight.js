// 大盤分析：狀態燈號＋六個分析區塊（核心結論、真正原因、矛盾現象、尚未反映的風險、多空情境、昨日驗證與明日觀察）。
// 資料：market-analysis.json 的 insight（AI 產出）、market-facts.json（程式計算的數字）、analysis-history/scoreboard.json（程式覆盤）。
// 全部用 textContent 建立，不吃 HTML；空的欄位與區塊不顯示。台股顏色：紅＝上漲／偏多，綠＝下跌／偏空。
(() => {
  const el = (tag, text, css) => { const e = document.createElement(tag); if (text !== undefined && text !== null) e.textContent = text; if (css) e.style.cssText = css; return e; };
  const kids = (parent, ...c) => { c.filter(Boolean).forEach(x => parent.append(x)); return parent; };
  const RED = '#dc2626', GREEN = '#16a34a', GRAY = '#64748b', INK = '#1e293b';
  const card = (title, sub) => {
    const c = el('div', '', 'background:#fff;border-radius:14px;overflow:hidden;box-shadow:0 2px 10px rgba(0,0,0,0.08);margin-bottom:16px');
    const h = el('div', '', 'background:#1e293b;padding:11px 16px;display:flex;justify-content:space-between;align-items:baseline;gap:8px;flex-wrap:wrap');
    h.append(el('span', title, 'font-size:14px;font-weight:900;color:#fff'));
    if (sub) h.append(el('span', sub, 'font-size:11px;color:#94a3b8'));
    const b = el('div', '', 'padding:14px 16px;font-size:13px;color:#334155;line-height:1.7'); c.append(h, b); c.body = b; return c;
  };
  const label = (t, color) => el('span', t, `display:inline-block;font-size:11px;font-weight:800;color:#fff;background:${color || '#475569'};border-radius:6px;padding:1px 8px;margin-right:6px`);
  const row = (k, v, kc) => { const d = el('div', '', 'margin:4px 0'); d.append(label(k, kc), el('span', v)); return d; };
  const list = (items, css) => { const u = el('ul', '', 'margin:4px 0 4px 18px;padding:0;list-style:disc;' + (css || '')); items.filter(Boolean).forEach(t => u.append(el('li', t))); return u; };
  const h4 = (t, color) => el('div', t, `font-weight:900;font-size:12px;color:${color || INK};margin:12px 0 4px;border-left:4px solid ${color || '#6366f1'};padding-left:8px`);
  const sgn = v => (v > 0 ? '+' : v < 0 ? '−' : '');
  const tone = v => (v > 0 ? RED : v < 0 ? GREEN : GRAY);
  const fmt = (v, d = 0) => (v === null || v === undefined ? '—' : Number(v).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d }));
  const sfmt = (v, d = 0) => (v === null || v === undefined ? '—' : `${sgn(v)}${fmt(Math.abs(v), d)}`);
  const table = (heads, rows, num) => {
    const t = el('table', '', 'width:100%;border-collapse:collapse;font-size:12px;margin:6px 0'), hr = el('tr');
    heads.forEach((h, i) => hr.append(el('th', h, `background:#f8fafc;color:#64748b;padding:6px 8px;text-align:${num && i ? 'right' : 'left'};font-size:11px;white-space:nowrap`)));
    const thead = el('thead'); thead.append(hr); t.append(thead);
    const tb = el('tbody');
    rows.forEach(r => { const tr = el('tr'); r.forEach((c, i) => { const cell = el('td', c && c.t !== undefined ? c.t : c, `padding:6px 8px;border-top:1px solid #f1f5f9;text-align:${num && i ? 'right' : 'left'};${c && c.css ? c.css : ''}`); if (c && c.title) cell.title = c.title; tr.append(cell); }); tb.append(tr); });
    t.append(tb); const w = el('div', '', 'overflow-x:auto'); w.append(t); return w;
  };
  const details = (title, node) => { const d = el('details', '', 'margin-top:10px'); d.append(el('summary', title, 'cursor:pointer;font-weight:800;font-size:12px;color:#4338ca'), node); return d; };

  const STATUS = { red: ['🔴', '#dc2626'], orange: ['🟠', '#ea580c'], yellow: ['🟡', '#ca8a04'], green: ['🟢', '#16a34a'], white: ['⚪', '#64748b'] };

  function statusStrip(ins, date) {
    const s = ins.status; if (!s) return null;
    const [ico, col] = STATUS[s.code] || STATUS.white;
    const c = el('div', '', `background:#fff;border-radius:14px;box-shadow:0 2px 10px rgba(0,0,0,0.08);margin-bottom:16px;border-left:8px solid ${col};padding:14px 16px;display:flex;gap:14px;align-items:center;flex-wrap:wrap`);
    c.append(el('div', ico, 'font-size:34px;line-height:1'));
    const m = el('div', '', 'flex:1;min-width:200px');
    m.append(el('div', `${s.label}｜${s.action}`, `font-size:18px;font-weight:900;color:${col}`), el('div', s.reason, 'font-size:12px;color:#475569;margin-top:2px'));
    const b = el('div', '', 'font-size:11px;color:#64748b;text-align:right'); b.append(el('div', `判斷信心：${s.confidence}`), el('div', `資料完整程度：${s.data_completeness}`), el('div', `分析日 ${date || ins.as_of || ''}`));
    c.append(m, b); return c;
  }

  function block1(ins) {
    const c = ins.core; if (!c) return null; const k = card('一、今日市場核心結論');
    k.body.append(el('div', c.headline, 'font-size:15px;font-weight:900;color:#0f172a;line-height:1.6'));
    if ((c.vs_yesterday || []).length) { k.body.append(h4('與昨日相比', '#0ea5e9'), list(c.vs_yesterday)); }
    const jc = c.judgement_change;
    if (jc && (jc.evidence || []).length) k.body.append(h4(jc.changed ? '今天改變了原本的判斷，因為' : '今天維持原判斷，依據', jc.changed ? '#dc2626' : '#0f766e'), list(jc.evidence));
    k.body.append(row('推動因素', c.main_driver, '#6366f1'), row('最大風險', c.biggest_risk, '#dc2626'));
    if (c.price_zone) k.body.append(row('觀察價格區間', `${fmt(c.price_zone.low, 0)} ～ ${fmt(c.price_zone.high, 0)}${c.price_zone.note ? `（${c.price_zone.note}）` : ''}`, '#0f766e'));
    const lv = (arr, col) => (arr || []).map(x => ({ t: `${fmt(x.level, 0)}`, basis: x.basis, col }));
    const sup = lv(c.support), res = lv(c.resistance);
    if (sup.length || res.length) {
      const rows = []; const n = Math.max(sup.length, res.length);
      for (let i = 0; i < n; i++) rows.push([i === 0 ? '較近' : '次要', res[i] ? { t: `${res[i].t}　${res[i].basis}`, css: `color:${RED}` } : '—', sup[i] ? { t: `${sup[i].t}　${sup[i].basis}`, css: `color:${GREEN}` } : '—']);
      k.body.append(h4('支撐與壓力', '#0f766e'), table(['', '壓力', '支撐'], rows));
    }
    const cond = c.conditions || {};
    if (['hold', 'add', 'reduce', 'exit', 'reenter'].some(x => (cond[x] || []).length)) {
      const g = el('div', '', 'display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px;margin-top:8px');
      [['續抱條件', 'hold', '#0f766e'], ['加碼條件', 'add', RED], ['減碼條件', 'reduce', '#ca8a04'], ['退出條件', 'exit', GREEN], ['重新進場條件', 'reenter', '#6366f1']].forEach(([t, key, col]) => {
        if (!(cond[key] || []).length) return; const b = el('div', '', `background:#f8fafc;border-top:3px solid ${col};border-radius:8px;padding:8px 10px`); b.append(el('div', t, `font-weight:800;color:${col};font-size:12px`), list(cond[key], 'font-size:12px')); g.append(b);
      }); k.body.append(h4('操作條件（價位＝點、成交額＝億元；條件成立才動作）', '#475569'), g);
    }
    if ((c.invalidate || []).length) k.body.append(h4('出現這些要推翻今日結論', '#b91c1c'), list(c.invalidate));
    if (c.confidence_note) k.body.append(el('div', c.confidence_note, 'font-size:11px;color:#64748b;margin-top:8px'));
    return k;
  }

  function factsTables(F) {
    if (!F) return null; const box = el('div'); let any = false;
    const fl = F.flows && F.flows.windows;
    if (fl) {
      const name = { foreign: '外資', trust: '投信', dealer: '自營商', total: '三大法人合計' }; const cols = ['1d', '5d', '10d', '20d', '60d'];
      const rows = Object.keys(name).map(k => [name[k], ...cols.map(c => { const w = fl[k] && fl[k][c]; return w ? { t: sfmt(w.value, 1), css: `color:${tone(w.value)};${w.complete ? '' : 'font-style:italic'}`, title: w.complete ? '' : `僅 ${w.n_available} 天資料` } : '—'; })]);
      box.append(table(['現貨買賣超（億）', '今日', '5日', '10日', '20日', '60日'], rows, true)); any = true;
      const mb = F.margin_balance, oi = F.tx_foreign_oi, rows2 = [];
      if (mb && mb.today != null) rows2.push(['融資餘額（億）', fmt(mb.today, 1), ...['5d', '10d', '20d', '60d'].map(c => { const w = mb.change_windows && mb.change_windows[c]; return w && w.value != null ? { t: sfmt(w.value, 1), css: `color:${tone(w.value)}` } : '—'; })]);
      if (oi && oi.today != null) rows2.push(['台指期外資淨未平倉（口）', fmt(oi.today, 0), ...['5d', '10d', '20d', '60d'].map(c => { const w = oi.change_windows && oi.change_windows[c]; return w && w.value != null ? { t: sfmt(w.value, 0), css: `color:${tone(w.value)}` } : '—'; })]);
      if (rows2.length) box.append(table(['餘額／部位', '今日', '5日變動', '10日變動', '20日變動', '60日變動'], rows2, true));
      box.append(el('div', '斜體＝事實檔天數不足 N 日，僅為已有天數的合計；買超為紅、賣超為綠。', 'font-size:11px;color:#94a3b8'));
    }
    const st = F.structure || {};
    const kv = [];
    if (st.breadth_today) { const b = st.breadth_today; kv.push(['漲跌家數（股票）', `上漲 ${b.up}（漲停 ${b.limit_up ?? '—'}）／下跌 ${b.down}（跌停 ${b.limit_down ?? '—'}）／持平 ${b.flat}`]); kv.push(['等權重平均漲跌', `${sfmt(b.ew_return_pct, 2)}%（中位數 ${sfmt(b.ew_median_pct, 2)}%，${b.n_stocks} 檔普通股）`]); }
    if (st.pct_above_ma20) kv.push(['站上月線(20日)比例', `${st.pct_above_ma20.pct}%（${st.pct_above_ma20.n_stocks} 檔）`]);
    if (st.pct_above_ma60 && st.pct_above_ma60.pct != null) kv.push(['站上季線(60日)比例', `${st.pct_above_ma60.pct}%（${st.pct_above_ma60.n_stocks} 檔）`]);
    if (st.new_20d_high != null) kv.push(['創20日新高／新低家數', `${st.new_20d_high} ／ ${st.new_20d_low}（共 ${st.n_for_highlow} 檔）`]);
    const sp = st.spreads_pct_points || {}; Object.keys(sp).forEach(k => { if (sp[k] != null) kv.push([k + '（百分點）', sfmt(sp[k], 2)]); });
    if (st.tsmc) kv.push(['台積電影響（估計）', `權重約 ${st.tsmc.weight_prev_day_pct_estimate}%，當日 ${sfmt(st.tsmc.return_pct, 2)}%，拉動指數 ${sfmt(st.tsmc.contribution_pct_points_estimate, 2)} 個百分點；扣除台積電約 ${sfmt(st.tsmc.taiex_ex_tsmc_return_pct_estimate, 2)}%`]);
    if (st.structure_hint && st.structure_hint.text) kv.push(['規則判斷', st.structure_hint.text]);
    const sbl = F.sbl, fh = F.foreign_hold_ratio_pct;
    if (sbl && sbl.today != null) kv.push(['借券賣出餘額', `${fmt(sbl.today / 1e8, 2)} 億股；5日變動 ${(sbl.change_windows && sbl.change_windows['5d'] && sbl.change_windows['5d'].value != null) ? sfmt(sbl.change_windows['5d'].value, 2) + ' 億股' : '—'}`]);
    if (fh && fh.today != null) kv.push(['外資持股市值占比', `${fh.today}%（上市普通股，市值加權）`]);
    if (kv.length) { box.append(table(['市場結構', '數據'], kv.map(r => [r[0], { t: r[1], css: 'text-align:left' }]))); any = true; }
    const act = Object.entries(F.flow_scenarios || {}).filter(([, v]) => v.active === true);
    if (act.length) { box.append(h4('今日成立的資金情境（程式判斷，意涵見上方原因）', '#7c3aed'), list(act.map(([k, v]) => `${k}：${Object.entries(v).filter(([x]) => x !== 'active').map(([x, y]) => `${x}=${y}`).join('，')}`))); any = true; }
    const g = F.global;
    if (g && g.rows && g.rows.length) {
      box.append(table(['全球市場', '收盤日', '近1日', '近5日', '共同起算以來', '距120日高'], g.rows.map(r => [r.name, r.asof.slice(5).replace('-', '/'), { t: sfmt(r.chg1d_pct, 2) + '%', css: `color:${tone(r.chg1d_pct)}` }, { t: sfmt(r.chg5d_pct, 2) + '%', css: `color:${tone(r.chg5d_pct)}` }, { t: sfmt(r.since_start_pct, 2) + '%', css: `color:${tone(r.since_start_pct)}` }, { t: sfmt(r.drawdown_from_120d_high_pct, 2) + '%', css: `color:${tone(r.drawdown_from_120d_high_pct)}` }]), true));
      box.append(el('div', g.note, 'font-size:11px;color:#94a3b8')); any = true;
    }
    const cf = F.calendar_flags || []; if (cf.length) { box.append(h4('可能影響數據的特殊日曆因素（只是提醒，不代表已造成影響）', '#92400e'), list(cf)); any = true; }
    return any ? details('數字細節：資金流向多週期比較、市場結構、全球比較', box) : null;
  }

  function block2(ins, F) {
    const c = ins.causes; if (!c) return null; const k = card('二、市場背後真正的原因');
    const chain = [['表面原因', c.surface, '#64748b'], ['直接導火線', c.trigger, '#ea580c'], ['深層結構', c.structural, '#6366f1'], ['關鍵變數', c.key_variable, '#0f766e']];
    chain.forEach(([t, v, col]) => v && k.body.append(row(t, v, col)));
    if ((c.amplifiers || []).length) k.body.append(h4('放大漲跌的因素', '#ea580c'), list(c.amplifiers));
    if (c.timing_check) k.body.append(row('時間檢查', c.timing_check, '#0ea5e9'));
    if ((c.alternatives || []).length) k.body.append(h4('替代解釋與驗證方式', '#7c3aed'), table(['可能的另一種解釋', '怎麼驗證'], c.alternatives.map(a => [{ t: a.explanation, css: 'text-align:left' }, { t: a.test, css: 'text-align:left' }])));
    if ((c.adjustments || []).length) k.body.append(h4('數據還原（扣除特殊因素後）', '#b45309'), table(['項目', '原始數據', '特殊因素', '調整後估算', '限制'], c.adjustments.map(a => [a.item, ...[a.raw, a.special_factor, a.adjusted, a.limit].map(x => ({ t: x, css: 'text-align:left' }))])));
    else if (c.adjustments_note) k.body.append(el('div', `數據還原檢查：${c.adjustments_note}`, 'font-size:12px;color:#64748b;margin-top:8px'));
    const ft = factsTables(F); if (ft) k.body.append(ft);
    return k;
  }

  function block3(ins) {
    const a = ins.contradictions; if (!(a || []).length) return null; const k = card('三、今日值得注意的矛盾現象', `${a.length} 項`);
    a.forEach(x => {
      const b = el('div', '', 'background:#fffbeb;border-left:4px solid #f59e0b;border-radius:8px;padding:10px 12px;margin-bottom:8px');
      b.append(el('div', x.phenomenon, 'font-weight:900;color:#78350f'), el('div', x.why, 'margin:2px 0'));
      const ch = el('div', '', 'margin:4px 0'); (x.causes || []).forEach(t => ch.append(el('span', t, 'display:inline-block;background:#fef3c7;color:#92400e;font-size:11px;border-radius:999px;padding:1px 9px;margin:2px 4px 2px 0'))); b.append(ch);
      b.append(row('怎麼驗證', x.verify, '#0f766e')); k.body.append(b);
    }); return k;
  }

  function block4(ins) {
    const r = ins.unpriced_risks || [], d = ins.devil; if (!r.length && !d) return null; const k = card('四、市場尚未充分反映的風險');
    const rb = ins.risk_basis;
    if (rb) {
      const b = el('div', '', 'background:#f1f5f9;border-radius:8px;padding:8px 12px;margin-bottom:10px;font-size:12px');
      b.append(el('div', rb.escalated ? '今天有用「已驗證」的預警規則升級風險' : '今天沒有用預警規則升級風險（未驗證或低於基準的訊號只當輔助觀察）', 'font-weight:900;color:#334155'));
      if (rb.note) b.append(el('div', rb.note, 'margin-top:2px'));
      if ((rb.data_gaps || []).length) b.append(el('div', `資料不足（不等於風險解除，信心已調降）：${rb.data_gaps.join('、')}`, 'margin-top:2px;color:#b45309'));
      k.body.append(b);
    }
    r.forEach(x => {
      const col = x.stage === '確認' ? '#dc2626' : '#ca8a04'; const b = el('div', '', `background:#f8fafc;border-left:4px solid ${col};border-radius:8px;padding:10px 12px;margin-bottom:8px`);
      b.append(el('div', '', 'display:flex;gap:6px;align-items:baseline;flex-wrap:wrap'));
      b.firstChild.append(label(x.stage, col), el('b', x.risk)); b.append(el('div', `證據：${x.evidence}`, 'margin:2px 0;font-size:12px'), row('觸發看', x.trigger, '#475569')); k.body.append(b);
    });
    if (d) {
      const q = [['最有力的反方理由', d.opposite_case], ['市場可能忽略', d.market_may_miss], ['若明天跌10%，可能原因', d.if_down_10pct], ['若明天大漲，可能遺漏', d.if_big_up_missed], ['什麼證據會讓我們立即改變立場', d.flip_evidence]].filter(x => x[1]);
      if (q.length) { const b = el('div'); q.forEach(([t, v]) => b.append(row(t, v, '#7c3aed'))); k.body.append(details('反方分析', b)); }
    }
    return k;
  }

  function block5(ins) {
    const s = ins.scenarios; if (!s) return null; const k = card('五、未來多空情境與關鍵轉折');
    const g = el('div', '', 'display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:10px');
    [['偏多情境', s.bull, RED], ['基準情境', s.base, '#64748b'], ['偏空情境', s.bear, GREEN]].forEach(([t, v, col]) => {
      if (!v) return; const b = el('div', '', `border-top:4px solid ${col};background:#f8fafc;border-radius:8px;padding:10px 12px`);
      b.append(el('div', t, `font-weight:900;color:${col};margin-bottom:4px`), row('成立條件', v.condition, col), row('價位', v.zone, col), row('轉折訊號', v.turning_point, col)); g.append(b);
    }); k.body.append(g); return k;
  }

  const RES = { '成立': [RED, '✔'], '不成立': [GREEN, '✘'], '資料缺': ['#94a3b8', '？'], '待驗證': ['#94a3b8', '…'] };
  function block6(ins, S, date) {
    const rv = ins.review, tw = ins.tomorrow_watch || [], pr = ins.predictions || []; if (!rv && !tw.length && !pr.length) return null;
    const k = card('六、昨日判斷驗證及明日觀察條件');
    if (rv && (rv.items || []).length) {
      k.body.append(h4('昨日（及到期）判斷驗證——由程式依官方數據判定', '#0ea5e9'));
      k.body.append(table(['預測', '結果', '實際'], rv.items.map(i => { const full = (S && S.recent_reviews || []).find(x => x.prediction_id === i.prediction_id) || (S && S.recent_reviews || []).find(x => x.prediction_id === i.prediction_id); const [col, ic] = RES[i.result] || RES['資料缺'];
        return [{ t: i.statement || i.prediction_id, css: 'text-align:left' }, { t: `${ic} ${i.result}`, css: `color:${col};font-weight:800` }, { t: i.detail || (full && full.detail) || '', css: 'text-align:left;font-size:11px;color:#64748b' }]; })));
      const cm = rv.commentary || {};
      [['判斷正確', cm.right, RED], ['判斷錯誤', cm.wrong, GREEN], ['被忽略的訊號', cm.ignored_signals, '#ca8a04']].forEach(([t, v, col]) => { if ((v || []).length) { k.body.append(h4(t, col), list(v)); } });
      if (cm.timing || cm.error_source || cm.improve) k.body.append(row('預警時機', cm.timing, '#475569'), row('錯誤來源', cm.error_source, '#475569'), row('改進', cm.improve, '#475569'));
    } else if (rv) k.body.append(el('div', '昨日沒有到期的判斷可驗證。', 'color:#64748b'));
    if (tw.length) { k.body.append(h4('明天最重要的三項驗證指標', '#7c3aed')); k.body.append(table(['指標', '看到什麼', '代表'], tw.map(x => [x.indicator, { t: x.threshold, css: 'text-align:left' }, { t: x.meaning, css: 'text-align:left' }]))); }
    if (pr.length) {
      const t = table(['到期日', '類型', '今日判斷（會由程式驗證）'], pr.map(p => [p.verify_on.slice(5).replace('-', '/') + `（${p.horizon.replace('d', '日')}）`, { t: { warning: '預警', direction: '方向', flow: '資金', level: '價位' }[p.tag] || p.tag, css: 'text-align:left' }, { t: p.statement, css: 'text-align:left' }]));
      k.body.append(details(`今日留下的 ${pr.length} 項可驗證判斷（已存檔，不可事後修改）`, t));
    }
    if (S && S.stats && S.stats.all) {
      const a = S.stats.all, w = S.warnings || {}; const line = [];
      line.push(`累計預測 ${S.n_predictions} 筆，已判定 ${a.resolved} 筆（成立 ${a['成立']}、不成立 ${a['不成立']}、資料缺 ${a['資料缺']}）`);
      line.push(a.hit_rate_pct != null ? `命中率 ${a.hit_rate_pct}%` : `命中率：${a.note || '樣本不足'}`);
      if (w.n_resolved) line.push(`預警已判定 ${w.n_resolved} 筆：命中 ${w.hits}、誤報 ${w.false_alarms}`);
      if ((w.missed_warnings || []).length) line.push(`漏報 ${w.missed_warnings.length} 次（${w.missed_warnings.map(x => x.date.slice(5).replace('-', '/') + ' ' + sfmt(x.change_pct, 1) + '%').join('、')}）`);
      const b = el('div', '', 'background:#f1f5f9;border-radius:8px;padding:8px 12px;margin-top:10px;font-size:12px;color:#475569'); b.append(el('b', '預警有效性追蹤：'), list(line, 'margin-top:2px')); k.body.append(b);
    }
    if (S && S.windows) {
      const pc = v => (v === null || v === undefined ? '—' : v + '%'), W = S.windows;
      const rows = Object.keys(W).sort((a, b) => a - b).map(n => { const w = W[n]; return [`近 ${n} 個交易日`, `${w.n_made}／${w.n_resolved}`, pc(w.accuracy_pct), pc(w.warning && w.warning.hit_rate_pct), pc(w.warning && w.warning.false_alarm_rate_pct), `${w.missed}／${w.big_drop_days}　${pc(w.miss_rate_pct)}`, w.avg_lead_days == null ? '—' : `${w.avg_lead_days} 日（${w.n_lead_samples} 筆）`]; });
      k.body.append(h4('預測績效統計（近 20／60／120／250 個交易日；已判定不足 10 筆不顯示比率）', '#475569'), table(['視窗', '預測數／已判定', '準確率', '預警命中率', '預警誤報率', '漏報／大跌日 漏報率', '平均提前預警'], rows, true));
      const notes = [...new Set(Object.values(W).map(w => w.note).filter(Boolean))]; if (notes.length) k.body.append(el('div', notes[0], 'font-size:11px;color:#b45309;margin-top:4px'));
    }
    return k;
  }

  function backtest(F) {
    const bt = F && F.warning_backtest; if (!bt) return null; const k = card('預警規則歷史回測（誤報與漏報揭露）', bt.window);
    k.body.append(el('div', bt.rule_definition, 'font-size:12px;color:#475569'));
    k.body.append(table(['規則', '訊號次數', '命中', '命中率', '誤報率'], Object.entries(bt.rules).map(([n, r]) => [n, String(r.n_signals), String(r.hits), r.hit_rate_pct == null ? '—' : r.hit_rate_pct + '%', r.false_alarm_rate_pct == null ? '—' : r.false_alarm_rate_pct + '%']), true));
    const e = bt.drawdown_events || {};
    k.body.append(el('div', `同期任意一天「5 日內回檔 ≥3%」的基準比率 ${bt.base_rate_pct}%；共 ${e.n_events ?? '—'} 波回檔，其中 ${e.n_missed_by_all_rules ?? '—'} 波事前沒有任何規則發出訊號（漏報率 ${e.miss_rate_pct ?? '—'}%）。`, 'font-size:12px;margin-top:4px'));
    k.body.append(el('div', bt.caveat, 'font-size:11px;color:#b45309;margin-top:4px')); return k;
  }

  const SCOL = { red: '#dc2626', orange: '#ea580c', white: '#64748b', yellow: '#ca8a04', green: '#16a34a' };
  function regimeCard(R) {
    if (!R || !R.state) return null; const s = R.state, tr = R.top_reversal || {}, ev = R.top_eval || {};
    const k = card('燈號判斷標準、高檔反轉預警與獲利保護', `程式依價格與成交金額計算｜資料日 ${R.as_of}`);
    k.body.append(el('div', `${s.icon} ${s.label}｜${s.action}（已持續 ${s.days_in_state} 個交易日${s.raw_label && s.raw_label !== s.label ? `；今日原始判定 ${s.raw_label}，需連續 2 日才切換` : ''}）`, `font-size:14px;font-weight:900;color:${SCOL[s.code]}`));
    k.body.append(list(s.reasons));
    k.body.append(h4('五種燈號的判斷標準（網站與本機共用，由程式執行，AI 不得自訂）', '#475569'), list(R.criteria_text));
    const strip = el('div', '', 'display:flex;height:16px;border-radius:4px;overflow:hidden;margin:8px 0 2px');
    (R.history || []).forEach(h => { const b = el('div', '', `flex:1;background:${h.state ? SCOL[h.state] : '#e2e8f0'}`); b.title = `${h.date} ${h.state ? R.criteria[h.state] : '資料不足'}｜高檔反轉級別 ${h.top}`; strip.append(b); });
    k.body.append(h4('近 250 個交易日燈號走勢（滑鼠停在色塊上看日期）', '#0ea5e9'), strip);
    const st = R.state_stats || {}, nm = { red: '🔴 強勢多頭', orange: '🟠 多頭震盪', white: '⚪ 方向不明', yellow: '🟡 趨勢轉弱', green: '🟢 空頭確認' };
    k.body.append(table(['燈號', '出現天數', '後續20日再跌≥5%的比率', '市場基準', '倍率', '後20日平均報酬'], Object.keys(nm).map(c => { const x = (st[c] || {}), y = x['20'] || {}; return [nm[c], String(y.n_days ?? 0), x.p_down5_20d_pct == null ? '—' : x.p_down5_20d_pct + '%', x.base_p_down5_20d_pct == null ? '—' : x.base_p_down5_20d_pct + '%', x.downside_lift == null ? '—' : String(x.downside_lift), y.mean_ret_pct == null ? '—' : sfmt(y.mean_ret_pct, 2) + '%']; }), true));
    k.body.append(el('div', '倍率＞1＝該燈號之後下跌風險高於平均。這是歷史描述，不是預測；出現天數少的燈號（例如⚪）不能下結論。', 'font-size:11px;color:#64748b'));
    k.body.append(h4(`高檔反轉預警：${tr.label}級（${tr.advice || ''}）`, tr.level >= 2 ? '#dc2626' : '#ca8a04'));
    if ((tr.triggers || []).length) k.body.append(list(tr.triggers));
    if (tr.drawdown_from_high_pct != null) k.body.append(el('div', `距近 60 日最高收盤（${tr.high_date}）${sfmt(tr.drawdown_from_high_pct, 1)}%，高點至今 ${tr.days_since_high} 個交易日。`, 'font-size:12px'));
    const pp = tr.profit_protection || {}; k.body.append(table(['級別', '獲利保護動作'], Object.keys(pp).map(l => [l, { t: pp[l].join('；'), css: 'text-align:left' }])));
    k.body.append(el('div', `驗證狀態：${(tr.validation || {}).status}｜不可單獨升降燈號或風險等級。歷史 ${ev.n_warning_events} 次預警事件：命中 ${ev.hit_rate_pct}%、誤報 ${ev.false_alarm_rate_pct}%（市場基準 ${ev.base_rate_pct}%，倍率 ${ev.lift}）；預警後 20 日平均報酬 ${sfmt(ev.mean_ret20_after_warning_pct, 2)}%（全部日子 ${sfmt(ev.mean_ret20_all_days_pct, 2)}%）。${ev.note || ''}`, 'font-size:12px;color:#b45309;margin-top:4px'));
    if ((tr.aux_evidence_unvalidated || []).length) { k.body.append(h4('輔助證據（未驗證／低於基準，不改變燈號與預警級別）', '#64748b'), list(tr.aux_evidence_unvalidated.map(a => `${a.id} ${a.name}｜${a.status}`))); }
    const cs = R.reversal_cases || [];
    if (cs.length) k.body.append(details(`展開：歷史 ${cs.length} 次高檔反轉案例（預警出現時已回落多少）`, table(['高點日', '高點', '最大回落', '觀察', '預警', '確認'], cs.map(c => { const g = l => (c.warnings[l] ? `${c.warnings[l].date.slice(5)}｜高點後 ${c.warnings[l].days_after_peak} 日｜已回落 ${c.warnings[l].drawdown_at_warning_pct}%` : '—'); return [c.peak_date, fmt(c.peak_close, 0), c.max_drawdown_pct + '%', g('觀察'), g('預警'), g('確認')]; }))));
    k.body.append(el('div', R.caveat, 'font-size:11px;color:#b45309;margin-top:4px')); return k;
  }

  const SBCOL = { '已驗證': '#16a34a', '未驗證': '#ca8a04', '低於基準': '#dc2626', '無訊號樣本': '#64748b' };
  function signalBacktest(SB) {
    if (!SB || !SB.signals) return null;
    const k = card('預警有效性與組合訊號回測', `${SB.period[0]} ～ ${SB.period[1]}（${SB.n_days} 個交易日）`);
    const cnt = {}; SB.signals.forEach(s => { cnt[s.status] = (cnt[s.status] || 0) + 1; });
    k.body.append(el('div', `共 ${SB.signals.length} 個訊號：${Object.entries(cnt).map(([a, b]) => `${a} ${b} 個`).join('、')}。只有「已驗證」的訊號才可單獨作為風險升級依據；「未驗證」只能當輔助觀察、不自動提高決策權重；「低於基準」表示比市場隨便挑一天還不準。`, 'font-size:12px;font-weight:700;color:#334155'));
    const td = SB.today || {};
    const act = (td.active || []);
    k.body.append(h4('今天啟動的訊號', '#0ea5e9'));
    if (act.length) { const d = el('div'); act.forEach(a => d.append(label(`${a.id} ${a.name}｜${a.status}`, SBCOL[a.status]))); k.body.append(d); } else k.body.append(el('div', '今天沒有訊號啟動。'));
    if (td.n_unknown) k.body.append(el('div', td.data_gap_note, 'font-size:12px;color:#b45309;margin-top:4px'));
    const b5 = (SB.market_base || {})[String(SB.primary_horizon)] || {}, ba = b5.all;
    if (ba) k.body.append(el('div', `市場基準（任選一天，未來 ${SB.primary_horizon} 日內出現不利回檔的比率）：${ba.base_rate_pct}%；平均報酬 ${ba.mean_ret_all_pct}%、平均最大回撤 ${ba.mean_mdd_all_pct}%。`, 'font-size:12px;margin-top:6px'));
    const H = String(SB.primary_horizon), g = (s, w, f) => { const x = s.per_horizon[H][w]; return x && x[f] !== undefined && x[f] !== null ? x[f] : null; };
    const n1 = v => (v === null ? '—' : String(v)), pc = v => (v === null ? '—' : v + '%');
    const rows = SB.signals.map(s => [{ t: `${s.id} ${s.name}`, title: s.definition }, { t: s.status, css: `color:${SBCOL[s.status]};font-weight:800` }, n1(g(s, 'all', 'n_signal_days')), `${n1(g(s, 'in_sample', 'n_episodes'))}／${n1(g(s, 'out_of_sample', 'n_episodes'))}`, pc(g(s, 'all', 'hit_rate_pct')), pc(g(s, 'all', 'false_alarm_rate_pct')), pc(g(s, 'all', 'miss_rate_pct')), n1(g(s, 'all', 'lift')), `${n1(g(s, 'in_sample', 'lift'))}／${n1(g(s, 'out_of_sample', 'lift'))}`, n1(g(s, 'all', 'avg_lead_days'))]);
    k.body.append(h4(`各訊號摘要（看未來 ${H} 日；滑鼠停在名稱上可看定義）`, '#475569'), table(['訊號', '狀態', '出現天數', '獨立次數 樣本內／外', '命中率', '誤報率', '漏報率', '倍率 lift', 'lift 樣本內／外', '平均提前天數'], rows, true));
    const full = []; SB.signals.forEach(s => SB.horizons.forEach(h => {
      const a = s.per_horizon[String(h)].all; if (!a || !a.n_signal_days) return;
      full.push([`${s.id} ${s.name}`, `${h} 日`, String(a.n_signal_days), pc(a.hit_rate_pct ?? null), pc(a.false_alarm_rate_pct ?? null), pc(a.miss_rate_pct ?? null), String(a.lift ?? '—'), pc(a.mean_ret_pct ?? null), pc(a.mean_mdd_pct ?? null), `${a.base_rate_pct}%`, n1(a.avg_lead_days ?? null)]);
    }));
    if (full.length) k.body.append(details('展開：1／3／5／10／20 日完整數字（報酬、最大回撤、命中率、誤報率、漏報率、提前天數）', table(['訊號', '期間', '出現天數', '命中率', '誤報率', '漏報率', 'lift', '平均報酬', '平均最大回撤', '市場基準率', '平均提前天數'], full, true)));
    k.body.append(el('div', `驗證方式：時間切分，${SB.in_sample ? `樣本內 ${SB.in_sample[0]}～${SB.in_sample[1]}` : ''}；隔離 ${SB.embargo_days} 個交易日後，樣本外 ${SB.out_of_sample ? `${SB.out_of_sample[0]}～${SB.out_of_sample[1]}` : ''}。不利事件定義：${SB.adverse_definition}。已驗證條件：${SB.rules.validated}。`, 'font-size:11px;color:#64748b;margin-top:8px'));
    k.body.append(el('div', `${SB.multiple_testing_note} ${SB.caveat}`, 'font-size:11px;color:#b45309;margin-top:4px'));
    return k;
  }

  const get = async u => { try { const r = await fetch(`${u}?v=${Date.now()}`, { cache: 'no-store' }); return r.ok ? await r.json() : null; } catch (e) { return null; } };
  let busy = false;
  async function inject() {
    const panel = document.getElementById('market-panel');
    if (!panel || busy || panel.querySelector('#insight-root')) return;
    const banner = [...panel.children].find(x => x.style && x.style.background && x.style.background.includes('linear-gradient')); if (!banner) return;
    busy = true;
    try {
      const [M, F, S, SB, R] = await Promise.all([get('market-analysis.json'), get('market-facts.json'), get('analysis-history/scoreboard.json'), get('signal-backtest.json'), get('market-regime.json')]);
      if (panel.querySelector('#insight-root') || !banner.isConnected) return;
      const root = el('div'); root.id = 'insight-root'; const ins = M && M.insight;
      if (!ins) { busy = false; return; }
      kids(root, statusStrip(ins, M.data_date && String(M.data_date).slice(0, 10)), block1(ins), block2(ins, F), block3(ins), block4(ins), block5(ins), block6(ins, S), regimeCard(R), signalBacktest(SB), backtest(F));
      if (F) root.append(el('div', `事實資料更新：${F.generated_at}（涵蓋 ${F.facts_days} 個交易日）。數字由程式從證交所、櫃買、期交所官方資料計算；國際市場為 Yahoo（非官方）；null／「—」＝尚未公布或查不到，不估算。以上僅描述數據與推論，不是投資建議。`, 'font-size:11px;color:#94a3b8;margin:-6px 2px 16px;line-height:1.6'));
      banner.after(root);
    } catch (e) { console.error('分析區塊載入失敗', e); } finally { busy = false; }
  }
  window.addEventListener('DOMContentLoaded', () => { const p = document.getElementById('market-panel'); if (p) new MutationObserver(inject).observe(p, { childList: true }); });
})();
