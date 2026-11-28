import json
import os
import time
import urllib.parse
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timedelta, timezone
import requests
import yfinance as yf

HEADERS = {"User-Agent": "Mozilla/5.0"}

MY_WATCHLIST = {
    "0050": "元大台灣50",
    "00878": "國泰永續高股息",
    "6285": "啟碁",
}

INDUSTRY_CODE_MAP = {
    "01": "水泥工業", "02": "食品工業", "03": "塑膠工業", "04": "紡織纖維",
    "05": "電機機械", "06": "電器電纜", "08": "玻璃陶瓷", "09": "造紙工業",
    "10": "鋼鐵工業", "11": "橡膠工業", "12": "汽車工業", "14": "建材營造",
    "15": "航運業", "16": "觀光餐旅", "17": "金融保險", "18": "貿易百貨",
    "20": "其他", "21": "化學工業", "22": "生技醫療", "23": "油電燃氣",
    "24": "半導體業", "25": "電腦週邊", "26": "光電業", "27": "通信網路",
    "28": "電子零組件", "29": "電子通路", "30": "資訊服務", "31": "其他電子",
    "32": "文化創意", "33": "農業科技", "34": "電子商務", "35": "綠能環保",
    "36": "數位雲端", "37": "運動休閒", "38": "居家生活",
}

FALLBACK_STOCKS = [
    ("2330", "台積電", 0, 0, 0), ("2317", "鴻海", 0, 0, 0), ("2454", "聯發科", 0, 0, 0),
    ("2382", "廣達", 0, 0, 0), ("2308", "台達電", 0, 0, 0), ("2603", "長榮", 0, 0, 0),
    ("2881", "富邦金", 0, 0, 0), ("3231", "緯創", 0, 0, 0), ("2357", "華碩", 0, 0, 0),
]

def get_twse_industries():
    """從證交所開放資料抓取官方產業分類（免金鑰、不會塞車）"""
    ind_map = {}
    try:
        res = requests.get("https://openapi.twse.com.tw/v1/opendata/t187ap03_L", headers=HEADERS, timeout=15)
        for row in res.json():
            code = row.get("公司代號", "").strip()
            ind_code = row.get("產業別", "").strip()
            if code and ind_code in INDUSTRY_CODE_MAP:
                ind_map[code] = INDUSTRY_CODE_MAP[ind_code]
    except Exception as e:
        print(f"抓產業分類失敗: {e}")
    return ind_map

def get_market_status():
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

def get_5day_institutional_data(limit=25):
    tw_now = datetime.now(timezone(timedelta(hours=8)))
    daily_maps, name_map = [], {}

    for offset in range(15):
        if len(daily_maps) >= 5:
            break
        d_str = (tw_now - timedelta(days=offset)).strftime("%Y%m%d")
        try:
            url = f"https://www.twse.com.tw/rwd/zh/fund/T86?date={d_str}&selectType=ALLBUT0999&response=json"
            res = requests.get(url, headers=HEADERS, timeout=15).json()
            if res.get("stat") == "OK" and res.get("data"):
                day_dict = {}
                for row in res["data"]:
                    code, name = row[0].strip(), row[1].strip()
                    lots = round(int(row[-1].replace(",", "")) / 1000)
                    day_dict[code] = lots
                    if code not in name_map:
                        name_map[code] = name
                daily_maps.append(day_dict)
                print(f"成功取得 {d_str} 法人資料")
            time.sleep(0.5)
        except Exception as e:
            print(f"抓取 {d_str} 失敗: {e}")

    if not daily_maps:
        return FALLBACK_STOCKS, {}

    stats_map, candidates = {}, []
    for code in set().union(*[d.keys() for d in daily_maps]):
        seq = [d.get(code, 0) for d in daily_maps]
        today_lots, sum_5d = seq[0], sum(seq)
        streak = 0
        if today_lots > 0:
            for v in seq:
                if v > 0:
                    streak += 1
                else:
                    break
        elif today_lots < 0:
            for v in seq:
                if v < 0:
                    streak -= 1
                else:
                    break
        stats_map[code] = (today_lots, sum_5d, streak)
        if len(code) == 4 and code.isdigit() and not code.startswith("00") and sum_5d > 0:
            candidates.append((code, name_map.get(code, code), today_lots, sum_5d, streak))

    candidates.sort(key=lambda x: (1 if x[4] >= 3 else 0, x[3]), reverse=True)
    return candidates[:limit], stats_map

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
        "你是專業台股分析師，請根據以下個股的近5日法人連買天數與新聞標題，"
        "用繁體中文回傳「純 JSON」（不要加 markdown 標記），格式如下：\n"
        '{"hotThemes": ["題材1", "題材2", "題材3"], '
        '"stocks": {"股票代號": {"theme": "所屬題材(2-5字)", "sentiment": "利多/中性/利空", "aiNote": "用1-2句白話總結新聞重點與操作提醒"}}}\n\n'
        f"資料：{json.dumps(stocks_for_ai, ensure_ascii=False)}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"}
    }
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent?key={api_key}"
    for attempt in range(1, 3):
        try:
            res = requests.post(url, json=payload, timeout=120).json()
            if "candidates" in res:
                print(f"Gemini 分析成功！（第 {attempt} 次）")
                return json.loads(res["candidates"][0]["content"]["parts"][0]["text"])
            print(f"Gemini 第 {attempt} 次錯誤: {res.get('error', res)}")
        except Exception as e:
            print(f"Gemini 第 {attempt} 次例外: {e}")
        if attempt < 2:
            time.sleep(8)
    return None

