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

def fetch_chunk(symbol, start_ms, end_ms):
    """Качает бары [start_ms, end_ms) одним потоком запросов по 1000."""
    out, cur = [], start_ms
    while cur < end_ms:
        url = f'{BASE}?symbol={symbol}&interval={INTERVAL}&startTime={cur}&endTime={end_ms - 1}&limit=1000'
        for i in range(6):
            try:
                with urllib.request.urlopen(url, timeout=20) as r:
                    batch = json.load(r)
                break
            except Exception:
                if i == 5: raise
                time.sleep(2 * (i + 1))
        if not batch:
            break
        out.extend(batch)
        cur = batch[-1][6] + 1
        if len(batch) < 1000:
            break
        time.sleep(0.05)
    return out

def fetch(symbol):
    cache = os.path.join(CACHE, f'{symbol}_{INTERVAL}.json')
    if os.path.exists(cache):
        return len(json.load(open(cache)))
    end = int(time.time() * 1000)
    start = end - DAYS * 86_400_000
    # 12 чанков по ~30 дней — параллельно
    chunk = (end - start) // 12 + 1
    jobs = [(start + i * chunk, min(start + (i + 1) * chunk, end)) for i in range(12)]
    out = []
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=12) as ex:
        for part in ex.map(lambda ab: fetch_chunk(symbol, *ab), jobs):
            out.extend(part)
    out.sort(key=lambda k: k[0])
    # дедуп по open_time
    seen, dedup = set(), []
    for k in out:
        if k[0] in seen: continue
        seen.add(k[0]); dedup.append(k)
    dedup = [k for k in dedup if k[6] <= end]
    json.dump(dedup, open(cache, 'w'))
    return len(dedup)

if __name__ == '__main__':
    for p in PAIRS:
        t0 = time.time()
        n = fetch(p)
        print(f'{p}: {n} баров ({time.time()-t0:.0f}s)', flush=True)
    print('DONE', flush=True)
