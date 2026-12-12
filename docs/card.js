// 把日報 JSON 的訊號與點位插到大盤分析最上方。全部用 textContent，不吃 HTML。
(async () => {
  const d = await (await fetch('daily.json')).json();
  const el = (tag, text, css) => { const e = document.createElement(tag); if (text) e.textContent = text; if (css) e.style.cssText = css; return e; };
  const card = el('div', '', 'background:#fff;border:2px dashed #2563eb;border-radius:16px;padding:20px;margin-bottom:20px;color:#1e293b');
  const hit = d.signals.filter(s => s.hit === true).length;
  card.append(el('div', `盤後訊號 ${d.date}：${d.signals.length} 條觸發 ${hit} 條`, 'font-weight:900;font-size:17px;margin-bottom:10px'));
  for (const s of d.signals) {
    const row = el('div', '', 'padding:8px 0;border-top:1px solid #e2e8f0;font-size:13px');
    const mark = s.hit === true ? '⚠️ 觸發' : s.hit === false ? '未觸發' : '無法判定';
    row.append(el('b', `${mark}｜${s.name}`, s.hit ? 'color:#c2410c' : 'color:#64748b'), el('div', s.why, 'color:#475569;margin-top:2px'));
    card.append(row);
  }
  card.append(el('div', '觀察點位', 'font-weight:800;margin-top:12px'));
  for (const [k, v] of Object.entries(d.levels)) card.append(el('div', `${k}：${v.toLocaleString()}`, 'font-size:13px'));
  if (d.us && d.us.dxy !== undefined) {  // 美國指標：只列示。台股紅漲綠跌，這裡沿用同色
    const c = v => (v > 0 ? 'color:#dc2626' : v < 0 ? 'color:#16a34a' : 'color:#64748b');
    card.append(el('div', `美國指標（${d.us.sox_date.slice(4, 6)}/${d.us.sox_date.slice(6)} 收盤）`, 'font-weight:800;margin-top:12px'));
    for (const [name, text, v] of [
      ['美元指數', `${d.us.dxy.toFixed(2)}（${d.us.dxy_pct >= 0 ? '+' : ''}${d.us.dxy_pct.toFixed(2)}%）`, d.us.dxy_pct],
      ['美債10年殖利率', `${d.us.us10y.toFixed(3)}%（${d.us.us10y_bp >= 0 ? '+' : ''}${d.us.us10y_bp.toFixed(1)} bp）`, d.us.us10y_bp],
      ['VIX 恐慌指數', `${d.us.vix.toFixed(2)}（${d.us.vix_chg >= 0 ? '+' : ''}${d.us.vix_chg.toFixed(2)}）`, d.us.vix_chg],
      ['費半', `${d.us.sox >= 0 ? '+' : ''}${d.us.sox.toFixed(2)}%`, d.us.sox],
    ]) {
      const row = el('div', `${name}：`, 'font-size:13px');
      row.append(el('span', text, c(v) + ';font-weight:700'));
      card.append(row);
    }
  }
  card.append(el('div', `公股來源：${d.gov.source}。規則門檻為暫定值，僅描述數據型態，不是投資建議。`, 'font-size:11px;color:#94a3b8;margin-top:8px'));
  // 白話重點（只適用 20261207，手寫內容）
  const plain = el('div', '', 'background:#fff;border:2px dashed #2563eb;border-radius:16px;padding:20px;margin-bottom:20px;color:#1e293b;line-height:1.8;font-size:14px');
  if (d.date === '20261207') {
    plain.append(el('div', '白話重點 12/07（週一）', 'font-weight:900;font-size:17px'));
    plain.append(el('div', '轉弱確認，收在最低點。上週說車子往下滑、要看煞不煞得住，週一沒煞住，一路滑到底。', 'font-weight:700;margin:6px 0'));
    for (const [title, lines] of [
      ['發生什麼', ['收 38,886，跌 2,077 點（-5.07%），兩天共跌 3,157 點', '開盤就是最高、收盤就是最低，整天沒有像樣的反彈', '上漲 85 家、下跌 966 家；櫃買跌 5.59%，跌得更重', '成交 6,914 億，比週五少，跌停股多也會讓量變少，不能當成賣壓減輕']],
      ['上週設的關卡', ['40,884 → 跌破', '40,585（月線）→ 跌破', '40,000 → 跌破']],
      ['誰在賣', ['外資賣 107 億、投信賣 67 億、自營商賣 32 億，三方一起賣', '投信週五還在買，今天轉賣', '融資減 93 億，散戶也在退場']],
      ['奇怪的地方：錢沒有跟著跑', ['外資賣超從週五 412 億縮小到 107 億', '外資期貨空單減少 6,608 口，剩 96,978 口', '台幣反而升 2.6 分，收 32.955', '價格大跌、資金面卻沒變差，比較像恐慌賣壓，不像外資整批撤退；但只有一天，還不能下定論']],
      ['週二看哪裡', ['跌破 38,886（今天最低）：再往下看 38,000', '站回 40,457（今天開盤）：今天的賣壓才算化解', '今晚美股還在交易，明早先看費半和台積電 ADR']],
      ['資料提醒', ['下方報告寫下跌 9,864 家、上漲 1,247 家，證交所上市股票是下跌 966、上漲 85，差約十倍，可能把權證等也算進去', '下方報告提到的輝達財報延遲等新聞原因，我還沒查證']],
    ]) {
      plain.append(el('div', title, 'font-weight:800;margin-top:8px'));
      for (const t of lines) plain.append(el('div', `・${t}`));
    }
    plain.append(el('div', '外資投資台股，賺得到比美債高的利率嗎？', 'font-weight:900;font-size:16px;margin-top:16px;border-top:1px solid #e2e8f0;padding-top:12px'));
    plain.append(el('div', '可能賺更多，但不保證；單靠股利大多達不到。', 'font-weight:700'));
    for (const [title, lines] of [
      ['美債：約 5.02%（Yahoo，12/4）', ['美元計價，持有到期、美國政府不違約，就拿得到', '沒有匯率風險（對拿美元的人來說）']],
      ['台股股利（證交所 12/4 資料）', ['台積電殖利率 0.97%、聯發科 1.39%', '上市股票中間值 2.87%', '超過 5.02% 的有 280 檔，約四分之一', '殖利率是用過去股利算的，以後不一定一樣；外資實拿還要扣股利稅']],
      ['台股靠什麼吸引外資', ['主要是股價上漲。上週大盤漲約 4%，一週就接近美債快一年的利息', '跌起來也一樣快，週五跌 2.57%、週一再跌 5.07%']],
      ['台幣再加一層', ['台幣升值：多賺匯差', '台幣貶值：股票賺的會被吃掉一部分']],
    ]) {
      plain.append(el('div', title, 'font-weight:800;margin-top:8px'));
      for (const t of lines) plain.append(el('div', `・${t}`));
    }
    plain.append(el('div', '簡單說：美債像定存，穩穩領；台股像做生意，可能賺很多，也可能賠本。利率越高，外資越挑剔，賺頭不夠大就不想冒險。', 'font-weight:700;margin-top:8px'));
    plain.append(el('div', '依目前資料的判讀，不是保證，也不是投資建議。', 'font-size:11px;color:#94a3b8;margin-top:8px'));
  }
  // 重點上色：台股紅漲綠跌，黃底＝結論與關鍵價位，藍＝利率
  const GREEN = 'color:#15803d;font-weight:800', RED = 'color:#dc2626;font-weight:800';
  const MARK = 'background:#fde047;font-weight:800;padding:0 4px;border-radius:4px', BLUE = 'color:#1d4ed8;font-weight:800';
  const rules = [
    [/轉弱確認|可能賺更多，但不保證|38,886（今天最低）|40,457（今天開盤）|跌破$/, MARK],
    [/跌 2,077 點（-5\.07%）|兩天共跌 3,157 點|下跌 966 家|櫃買跌 5\.59%|外資賣 107 億|投信賣 67 億|自營商賣 32 億|融資減 93 億|再往下看 38,000|週一再跌 5\.07%|週五跌 2\.57%/, GREEN],
    [/上漲 85 家|上週大盤漲約 4%|今天的賣壓才算化解|台幣反而升 2\.6 分/, RED],
    [/5\.02%|2\.87%|0\.97%|1\.39%/, BLUE],
  ];
  const all = new RegExp(rules.map(r => `(${r[0].source})`).join('|'), 'g');
  for (const line of plain.children) {
    const text = line.textContent, parts = [];
    let last = 0;
    for (const m of text.matchAll(all)) {
      parts.push(text.slice(last, m.index), el('span', m[0], rules[m.slice(1).findIndex(Boolean)][1]));
      last = m.index + m[0].length;
    }
    if (parts.length) line.replaceChildren(...parts, text.slice(last));
    if (['發生什麼', '上週設的關卡', '誰在賣', '週二看哪裡', '資料提醒', '台幣再加一層', '台股靠什麼吸引外資'].includes(text) || /^(奇怪的地方|美債：|台股股利（)/.test(text))
      line.style.cssText += ';border-left:5px solid #2563eb;padding-left:10px;color:#1e3a8a';
  }
  const panel = document.getElementById('market-panel');
  const put = () => { if (!panel.contains(card)) panel.prepend(...(plain.children.length ? [plain] : []), card); };  // 當天沒有白話重點就不顯示空框
  new MutationObserver(put).observe(panel, { childList: true }); put();
})();
