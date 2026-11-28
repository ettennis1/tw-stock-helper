module.exports = async (req, res) => {
  const rawInput = (req.query.code || '').trim();
  if (!rawInput) {
    return res.status(400).json({ error: '請輸入台股代號或中文股名（例如 2330 或 台積電）' });
  }

  let code = rawInput.toUpperCase();
  let matchedName = null;

  try {
    // 如果輸入的不是 4~6 碼代號（例如輸入中文），先透過 Yahoo 搜尋轉成台股代號
    if (!/^[0-9A-Z]{4,6}$/.test(code)) {
      const searchUrl = `https://query1.finance.yahoo.com/v1/finance/search?q=${encodeURIComponent(rawInput)}&quotesCount=8&newsCount=0&lang=zh-Hant-TW&region=TW`;
      const sRes = await fetch(searchUrl, { headers: { 'User-Agent': 'Mozilla/5.0' } });
      if (sRes.ok) {
        const sData = await sRes.json();
        const twQuote = (sData.quotes || []).find(
          (q) => q.symbol && (q.symbol.endsWith('.TW') || q.symbol.endsWith('.TWO'))
        );
        if (twQuote) {
          code = twQuote.symbol.replace(/\.TWO?$/, '');
          matchedName = twQuote.shortname || twQuote.longname || null;
        }
      }
      if (!/^[0-9A-Z]{4,6}$/.test(code)) {
        return res.status(404).json({ error: `找不到「${rawInput}」對應的台股，請確認名稱或改輸入代號` });
      }
    }

    const fetchYahoo = async (suffix) => {
      const url = `https://query1.finance.yahoo.com/v8/finance/chart/${code}.${suffix}?range=1y&interval=1d`;
      const r = await fetch(url, { headers: { 'User-Agent': 'Mozilla/5.0' } });
      if (!r.ok) return null;
      const data = await r.json();
      const result = data?.chart?.result?.[0];
      if (!result || !result.indicators?.quote?.[0]?.close) return null;
      return result;
    };

    // 先查上市(.TW)，查不到自動查上櫃(.TWO)
    let result = await fetchYahoo('TW');
    if (!result) result = await fetchYahoo('TWO');
    if (!result) return res.status(404).json({ error: `找不到代號 ${code} 的資料` });

    const quote = result.indicators.quote[0];
    const closes = [];
    const highs = [];
    const lows = [];
    const vols = [];

    for (let i = 0; i < quote.close.length; i++) {
      if (quote.close[i] != null) {
        closes.push(quote.close[i]);
        highs.push(quote.high[i] ?? quote.close[i]);
        lows.push(quote.low[i] ?? quote.close[i]);
        vols.push(quote.volume[i] ?? 0);
      }
    }

    if (closes.length < 20) {
      return res.status(404).json({ error: '歷史資料不足，無法分析' });
    }

    const close = Number(closes[closes.length - 1].toFixed(2));
    const prevClose = Number(closes[closes.length - 2].toFixed(2));
    const changePct = Number((((close - prevClose) / prevClose) * 100).toFixed(2));

    const avg = (arr) => arr.reduce((a, b) => a + b, 0) / arr.length;
    const ma20 = Number(avg(closes.slice(-20)).toFixed(2));
    const ma60 = closes.length >= 60 ? Number(avg(closes.slice(-60)).toFixed(2)) : ma20;
    const biasMa20 = Number((((close - ma20) / ma20) * 100).toFixed(2));

    const volToday = vols[vols.length - 1];
    const volAvg5 = avg(vols.slice(-6, -1));
    const volRatio = volAvg5 > 0 ? Number((volToday / volAvg5).toFixed(2)) : 1.0;

    const low52 = Math.min(...lows);
    const high52 = Math.max(...highs);
    const pos52w = high52 > low52 ? Math.round(((close - low52) / (high52 - low52)) * 100) : 50;

    const trendOk = close > ma20 && close > ma60;
    const overheated = biasMa20 > 10 || pos52w >= 92;

    let status = 'red';
    let summary = `股價目前在均線之下（月線 ${ma20}、季線 ${ma60}），建議先觀望。`;
    if (trendOk && !overheated) {
      status = 'green';
      summary = `站穩月線(${ma20})與季線(${ma60})之上，且位階與乖離合理，趨勢偏多。`;
    } else if (trendOk && overheated) {
      status = 'yellow';
      summary = `趨勢偏多，但乖離率 ${biasMa20}% 或位階達 ${pos52w}% 偏高，建議等拉回再買。`;
    }

    res.status(200).json({
      code,
      name: matchedName || result.meta?.shortName || code,
      price: close,
      changePct,
      ma20,
      ma60,
      biasMa20,
      volRatio,
      pos52w,
      status,
      summary,
    });
  } catch (e) {
    res.status(500).json({ error: '查詢發生錯誤，請稍後再試' });
  }
};
