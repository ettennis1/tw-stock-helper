import json
import os
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
import requests
import yfinance as yf

HEADERS = {"User-Agent": "Mozilla/5.0"}

# ⭐ 你的固定追蹤名單（每天一定會抓，就算大戶沒買也不會消失）
MY_WATCHLIST = {
    "0050": "元大台灣50",
    "00878": "國泰永續高股息",
    "6285": "啟碁",
}

FALLBACK_STOCKS = [
    ("2330", "台積電", 0), ("2317", "鴻海", 0), ("2454", "聯發科", 0),
    ("2382", "廣達", 0), ("2308", "台達電", 0), ("2603", "長榮", 0),
    ("2881", "富邦金", 0), ("3231", "緯創", 0), ("2357", "華碩", 0),
]

def get_twse_fundamentals():
    fund_map = {}
    try:
        res = requests.get("https://openapi.twse.com.tw/v1/exchangeReport/BWIBBU_ALL", headers=HEADERS, timeout=15)
        for row in res.json():
            code = row.get("Code", "").strip()
            pe = row.get("PEratio", "")
            dy = row.get("DividendYield", "")
            fund_map[code] = {
                "pe": round(float(pe), 1) if pe and pe != "-" else None,
                "yield": round(float(dy), 2) if dy and dy != "-" else None,
            }
    except Exception as e:
        print(f"抓基本面失敗: {e}")
    return fund_map

def get_institutional_data(limit=25):
    """回傳 (買超前25名清單, 全市場法人買賣超對照表)"""
    inst_map = {}
    try:
        url = "https://www.twse.com.tw/rwd/zh/fund/T86?response=json&selectType=ALLBUT0999"
        res = requests.get(url, headers=HEADERS, timeout=15).json()
        if res.get("stat") != "OK" or not res.get("data"):
            raise ValueError("證交所無回傳資料")
        candidates = []
        for row in res["data"]:
            code = row[0].strip()
            name = row[1].strip()
            net_shares = int(row[-1].replace(",", ""))
            net_lots = round(net_shares / 1000)
            inst_map[code] = net_lots
            # 海選只看 4 碼普通股，排除 00 開頭 ETF
            if len(code) == 4 and code.isdigit() and not code.startswith("00") and net_lots > 0:
                candidates.append((code, name, net_lots))
        candidates.sort(key=lambda x: x[2], reverse=True)
        if candidates:
            return candidates[:limit], inst_map
    except Exception as e:
        print(f"抓三大法人失敗，改用備用清單: {e}")
    return FALLBACK_STOCKS, inst_map

def get_news_headlines(name):
    try:
        q = urllib.parse.quote(f"{name} 台股")
        url = f"https://news.google.com/rss/search?q={q}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"
        res = requests.get(url, headers=HEADERS, timeout=10)
        root = ET.fromstring(res.content)
        return [item.find("title").text for item in root.findall(".//item")[:3]]
    except Exception:
        return []

def call_gemini_analysis(stocks_for_ai):
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    prompt = (
        "你是專業台股分析師，請根據以下個股數據與新聞標題，"
        "用繁體中文回傳「純 JSON」（不要加 markdown 標記），格式如下：\n"
        '{"hotThemes": ["題材1", "題材2", "題材3"], '
        '"stocks": {"股票代號": {"theme": "所屬題材(2-5字)", "sentiment": "利多/中性/利空", "aiNote": "用1-2句白話總結新聞重點與操作提醒"}}}\n\n'
        f"資料：{json.dumps(stocks_for_ai, ensure_ascii=False)}"
    )
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json"}
        }
        res = requests.post(url, json=payload, timeout=45).json()
        return json.loads(res["candidates"][0]["content"]["parts"][0]["text"])
    except Exception as e:
        print(f"Gemini 分析失敗: {e}")
        return None

