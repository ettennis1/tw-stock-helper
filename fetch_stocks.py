import json
import os
from datetime import datetime
import yfinance as yf

# 第一版先追蹤幾檔常見台股，之後隨時可以自己加代號（上市加 .TW，上櫃加 .TWO）
WATCHLIST = {
    "2330.TW": "台積電",
    "2317.TW": "鴻海",
    "2454.TW": "聯發科",
    "2382.TW": "廣達",
    "2308.TW": "台達電",
    "2603.TW": "長榮",
    "2881.TW": "富邦金",
}

def analyze_stocks():
    results = []
    for ticker, name in WATCHLIST.items():
        try:
            stock = yf.Ticker(ticker)
            hist = stock.history(period="6mo")
            if len(hist) < 60:
                continue

            close = round(float(hist["Close"].iloc[-1]), 2)
            prev_close = round(float(hist["Close"].iloc[-2]), 2)
            change_pct = round((close - prev_close) / prev_close * 100, 2)

            # 計算月線(20MA)、季線(60MA)與月線乖離率（防追高指標）
            ma20 = round(float(hist["Close"].rolling(20).mean().iloc[-1]), 2)
            ma60 = round(float(hist["Close"].rolling(60).mean().iloc[-1]), 2)
            bias_ma20 = round((close - ma20) / ma20 * 100, 2)

            # 簡易燈號判斷
            trend_ok = close > ma20 and close > ma60
            overheated = bias_ma20 > 10  # 高於月線 10% 視為短線過熱

            if trend_ok and not overheated:
                status = "green"
                summary = f"股價站穩月線({ma20})與季線({ma60})之上，且乖離率合理，趨勢偏多。"
            elif trend_ok and overheated:
                status = "yellow"
                summary = f"趨勢偏多，但短線已高出月線 {bias_ma20}%，建議等拉回再觀察，避免追高。"
            else:
                status = "red"
                summary = f"股價目前跌破均線支撐，建議保守觀望。"

            results.append({
                "code": ticker.split(".")[0],
                "name": name,
                "price": close,
                "changePct": change_pct,
                "ma20": ma20,
                "ma60": ma60,
                "biasMa20": bias_ma20,
                "status": status,
                "summary": summary,
            })
        except Exception as e:
            print(f"抓取 {ticker} 失敗: {e}")

    os.makedirs("public", exist_ok=True)
    output = {
        "updatedAt": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "stocks": results,
    }
    with open("public/stocks.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print("成功更新 public/stocks.json")

if __name__ == "__main__":
    analyze_stocks()
