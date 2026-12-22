// 加權指數「下一個支撐」：現價下方、至少兩種不同線索（近期低點／均線／整千點關卡）在 0.6% 內重疊、且至少低於現價 0.5% 的最近價位。
// 只描述歷史價位，不是預測。純函式，無 DOM，可用 node 測試。ohlcv 每列：[日期, 開, 高, 低, 收, 量]。
(function (root) {
  function nextSupport(ohlcv) {
    if (!Array.isArray(ohlcv) || ohlcv.length < 20) return null;
    const rows = ohlcv.filter(r => Array.isArray(r) && [3, 4].every(k => typeof r[k] === 'number' && isFinite(r[k])));
    if (rows.length < 20) return null;
    const last = rows[rows.length - 1][4];
    const md = d => String(d).slice(5).replace('-', '/');
    const ev = [];   // 線索：{level, kind, text}
    const lows = rows.slice(-60);
    // 近 10 個交易日的低點（含今天）
    rows.slice(-10).forEach(r => { if (r[3] < last) ev.push({ level: r[3], kind: '前低', text: `${md(r[0])} 低點` }); });
    // 60 日內的波段低點：前後各 3 個交易日內最低（最近 3 天只看左邊）
    for (let i = 3; i < lows.length; i++) {
      const left = Math.min(...lows.slice(i - 3, i).map(r => r[3]));
      const right = i + 3 < lows.length ? Math.min(...lows.slice(i + 1, i + 4).map(r => r[3])) : Infinity;
      if (lows[i][3] <= left && lows[i][3] <= right && lows[i][3] < last) ev.push({ level: lows[i][3], kind: '前低', text: `${md(lows[i][0])} 波段低點` });
    }
    // 均線（在現價下方才算支撐）
    [10, 20, 60].forEach(n => {
      if (rows.length < n) return;
      const ma = rows.slice(-n).reduce((a, r) => a + r[4], 0) / n;
      if (ma < last) ev.push({ level: ma, kind: '均線', text: `${n} 日線` });
    });
    // 整千點關卡：現價下方最近 3 個
    for (let k = Math.floor(last / 1000) * 1000, c = 0; c < 3 && k > 0; k -= 1000, c++) if (k < last) ev.push({ level: k, kind: '整數關卡', text: `${k.toLocaleString('en-US')} 整數關卡` });
    ev.sort((a, b) => b.level - a.level);
    const pack = (anchor, weak) => {
      const group = ev.filter(e => e.level <= anchor.level && e.level >= anchor.level * 0.994);
      return { level: anchor.level, weak, last, kinds: [...new Set(group.map(e => e.kind))], basis: group.map(e => ({ kind: e.kind, level: e.level, text: e.text })) };
    };
    for (const a of ev) {
      if (a.level > last * 0.995) continue;   // 太貼近現價（不到 0.5%）不算「下一個」支撐
      const group = ev.filter(e => e.level <= a.level && e.level >= a.level * 0.994);
      if (new Set(group.map(e => e.kind)).size >= 2) return pack(a, false);
    }
    const fb = ev.find(e => e.kind === '前低' && e.level <= last * 0.995);   // 找不到兩種線索重疊：退而求其次，用最近的前低，並標示「較弱」
    return fb ? pack(fb, true) : null;
  }
  root.nextSupport = nextSupport;
  if (typeof module !== 'undefined') module.exports = { nextSupport };
})(typeof window !== 'undefined' ? window : globalThis);
