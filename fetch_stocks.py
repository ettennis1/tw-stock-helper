import json
import os
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
import requests
import yfinance as yf

HEADERS = {"User-Agent": "Mozilla/5.0"}

# 備用熱門清單（萬一證交所 API 暫時維護時自動接手）
FALLBACK_STOCKS = [
    ("2330", "台積電", 0), ("2317", "鴻海", 0), ("2454", "聯發科", 0),
    ("2382", "廣達", 0), ("2308", "台達電", 0), ("2603", "長榮", 0),
    ("2881", "富邦金", 0), ("2882", "國泰金", 0), ("3231", "緯創", 0),
    ("2357", "華碩", 0), ("2303", "聯電", 0), ("2609", "陽明", 0),
    ("2615", "萬海", 0), ("2376", "技嘉", 0), ("2327", "國巨", 0),
]

def get_twse_fundamentals():
    """抓取全市場本益比與殖利率"""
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

def get_top_institutional_stocks(limit=25):
    """從證交所抓取三大法人買超前 25 名上市個股"""
    try:
        url = "https://www.twse.com.tw/rwd/zh/fund/T86?response=json&selectType=ALLBUT0999"
        res = requests.get(url, headers=HEADERS, timeout=15).json()
        if res.get("stat") != "OK" or not res.get("data"):
            raise ValueError("證交所無回傳資料")
        candidates = []
        for row in res["data"]:
            code = row[0].strip()
            name = row[1].strip()
            # 只看 4 碼普通股，排除 00 開頭的 ETF
            if len(code) != 4 or not code.isdigit() or code.startswith("00"):
                continue
            net_shares = int(row[-1].replace(",", ""))
            net_lots = round(net_shares / 1000)  # 換算成張數
            if net_lots > 0:
                candidates.append((code, name, net_lots))
        candidates.sort(key=lambda x: x[2], reverse=True)
        if candidates:
            return candidates[:limit]
    except Exception as e:
        print(f"抓三大法人失敗，改用備用清單: {e}")
    return FALLBACK_STOCKS

def get_news_headlines(name):
    """透過 Google News RSS 抓取個股最新 3 則新聞標題"""
    try:
        q = urllib.parse.quote(f"{name} 台股")
        url = f"https://news.google.com/rss/search?q={q}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"
        res = requests.get(url, headers=HEADERS, timeout=10)
        root = ET.fromstring(res.content)
        titles = [item.find("title").text for item in root.findall(".//item")[:3]]
        return titles
    except Exception:
        return []

def call_gemini_analysis(stocks_for_ai):
    """一次呼叫免費 Gemini API，產出今日熱門題材與每檔個股摘要"""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None

    prompt = (
        "你是專業台股分析師，請根據以下今日法人買超個股的數據與新聞標題，"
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
        text = res["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text)
    except Exception as e:
        print(f"Gemini 分析失敗: {e}")
        return None

def analyze_stocks():
    fund_map = get_twse_fundamentals()
    top_list = get_top_institutional_stocks(25)

    results = []
    ai_input = []

    for code, name, inst_lots in top_list:
        try:
            stock = yf.Ticker(f"{code}.TW")
            hist = stock.history(period="1y").dropna(subset=["Close"])
            if len(hist) < 60:
                continue

            close = round(float(hist["Close"].iloc[-1]), 2)
            prev_close = round(float(hist["Close"].iloc[-2]), 2)
            change_pct = round((close - prev_close) / prev_close * 100, 2)

            ma20 = round(float(hist["Close"].rolling(20).mean().iloc[-1]), 2)
            ma60 = round(float(hist["Close"].rolling(60).mean().iloc[-1]), 2)
            bias_ma20 = round((close - ma20) / ma20 * 100, 2)

            # 爆量倍數（今日成交量 / 近5日均量）
            vol_today = float(hist["Volume"].iloc[-1])
            vol_avg5 = float(hist["Volume"].tail(6).iloc[:-1].mean())
            vol_ratio = round(vol_today / vol_avg5, 2) if vol_avg5 > 0 else 1.0

            # 近一年股價位階（0% = 一年最低，100% = 一年最高）
            low_52w = float(hist["Low"].min())
            high_52w = float(hist["High"].max())
            pos_52w = round((close - low_52w) / (high_52w - low_52w) * 100) if high_52w > low_52w else 50

            # 燈號判斷
            trend_ok = close > ma20 and close > ma60
            overheated = bias_ma20 > 10 or pos_52w >= 92

            if trend_ok and not overheated:
                status = "green"
                default_note = f"法人買超 {inst_lots} 張，站穩月/季線且位階合理，趨勢偏多。"
            elif trend_ok and overheated:
                status = "yellow"
                default_note = f"趨勢偏多，但乖離率 {bias_ma20}% 或位階偏高（{pos_52w}%），建議等拉回再買。"
            else:
                status = "red"
                default_note = "雖有法人承接，但股價尚未站穩月/季線支撐，建議先觀望。"

            headlines = get_news_headlines(name)
            f_info = fund_map.get(code, {})

            results.append({
                "code": code,
                "name": name,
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
                "theme": "法人精選",
                "sentiment": "中性",
                "summary": default_note,
            })

            ai_input.append({
                "code": code, "name": name, "instLots": inst_lots,
                "changePct": change_pct, "headlines": headlines
            })
        except Exception as e:
            print(f"處理 {code} 失敗: {e}")

    # 呼叫 Gemini 補上熱門題材與新聞白話摘要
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

    # 排序：綠燈優先，其次依法人買超張數排序
    order = {"green": 0, "yellow": 1, "red": 2}
    results.sort(key=lambda x: (order[x["status"]], -x["instLots"]))

    os.makedirs("public", exist_ok=True)
    tw_time = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    output = {
        "updatedAt": tw_time,
        "hotThemes": hot_themes,
        "stocks": results,
    }
    with open("public/stocks.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"完成海選！共更新 {len(results)} 檔股票")

if __name__ == "__main__":
    analyze_stocks()