def analyze_stocks():
    market = get_market_status()
    fund_map = get_twse_fundamentals()
    ind_map = get_twse_industries()
    top_list, stats_map = get_5day_institutional_data(25)

    target_map = {}
    for code, name in MY_WATCHLIST.items():
        today_lots, sum_5d, streak = stats_map.get(code, (0, 0, 0))
        target_map[code] = (code, name, today_lots, sum_5d, streak, True)
    for code, name, today_lots, sum_5d, streak in top_list:
        if code not in target_map:
            target_map[code] = (code, name, today_lots, sum_5d, streak, False)

    results, ai_input = [], []

    for code, name, inst_lots, sum_5d, streak, is_watch in target_map.values():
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

            low_52w, high_52w = float(hist["Low"].min()), float(hist["High"].max())
            pos_52w = round((close - low_52w) / (high_52w - low_52w) * 100) if high_52w > low_52w else 50
            history_3m = [round(float(x), 2) for x in hist["Close"].tail(60)]

            trend_ok = close > ma20 and close > ma60
            overheated = bias_ma20 > 10 or pos_52w >= 92

            if streak >= 3:
                streak_text = f"🔥 法人連買 {streak} 天（5日共 +{sum_5d:,} 張）。"
            elif streak > 0:
                streak_text = f"法人連買 {streak} 天（5日共 {sum_5d:+,} 張）。"
            elif streak <= -2:
                streak_text = f"⚠️ 法人連賣 {abs(streak)} 天（5日共 {sum_5d:,} 張）。"
            else:
                streak_text = f"近 5 日法人累計 {sum_5d:+,} 張。"

            if trend_ok and not overheated:
                status = "green"
                default_note = f"{streak_text}站穩月線({ma20})與季線({ma60})且位階合理，趨勢偏多。"
            elif trend_ok and overheated:
                status = "yellow"
                default_note = f"{streak_text}趨勢偏多，但乖離率 {bias_ma20}% 或位階偏高（{pos_52w}%），建議等拉回再買。"
            else:
                status = "red"
                default_note = f"{streak_text}股價目前在均線之下（月線 {ma20}），建議保守觀望。"

            headlines = get_news_headlines(name)
            f_info = fund_map.get(code, {})
            # 優先使用證交所官方產業別，ETF 標示為 ETF
            theme_tag = "ETF" if code.startswith("00") else ind_map.get(code, "法人精選")

            results.append({
                "code": code, "name": name, "isWatchlist": is_watch,
                "price": close, "changePct": change_pct,
                "instLots": inst_lots, "inst5dLots": sum_5d, "streak": streak,
                "pe": f_info.get("pe"), "yield": f_info.get("yield"),
                "ma20": ma20, "ma60": ma60, "biasMa20": bias_ma20,
                "volRatio": vol_ratio, "pos52w": pos_52w,
                "history": history_3m, "status": status,
                "theme": theme_tag, "sentiment": "中性", "summary": default_note,
            })
            ai_input.append({
                "code": code, "name": name, "streakDays": streak,
                "inst5dLots": sum_5d, "changePct": change_pct, "headlines": headlines
            })
        except Exception as e:
            print(f"處理 {code} 失敗: {e}")

    # 自動統計今日法人買超最多的前 4 大真實產業作為熱門題材
    ind_counts = Counter(s["theme"] for s in results if s["theme"] not in ("ETF", "法人精選", "其他"))
    hot_themes = [t for t, _ in ind_counts.most_common(4)] or ["法人精選"]

    ai_res = call_gemini_analysis(ai_input)
    if ai_res:
        hot_themes = ai_res.get("hotThemes", hot_themes)
        ai_stocks = ai_res.get("stocks", {})
        for s in results:
            info = ai_stocks.get(s["code"])
            if info:
                s["theme"] = info.get("theme", s["theme"])
                s["sentiment"] = info.get("sentiment", "中性")
                prefix = f"🔥連買{s['streak']}天｜" if s["streak"] >= 3 else (f"⚠️連賣{abs(s['streak'])}天｜" if s["streak"] <= -2 else "")
                s["summary"] = prefix + info.get("aiNote", s["summary"])

    order = {"green": 0, "yellow": 1, "red": 2}
    results.sort(key=lambda x: (0 if x["isWatchlist"] else 1, order[x["status"]], -x["streak"], -x["inst5dLots"]))

    os.makedirs("public", exist_ok=True)
    tw_time = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    output = {"updatedAt": tw_time, "market": market, "hotThemes": hot_themes, "stocks": results}
    with open("public/stocks.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"完成更新！共 {len(results)} 檔，熱門題材: {hot_themes}")

if __name__ == "__main__":
    analyze_stocks()
