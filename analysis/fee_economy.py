#!/usr/bin/env python3
"""Экономика скальпинга: среднее движение бара vs round-trip комиссия.

Выкачивает 1м/5м/15м свечи Binance (data-api.binance.vision) по ликвидным парам,
считает mean/median |high-low|/close в % и сравнивает с комиссиями тира VIP0.
Вывод: таблица «сколько баров перекрывают комиссию» + вердикт по таймфреймам.
"""
import json, os, sys, time, urllib.request

BASE = 'https://data-api.binance.vision/api/v3/klines'
PAIRS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'XRPUSDT', 'DOGEUSDT',
         'ADAUSDT', 'LINKUSDT', 'AVAXUSDT', 'TRXUSDT', 'LTCUSDT', 'SUIUSDT']
# 60 дней 1м (~86.4k бар) + 90 дней 5м/15м — компромисс объёма и точности
TFS = {'1m': 60, '5m': 90, '15m': 90}
CACHE = os.path.join(os.path.dirname(__file__), 'cache_klines')
os.makedirs(CACHE, exist_ok=True)

# Сценарии round-trip в % (туда-обратно), VIP0, дек 2026:
SCENARIOS = {
    'spot taker (0.10%×2)': 0.20,
    'perp taker (0.05%×2)': 0.10,
    'perp maker (0.02%×2)': 0.04,
}

def urlopen_retry(url, tries=6):
    for i in range(tries):
        try:
            return urllib.request.urlopen(url, timeout=20)
        except Exception as e:
            if i == tries - 1:
                raise
            print(f'  retry {i+1}: {e}', flush=True)
            time.sleep(2 * (i + 1))

def fetch_klines(symbol, interval, days):
    cache = os.path.join(CACHE, f'{symbol}_{interval}.json')
    if os.path.exists(cache):
        return json.load(open(cache))
    ms_per_bar = {'1m': 60_000, '5m': 300_000, '15m': 900_000}[interval]
    end = int(time.time() * 1000)
    start = end - days * 86_400_000
    out, cur = [], start
    while cur < end:
        url = f'{BASE}?symbol={symbol}&interval={interval}&startTime={cur}&limit=1000'
        with urlopen_retry(url) as r:
            batch = json.load(r)
        if not batch:
            break
        out.extend(batch)
        cur = batch[-1][6] + 1  # close_time + 1
        if len(batch) < 1000:
            break
        time.sleep(0.05)
    out = [k for k in out if k[6] <= end]  # отбросить недозакрытые
    json.dump(out, open(cache, 'w'))
    return out

def stats(bars):
    moves = [(float(b[2]) - float(b[3])) / float(b[4]) * 100 for b in bars]  # (high-low)/close %
    moves.sort()
    n = len(moves)
    mean = sum(moves) / n
    median = moves[n // 2]
    return mean, median, n

def main():
    rows = []
    for sym in PAIRS:
        for tf, days in TFS.items():
            bars = fetch_klines(sym, tf, days)
            mean, median, n = stats(bars)
            rows.append((sym, tf, n, mean, median))
            print(f'{sym:9s} {tf:3s} n={n:6d} mean|HL|={mean:.4f}% median={median:.4f}%', flush=True)
    print('\n=== Баров, перекрывающих round-trip (mean >= RT) и доля таких баров ===')
    for scen, rt in SCENARIOS.items():
        print(f'\n--- {scen} (RT={rt}%) ---')
        for sym in PAIRS:
            line = f'{sym:9s}'
            for tf in TFS:
                m = next(r for r in rows if r[0] == sym and r[1] == tf)
                cover = m[3] / rt * 100
                line += f'  {tf}: {cover:5.0f}%'
            print(line)
    json.dump(rows, open(os.path.join(os.path.dirname(__file__), 'bars_stats.json'), 'w'))

if __name__ == '__main__':
    main()
