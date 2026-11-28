import json
import os
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
import requests
import yfinance as yf

HEADERS = {"User-Agent": "Mozilla/5.0"}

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

def get_market_status():
    """抓取台股加權指數（大盤紅綠燈）"""
    try:
        hist = yf.Ticker("^TWII").history(period="6mo").dropna(subset=["Close"])
        if len(hist) < 60:
            return None
        close = round(float(hist["Close"].iloc[-1]), 1)
        prev = round(float(hist["Close"].iloc[-2]), 1)
        change = round(close - prev, 1)
        change_pct = round(change / prev * 100, 2)
        ma20 = round(float(hist["Close"].rolling(20).mean().iloc[-1]), 1)
        ma60 = round(float(hist["Close"].rolling(60).mean().iloc[-1]), 1)

        if close > ma20 and close > ma60:
            status, label = "green", "🟢 順風可操作（大盤站穩月/季線）"
        elif close > ma20 or close > ma60:
            status, label = "yellow", "🟡 震盪整理（大盤在月季線之間）"
        else:
            status, label = "red", "🔴 逆風保守（大盤跌破月/季線）"

        return {
            "price": close, "change": change, "changePct": change_pct,
            "ma20": ma20, "ma60": ma60, "status": status, "label": label
        }
    except Exception as e:
        print(f"抓大盤失敗: {e}")
        return None

def get_twse_fundamentals():
    fund_map = {}
    try:
        res = requests.get("https://openapi.twse.com.tw/v1/exchangeReport/BWIBBU_ALL", headers=HEADERS, timeout=15)
        for row in res.json():
            code = row.get("Code", "").strip()
            pe, dy = row.get("PEratio", ""), row.get("DividendYield", "")
            fund_map[code] = {
                "pe": round(float(pe), 1) if pe and pe != "-" else None,
                "yield": round(float(dy), 2) if dy and dy != "-" else None,
            }
    except Exception as e:
        print(f"抓基本面失敗: {e}")
    return fund_map

def get_institutional_data(limit=25):
    inst_map = {}
    try:
        url = "https://www.twse.com.tw/rwd/zh/fund/T86?response=json&selectType=ALLBUT0999"
        res = requests.get(url, headers=HEADERS, timeout=15).json()
        if res.get("stat") != "OK" or not res.get("data"):
            raise ValueError("證交所無回傳資料")
        candidates = []
        for row in res["data"]:
            code, name = row[0].strip(), row[1].strip()
            net_lots = round(int(row[-1].replace(",", "")) / 1000)
            inst_map[code] = net_lots
            if len(code) == 4 and code.isdigit() and not code.startswith("00") and net_lots > 0:
                candidates.append((code, name, net_lots))
        candidates.sort(key=lambda x: x[2], reverse=True)
        if candidates:
            return candidates[:limit], inst_map
    except Exception as e:
        print(f"抓三大法人失敗: {e}")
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
    market = get_market_status()
    fund_map = get_twse_fundamentals()
    top_list, inst_map = get_institutional_data(25)

    target_map = {}
    for code, name in MY_WATCHLIST.items():
        target_map[code] = (code, name, inst_map.get(code, 0), True)
    for code, name, lots in top_list:
        if code not in target_map:
            target_map[code] = (code, name, lots, False)

    results, ai_input = [], []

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

            ma20 = round(
