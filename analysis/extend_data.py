#!/usr/bin/env python3
"""Этап 2.2 — расширение выборки: 365 дней 5м свечей по 12 парам Binance.

Кэш: analysis/cache_klines_long/<PAIR>_5m.json (формат Binance klines).
Отдельно от cache_klines/, чтобы не ломать этап 1/2 (60–90 дней).
Запуск: python3 analysis/extend_data.py
"""
import json, os, time, urllib.request

BASE = 'https://data-api.binance.vision/api/v3/klines'
CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache_klines_long')
os.makedirs(CACHE, exist_ok=True)
PAIRS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'XRPUSDT', 'DOGEUSDT',
         'ADAUSDT', 'LINKUSDT', 'AVAXUSDT', 'TRXUSDT', 'LTCUSDT', 'SUIUSDT']
DAYS = 365
INTERVAL = '5m'
MS = 300_000

def fetch(symbol):
    cache = os.path.join(CACHE, f'{symbol}_{INTERVAL}.json')
    if os.path.exists(cache):
        return len(json.load(open(cache)))
    end = int(time.time() * 1000)
    start = end - DAYS * 86_400_000
    out, cur = [], start
    while cur < end:
        url = f'{BASE}?symbol={symbol}&interval={INTERVAL}&startTime={cur}&limit=1000'
        for i in range(6):
            try:
                with urllib.request.urlopen(url, timeout=20) as r:
                    batch = json.load(r)
                break
            except Exception as e:
                if i == 5: raise
                time.sleep(2 * (i + 1))
        if not batch:
            break
        out.extend(batch)
        cur = batch[-1][6] + 1
        if len(batch) < 1000:
            break
        time.sleep(0.05)
    out = [k for k in out if k[6] <= end]
    json.dump(out, open(cache, 'w'))
    return len(out)

if __name__ == '__main__':
    for p in PAIRS:
        t0 = time.time()
        n = fetch(p)
        print(f'{p}: {n} баров ({time.time()-t0:.0f}s)', flush=True)
    print('DONE', flush=True)
