// 00981A 分頁：前二十大持股的估算成本、未實現損益、每日加減碼追蹤。
// 資料：cost-00981A.json（由本機程式以官方持股歷史＋證交所/櫃買收盤價計算）。全部用 textContent，不吃 HTML。
(() => {
  const el = (t, text, css) => { const e = document.createElement(t); if (text !== undefined) e.textContent = text; if (css) e.style.cssText = css; return e; };
  const f0 = n => Math.round(n).toLocaleString('en-US');
  const f1 = n => n.toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  const RED = 'color:#dc2626;font-weight:800', GREEN = 'color:#16a34a;font-weight:800', GRAY = 'color:#64748b';
  const tone = v => (v > 0 ? RED : v < 0 ? GREEN : GRAY), sign = v => (v > 0 ? '+' : v < 0 ? '−' : '');
  const money = v => { const a = Math.abs(v); return sign(v) + (a >= 1e8 ? (a / 1e8).toFixed(2) + ' 億' : f0(a / 1e4) + ' 萬'); };
  const TD = 'padding:7px 6px;text-align:right;border-bottom:1px solid #f1f5f9;white-space:nowrap;font-size:13px';
  const TH = 'background:#f8fafc;color:#64748b;font-size:11px;padding:8px 6px;text-align:right;border-bottom:1px solid #e2e8f0;white-space:nowrap';
  const td = (text, css = '', first = false) => el('td', text, TD + (first ? ';text-align:left;padding-left:12px' : '') + ';' + css);
  const th = (text, first = false) => el('th', text, TH + (first ? ';text-align:left;padding-left:12px' : ''));
  const pill = (text, bg, fg) => el('span', text, `display:inline-block;font-size:11px;padding:1px 7px;border-radius:999px;font-weight:700;background:${bg};color:${fg}`);

  function build(d, latestBasis) {
    const box = el('div', '', 'margin-bottom:14px;border-radius:14px;overflow:hidden;box-shadow:0 1px 4px #0001;background:#fff');
    box.id = 'cost-section';
    box.append(el('div', `前二十大持股｜估算成本與未實現損益（成本資料基準日 ${d.latest_date}）`, 'background:#7c3aed;color:#fff;padding:12px 16px;font-weight:900;font-size:15px'));
    const meta = el('div', '', 'display:flex;flex-wrap:wrap;gap:6px 18px;padding:8px 16px;font-size:12px;color:#475569;background:#f5f3ff;border-bottom:1px solid #e9d5ff');
    for (const [k, v] of [['成本估算起算日', d.start_date], ['持股與股價基準日', d.latest_date], ['資料更新時間', d.generated_at]]) {
      const s = el('span'); s.append(el('span', k + '：'), el('b', v, 'color:#1e293b')); meta.append(s);
    }
    box.append(meta);
    if (d.warning) box.append(el('div', `⚠️ ${d.warning}`, 'background:#fee2e2;color:#991b1b;padding:8px 16px;font-size:12px;font-weight:700'));
    if (latestBasis && latestBasis > d.latest_date)
      box.append(el('div', `⚠️ 成本表只更新到 ${d.latest_date}，上方持股資料已是 ${latestBasis}，兩者不是同一天。`, 'background:#fef3c7;color:#92400e;padding:8px 16px;font-size:12px;font-weight:700'));
    let cost = 0, val = 0, w = 0, pend = 0;
    for (const s of d.stocks) { w += s.weight; if (s.cost_status === 'pending') { pend++; continue; } cost += s.avg_cost * s.lots * 1000; val += s.last_price * s.lots * 1000; }
    const sum = el('div', '', 'display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:8px;padding:12px 14px;border-bottom:1px solid #e2e8f0');
    for (const [k, v, css] of [['前二十大合計權重', w.toFixed(2) + '%', ''], [pend ? `估算總成本（${pend} 檔待確認未計入）` : '估算總成本', (cost / 1e8).toFixed(1) + ' 億', ''], ['市值', (val / 1e8).toFixed(1) + ' 億', ''],
        ['未實現損益', money(val - cost), tone(val - cost)], ['報酬率', sign(val - cost) + Math.abs((val / cost - 1) * 100).toFixed(1) + '%', tone(val - cost)]]) {
      const c = el('div', '', 'background:#f8fafc;border-radius:10px;padding:7px 8px;text-align:center');
      c.append(el('div', k, 'color:#64748b;font-size:11px;font-weight:700'), el('div', v, 'font-size:16px;font-weight:900;' + css)); sum.append(c);
    }
    box.append(sum);
    const wrap = el('div', '', 'overflow-x:auto'), tbl = el('table', '', 'width:100%;border-collapse:collapse'), hr = el('tr');
    ['股票', '持股張數（張）', '持股權重', '估算平均成本', '最新股價', '未實現損益', '報酬率', '起始部位占比', '近況（加減碼）'].forEach((x, i) => hr.append(th(x, i === 0)));
    const thead = el('thead'); thead.append(hr); tbl.append(thead);
    const tb = el('tbody'); tbl.append(tb); wrap.append(tbl); box.append(wrap);
    d.stocks.forEach((s, i) => {
      const tr = el('tr', '', 'cursor:pointer'), st = s.streak;
      const name = td('', '', true); name.append(el('b', `${i + 1}. ${s.name}`), el('span', ` ${s.code}`, 'color:#94a3b8;font-size:11px'));
      const flagged = (s.corp_action_notes || []).some(x => x.includes('待人工確認'));
      if (flagged) { const mark = el('span', ' ⓘ', 'color:#b45309;font-weight:800;cursor:help'); mark.title = s.corp_action_notes.filter(x => x.includes('待人工確認')).join('\n'); name.append(mark); }
      tr.append(name);
      const wait = s.cost_status === 'pending', WAIT = 'color:#b45309;font-weight:800';
      tr.append(td(f0(s.lots)), td(s.weight.toFixed(2) + '%'), td(wait ? '待確認' : f1(s.avg_cost), wait ? WAIT : ''), td(f1(s.last_price)),
        td(wait ? '待確認' : money(s.pnl), wait ? WAIT : tone(s.pnl)), td(wait ? '待確認' : `${sign(s.pnl_pct)}${Math.abs(s.pnl_pct).toFixed(1)}%`, wait ? WAIT : tone(s.pnl_pct)),
        td(s.start_lots > 0 ? `至多 ${(s.start_share_of_now * 100).toFixed(1)}%` : '0%（起算後新建倉）', s.start_lots > 0 ? 'color:#b45309;font-weight:700' : GRAY));
      const last = td('', 'line-height:1.6');
      const l1 = el('div');
      if (st.days) {
        l1.append(st.dir > 0 ? pill(`連續交易日加碼 ${st.days} 天 ${sign(st.lots)}${f0(Math.abs(st.lots))} 張`, '#fee2e2', '#b91c1c') : pill(`連續交易日減碼 ${st.days} 天 ${sign(st.lots)}${f0(Math.abs(st.lots))} 張`, '#dcfce7', '#15803d'),
          el('span', st.flat_days_since ? `　之後持平 ${st.flat_days_since} 天` : '　（含最新一天）', GRAY));
      } else l1.append(pill('近期無異動', '#f1f5f9', '#64748b'));
      last.append(l1);
      if (s.recent_changes && s.recent_changes.length) {   // 最近兩次實際持股變動：不論中間隔幾天，與上面「連續交易日」是兩件事
        const md = x => x.date.slice(5).replace('-', '/');
        const txt = s.recent_changes.map(x => `${md(x)} ${x.dir > 0 ? '加碼' : '減碼'} ${f0(Math.abs(x.lots))} 張`).join('、');
        const tag = { both_add: '（兩次均為加碼）', both_reduce: '（兩次均為減碼）', mixed: '（一加一減）', single: '（僅有一次變動）' }[s.recent_pattern] || '';
        last.append(el('div', `最近兩次持股變動：${txt}${tag}`, 'font-size:11px;color:#64748b'));
      }
      tr.append(last); tb.append(tr);
      const dr = el('tr'); dr.hidden = true; const dc = el('td', '', 'padding:10px 14px;background:#faf5ff;white-space:normal'); dc.colSpan = 9;
      const buys = s.trades.filter(t => t.delta_lots > 0).length;
      dc.append(el('div', `${s.name} 自 ${d.start_date} 起：加碼 ${buys} 次、減碼 ${s.trades.length - buys} 次；起算後淨增 ${sign(s.net_change_since_start_lots)}${f0(Math.abs(s.net_change_since_start_lots))} 張；` +
        `起算後每次加碼的加權均價 ${f1(s.avg_cost_of_adds_since_start || 0)}（含已賣出部分）；最近加碼 ${s.last_add || '—'}、最近減碼 ${s.last_reduce || '—'}`, GRAY + ';font-size:12px;margin-bottom:6px'));
      for (const n of (s.corp_action_notes || [])) dc.append(el('div', `${n.includes('待人工確認') ? '⚠️ ' : '✔ '}${n}`, (n.includes('待人工確認') ? 'color:#b45309' : 'color:#15803d') + ';font-size:12px;margin-bottom:4px'));
      for (const n of (s.cost_pending_reason || [])) dc.append(el('div', `⚠️ 待確認：${n}`, 'color:#b45309;font-weight:700;font-size:12px;margin-bottom:4px'));
      const sc = el('div', '', 'max-height:260px;overflow:auto;border:1px solid #e9d5ff;border-radius:10px;background:#fff'), t2 = el('table', '', 'width:100%;border-collapse:collapse'), h2 = el('tr');
      ['日期', '動作', '增減（張）', '當日收盤價', '持股（張）'].forEach((x, k) => h2.append(th(x, k === 0)));
      t2.append(h2);
      for (const x of [...s.trades].reverse()) {
        const r = el('tr'); r.append(td(x.date, '', true), td(x.delta_lots > 0 ? '加碼' : '減碼', tone(x.delta_lots)), td(sign(x.delta_lots) + f0(Math.abs(x.delta_lots)), tone(x.delta_lots)),
          td(x.close === null ? '—' : f1(x.close)), td(f0(x.lots_after))); t2.append(r);
      }
      sc.append(t2); dc.append(sc); dr.append(dc); tb.append(dr);
      tr.onclick = () => { dr.hidden = !dr.hidden; };
    });
    const note = el('div', '', 'padding:12px 16px;font-size:12px;color:#475569;line-height:1.7;background:#fffbeb;border-top:1px solid #fde68a');
    note.append(el('b', '怎麼看這份數字：', 'color:#92400e'));
    for (const line of [
      '① 成本是估算，不是投信公布的真實成交價。方法：每天持股股數增加，視為以當天收盤價買進並併入平均；股數減少則平均成本不變（移動平均法）。實際成交價與收盤價會有差異，差距大小無法從公開資料得知。',
      `② 可追溯起算日是 ${d.start_date}（投信官網最早有持股清單的日期），共 ${d.snapshots} 個交易日、已和證交所交易日曆逐日核對，沒有缺日。更早沒有資料。`,
      '③ 起算日當天已持有的部位，真實成本不明，這裡暫以當天收盤價代入，不是真實買進成本；「起始部位占比」是它占目前持股的上限，占比越小影響越小，0% 代表目前部位完全來自起算日之後的買進。',
      '④ 價格與張數都換算到「目前股數基準」（已處理國巨、緯穎、信驊、京元電等分割／配股），貿聯-KY、緯穎這類有配股的股票，張數可能出現小數；已用證交所、櫃買官方原始收盤價逐日對帳。未計入現金股利，也未扣手續費與證交稅。',
      '⑤ 配股／分割與買進分開計算：除權日期以證交所、櫃買「除權除息計算結果表」為準；配股哪天入帳、入帳幾股，用投信每日官方持股檔驗證（扣掉配股後剩下的買賣必須是整張），驗證不過就標「待確認」，不自行假設。官方表有「權」但查不到配股率、且基金股數未增加的（名稱旁 ⓘ），成本未套用配股，待人工確認。',
      '⑥ 「連續交易日加碼／減碼」只算實際連續的交易日，中間有持平日就中斷；「最近兩次持股變動」則是最近兩次實際有買賣的日期，不論中間隔幾天，兩者是不同的資訊。',
      `⑦ 資料來源：統一投信每日持股清單、證交所／櫃買收盤價；計算時間 ${d.generated_at}。僅描述數據，不是投資建議。點任一檔可展開每日加減碼明細。`]) note.append(el('div', line));
    box.append(note);
    return box;
  }

  let cached = null;
  async function inject() {
    const panel = document.getElementById('summary-panel');
    if (!panel || (typeof currentSummaryETF !== 'undefined' && currentSummaryETF !== '00981A') || panel.querySelector('#cost-section')) return;
    const anchor = [...panel.querySelectorAll('details')].find(x => x.textContent.includes('完整股票清單'));
    if (!anchor) return;
    try {
      if (!cached) {
        const get = async u => { const r = await fetch(`${u}?v=${Date.now()}`, { cache: 'no-store' }); if (!r.ok) throw new Error(u); return r.json(); };
        const [d, s] = await Promise.all([get('cost-00981A.json'), get('etf/00981A/status.json').catch(() => ({}))]);
        cached = { d, latest: s.latest_basis_date };
      }
      if (panel.querySelector('#cost-section') || !anchor.isConnected) return;
      anchor.before(build(cached.d, cached.latest));
    } catch (e) {
      console.error('成本表載入失敗', e);
      if (!panel.querySelector('#cost-section') && anchor.isConnected) {
        const box = el('div', '成本表暫時無法載入（資料檔讀取失敗），請稍後重新整理。', 'margin-bottom:14px;padding:16px;border-radius:14px;background:#fef3c7;color:#92400e;font-size:13px;font-weight:700');
        box.id = 'cost-section'; anchor.before(box);
      }
    }
  }
  window.addEventListener('DOMContentLoaded', () => {
    const panel = document.getElementById('summary-panel');
    if (panel) new MutationObserver(inject).observe(panel, { childList: true });
  });
})();