def analyze_stocks():
    fund_map = get_twse_fundamentals()
    top_list, inst_map = get_institutional_data(25)

    # 合併「固定自選股」與「法人買超前25名」，避免重複
    target_map = {}
    for code, name in MY_WATCHLIST.items():
        target_map[code] = (code, name, inst_map.get(code, 0), True)
    for code, name, lots in top_list:
        if code not in target_map:
            target_map[code] = (code, name, lots, False)

    results = []
    ai_input = []

    for code, name, inst_lots, is_watch in target_map.values():
        try:
            stock = yf.Ticker(f"{code}.TW")
            hist = stock.history(period="1y").dropna(subset=["Close"])
            if len(hist) < 20:
                stock = yf.Ticker(f"{code}.TWO")
                hist = stock.history(period="1y").dropna(subset=["Close"])
            if len(hist) < 20:
                continue

            close = round(float(hist["Close"].iloc[-1]), 2)
            prev_close = round(float(hist["Close"].iloc[-2]), 2)
            change_pct = round((close - prev_close) / prev_close * 100, 2)

            ma20 = round(float(hist["Close"].rolling(20).mean().iloc[-1]), 2)
            ma60 = round(float(hist["Close"].rolling(60).mean().iloc[-1]), 2) if len(hist) >= 60 else ma20
            bias_ma20 = round((close - ma20) / ma20 * 100, 2)

            vol_today = float(hist["Volume"].iloc[-1])
            vol_avg5 = float(hist["Volume"].tail(6).iloc[:-1].mean())
            vol_ratio = round(vol_today / vol_avg5, 2) if vol_avg5 > 0 else 1.0

            low_52w = float(hist["Low"].min())
            high_52w = float(hist["High"].max())
            pos_52w = round((close - low_52w) / (high_52w - low_52w) * 100) if high_52w > low_52w else 50

            trend_ok = close > ma20 and close > ma60
            overheated = bias_ma20 > 10 or pos_52w >= 92

            if trend_ok and not overheated:
                status = "green"
                default_note = f"站穩月線({ma20})與季線({ma60})且位階合理，趨勢偏多。"
            elif trend_ok and overheated:
                status = "yellow"
                default_note = f"趨勢偏多，但乖離率 {bias_ma20}% 或位階偏高（{pos_52w}%），建議等拉回再買。"
            else:
                status = "red"
                default_note = f"股價目前在均線之下（月線 {ma20}），建議保守觀望。"

            headlines = get_news_headlines(name)
            f_info = fund_map.get(code, {})

            results.append({
                "code": code,
                "name": name,
                "isWatchlist": is_watch,
                "price": close,
                "changePct": change_pct,
                "instLots": inst_lots,
                "pe": f_info.get("pe"),
                "yield": f_info.get("yield"),
                "ma20": ma20,
                "ma60": ma60,
                "biasMa20": bias_ma20,
                "volRatio": vol_ratio,
                "pos52w": pos_52w,
                "status": status,
                "theme": "我的持股" if is_watch else "法人精選",
                "sentiment": "中性",
                "summary": default_note,
            })

            ai_input.append({
                "code": code, "name": name, "instLots": inst_lots,
                "changePct": change_pct, "headlines": headlines
            })
        except Exception as e:
            print(f"處理 {code} 失敗: {e}")

    hot_themes = ["法人買超精選"]
    ai_res = call_gemini_analysis(ai_input)
    if ai_res:
        hot_themes = ai_res.get("hotThemes", hot_themes)
        ai_stocks = ai_res.get("stocks", {})
        for s in results:
            info = ai_stocks.get(s["code"])
            if info:
                s["theme"] = info.get("theme", s["theme"])
                s["sentiment"] = info.get("sentiment", "中性")
                s["summary"] = info.get("aiNote", s["summary"])

    # 排序：我的自選股排最前面，其次依綠燈與法人買超排序
    order = {"green": 0, "yellow": 1, "red": 2}
    results.sort(key=lambda x: (0 if x["isWatchlist"] else 1, order[x["status"]], -x["instLots"]))

    os.makedirs("public", exist_ok=True)
    tw_time = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    output = {
        "updatedAt": tw_time,
        "hotThemes": hot_themes,
        "stocks": results,
    }
    with open("public/stocks.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"完成更新！共 {len(results)} 檔")

if __name__ == "__main__":
    analyze_stocks()
