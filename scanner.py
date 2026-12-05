#!/usr/bin/env python3
"""
Surebet Scanner - OddsPapi Free Tier (primary)
Supports: Soccer, Basketball, Esports
250 requests/month free — use sparingly.
"""

import os
import json
import time
import hashlib
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Optional
from collections import defaultdict
import requests

# ============== CONFIG ==============
ODDSPAPI_BASE = "https://api.oddspapi.io/v4"
MIN_PROFIT = 0.6
MAX_PROFIT = 25.0
TELEGRAM_MIN_PROFIT = 2.0
NOTIFIED_TTL_HOURS = 24
MAX_REQUESTS_PER_RUN = 8

FOCUS_TOURNAMENTS = {
    "soccer": [17, 8, 23, 35],
    "basketball": [132, 133],
}

def now_utc() -> datetime:
    return datetime.now(timezone.utc)

def iso_now() -> str:
    return now_utc().strftime("%Y-%m-%dT%H:%M:%SZ")

def log(msg: str):
    print(f"[{iso_now()}] {msg}", flush=True)

def calc_profit(odds: List[float]) -> Optional[float]:
    if not odds or any(o <= 1.01 for o in odds):
        return None
    p = sum(1.0 / o for o in odds)
    if p < 0.80 or p > 0.994:
        return None
    profit = (1.0 / p - 1.0) * 100
    if profit < MIN_PROFIT or profit > MAX_PROFIT:
        return None
    return round(profit, 2)

def make_id(*parts) -> str:
    raw = "|".join(str(p) for p in parts)
    return hashlib.md5(raw.encode()).hexdigest()[:14]

def book_display(slug: str) -> str:
    mapping = {
        "bet365": "Bet365", "betano": "Betano", "pinnacle": "Pinnacle",
        "pinnacle+30": "Pinnacle", "1xbet": "1xBet", "draftkings": "DraftKings",
        "fanduel": "FanDuel", "stake": "Stake", "sportingbet": "Sportingbet",
        "pixbet": "Pixbet", "estrelabet": "EstrelaBet", "kto.bet.br": "KTO",
        "betfair": "Betfair", "unibet": "Unibet", "bwin": "bwin",
    }
    s = slug.lower().replace("+30", "").replace("+0", "")
    for k, v in mapping.items():
        if k in s:
            return v
    return slug.replace("+", " ").title()[:20]

class OddsPapiClient:
    def __init__(self, api_key: str):
        self.api_key = api_key
        self.session = requests.Session()
        self.requests_used = 0

    def _get(self, path: str, params: dict = None) -> Optional[dict]:
        if self.requests_used >= MAX_REQUESTS_PER_RUN:
            log("Request budget exhausted for this run")
            return None
        params = params or {}
        params["apiKey"] = self.api_key
        url = f"{ODDSPAPI_BASE}{path}"
        try:
            r = self.session.get(url, params=params, timeout=30)
            self.requests_used += 1
            if r.status_code == 429:
                log("Rate limited, waiting...")
                time.sleep(8)
                return None
            if r.status_code in (401, 403):
                log(f"Auth/access error {r.status_code}")
                return None
            r.raise_for_status()
            return r.json()
        except Exception as e:
            log(f"Request error {path}: {e}")
            return None

    def get_sports(self) -> List[dict]:
        data = self._get("/sports")
        return data if isinstance(data, list) else []

    def get_tournaments(self, sport_id: int) -> List[dict]:
        data = self._get("/tournaments", {"sportId": sport_id})
        return data if isinstance(data, list) else []

    def get_odds_by_tournaments(self, tournament_ids: List[int], bookmaker: str = None) -> List[dict]:
        ids = ",".join(str(t) for t in tournament_ids[:5])
        params = {"tournamentIds": ids}
        if bookmaker:
            params["bookmaker"] = bookmaker
        data = self._get("/odds-by-tournaments", params)
        if isinstance(data, list):
            return data
        if isinstance(data, dict) and "fixtures" in data:
            return data["fixtures"]
        return []

def extract_1x2_from_fixture(fixture: dict) -> List[Dict]:
    results = []
    fixture_id = fixture.get("fixtureId") or fixture.get("id") or ""
    start_time = fixture.get("startTime") or fixture.get("start_time") or ""
    home = fixture.get("homeTeam") or fixture.get("home_team") or fixture.get("participant1") or "Home"
    away = fixture.get("awayTeam") or fixture.get("away_team") or fixture.get("participant2") or "Away"
    tournament = fixture.get("tournamentName") or fixture.get("tournament") or ""
    sport = fixture.get("sportName") or fixture.get("sport") or "Soccer"

    if isinstance(home, dict):
        home = home.get("name") or home.get("participantName") or "Home"
    if isinstance(away, dict):
        away = away.get("name") or away.get("participantName") or "Away"

    bookmaker_odds = fixture.get("bookmakerOdds") or {}
    if not bookmaker_odds:
        return results

    home_prices, draw_prices, away_prices = [], [], []

    for book_slug, book_data in bookmaker_odds.items():
        markets = book_data.get("markets") or {}
        for mid in ["101", "1", "100", "12", "winner", "match_winner"]:
            market = markets.get(str(mid)) or markets.get(mid)
            if not market:
                continue
            outcomes = market.get("outcomes") or {}
            for oid, outcome in outcomes.items():
                players = outcome.get("players") or {"0": outcome}
                for pid, pdata in players.items():
                    if not pdata.get("active", True):
                        continue
                    price = pdata.get("price") or pdata.get("odds") or pdata.get("decimal")
                    if not price or price <= 1.01:
                        continue
                    oid_s = str(oid).lower()
                    if oid_s in ("101", "1", "home", "h"):
                        home_prices.append((book_slug, float(price)))
                    elif oid_s in ("102", "x", "draw", "d", "tie"):
                        draw_prices.append((book_slug, float(price)))
                    elif oid_s in ("103", "2", "away", "a"):
                        away_prices.append((book_slug, float(price)))

    for bh, oh in home_prices:
        for ba, oa in away_prices:
            if bh == ba:
                continue
            profit = calc_profit([oh, oa])
            if profit is None:
                continue
            sid = make_id(fixture_id, bh, ba, "2way", oh, oa)
            results.append({
                "id": sid, "sport": str(sport)[:20], "league": str(tournament)[:40],
                "home_team": str(home)[:40], "away_team": str(away)[:40],
                "start_time": start_time, "market_category": "1x2",
                "market_label": "Moneyline / Match Winner", "profit_pct": profit,
                "legs": [
                    {"bookmaker": book_display(bh), "selection": str(home), "odd": round(oh, 3)},
                    {"bookmaker": book_display(ba), "selection": str(away), "odd": round(oa, 3)},
                ]
            })

    for bh, oh in home_prices[:3]:
        for bd, od in draw_prices[:3]:
            for ba, oa in away_prices[:3]:
                if len({bh, bd, ba}) < 2:
                    continue
                profit = calc_profit([oh, od, oa])
                if profit is None:
                    continue
                sid = make_id(fixture_id, bh, bd, ba, "3way")
                results.append({
                    "id": sid, "sport": str(sport)[:20], "league": str(tournament)[:40],
                    "home_team": str(home)[:40], "away_team": str(away)[:40],
                    "start_time": start_time, "market_category": "1x2",
                    "market_label": "1X2 (3 vias)", "profit_pct": profit,
                    "legs": [
                        {"bookmaker": book_display(bh), "selection": str(home), "odd": round(oh, 3)},
                        {"bookmaker": book_display(bd), "selection": "Empate", "odd": round(od, 3)},
                        {"bookmaker": book_display(ba), "selection": str(away), "odd": round(oa, 3)},
                    ]
                })
    return results

def scan_oddspapi(client: OddsPapiClient) -> List[Dict]:
    all_surebets = []
    log("Fetching sports list...")
    sports = client.get_sports()
    sport_map = { (s.get("slug") or s.get("sportName", "")).lower(): s.get("sportId") for s in sports if s.get("sportId") }

    targets = []
    for name in ["soccer", "football", "basketball"]:
        sid = sport_map.get(name)
        if sid:
            targets.append((name, sid))
    if not targets:
        targets = [("soccer", 10), ("basketball", 11)]

    for sport_name, sport_id in targets:
        if client.requests_used >= MAX_REQUESTS_PER_RUN - 1:
            break
        log(f"Getting tournaments for {sport_name}...")
        tournaments = client.get_tournaments(sport_id)
        good = []
        for t in tournaments:
            upcoming = t.get("upcomingFixtures") or t.get("futureFixtures") or 0
            if upcoming and upcoming > 0:
                good.append(t.get("tournamentId"))
            if len(good) >= 5:
                break
        if not good:
            good = FOCUS_TOURNAMENTS.get(sport_name, [])[:3]
        if not good:
            continue
        log(f"  Fetching odds for tournaments: {good}")
        fixtures = client.get_odds_by_tournaments(good)
        log(f"  Got {len(fixtures)} fixtures")
        for fix in fixtures:
            all_surebets.extend(extract_1x2_from_fixture(fix))
        time.sleep(1.2)

    seen = set()
    unique = []
    for s in all_surebets:
        if s["id"] not in seen:
            seen.add(s["id"])
            unique.append(s)
    unique.sort(key=lambda x: -x["profit_pct"])
    log(f"Total unique surebets: {len(unique)}")
    return unique[:30]

def demo_surebets() -> List[Dict]:
    base = now_utc() + timedelta(hours=2)
    return [
        {"id": "demo_nba_1", "sport": "Basketball", "league": "NBA", "home_team": "Los Angeles Lakers", "away_team": "Boston Celtics",
         "start_time": (base + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ"), "market_category": "1x2", "market_label": "Moneyline", "profit_pct": 3.12,
         "legs": [{"bookmaker": "DraftKings", "selection": "Los Angeles Lakers", "odd": 2.15}, {"bookmaker": "FanDuel", "selection": "Boston Celtics", "odd": 1.95}]},
        {"id": "demo_cs2_1", "sport": "Esports", "league": "CS2 · BLAST", "home_team": "Natus Vincere", "away_team": "FaZe Clan",
         "start_time": (base + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"), "market_category": "1x2", "market_label": "Match Winner", "profit_pct": 4.25,
         "legs": [{"bookmaker": "Bet365", "selection": "Natus Vincere", "odd": 1.85}, {"bookmaker": "Stake", "selection": "FaZe Clan", "odd": 2.25}]},
        {"id": "demo_val_1", "sport": "Esports", "league": "Valorant Champions", "home_team": "Sentinels", "away_team": "Loud",
         "start_time": (base + timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%SZ"), "market_category": "1x2", "market_label": "Match Winner", "profit_pct": 2.78,
         "legs": [{"bookmaker": "Betano", "selection": "Sentinels", "odd": 1.72}, {"bookmaker": "1xBet", "selection": "Loud", "odd": 2.40}]},
        {"id": "demo_soccer_1", "sport": "Soccer", "league": "Premier League", "home_team": "Arsenal", "away_team": "Chelsea",
         "start_time": (base + timedelta(hours=4)).strftime("%Y-%m-%dT%H:%M:%SZ"), "market_category": "1x2", "market_label": "1X2 (3 vias)", "profit_pct": 2.15,
         "legs": [{"bookmaker": "Bet365", "selection": "Arsenal", "odd": 2.10}, {"bookmaker": "Pinnacle", "selection": "Empate", "odd": 3.60}, {"bookmaker": "Betano", "selection": "Chelsea", "odd": 3.90}]},
        {"id": "demo_br_1", "sport": "Soccer", "league": "Brasileirão", "home_team": "Flamengo", "away_team": "Palmeiras",
         "start_time": (base + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%SZ"), "market_category": "1x2", "market_label": "1X2", "profit_pct": 2.45,
         "legs": [{"bookmaker": "Betano", "selection": "Flamengo", "odd": 2.20}, {"bookmaker": "Bet365", "selection": "Empate", "odd": 3.40}, {"bookmaker": "1xBet", "selection": "Palmeiras", "odd": 3.55}]},
        {"id": "demo_nba_tot", "sport": "Basketball", "league": "NBA", "home_team": "Golden State Warriors", "away_team": "Phoenix Suns",
         "start_time": (base + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ"), "market_category": "totals", "market_label": "Over/Under 228.5", "profit_pct": 2.05,
         "legs": [{"bookmaker": "FanDuel", "selection": "Over 228.5", "odd": 1.91}, {"bookmaker": "DraftKings", "selection": "Under 228.5", "odd": 2.05}]},
    ]

def load_notified(path: str) -> Dict[str, str]:
    try:
        with open(path) as f:
            data = json.load(f)
        cutoff = now_utc() - timedelta(hours=NOTIFIED_TTL_HOURS)
        return {k: v for k, v in data.items() if datetime.fromisoformat(v.replace("Z", "+00:00")) > cutoff}
    except Exception:
        return {}

def save_notified(path: str, data: Dict[str, str]):
    with open(path, "w") as f:
        json.dump(data, f, indent=2)

def send_telegram(token: str, chat_id: str, text: str):
    try:
        requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      json={"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}, timeout=15)
    except Exception as e:
        log(f"Telegram error: {e}")

def format_telegram(s: Dict) -> str:
    legs = "\n".join(f"  • <b>{l['bookmaker']}</b>: {l['selection']} @ <code>{l['odd']}</code>" for l in s["legs"])
    return f"🟢 <b>Surebet {s['profit_pct']}%</b>\n{s['sport']} | {s['league']}\n<b>{s['home_team']}</b> vs <b>{s['away_team']}</b>\n{s['market_label']}\n{legs}\n⏰ {s.get('start_time','')[:16]}"

def main():
    oddspapi_key = os.environ.get("ODDSPAPI_KEY", "").strip()
    tg_token = os.environ.get("TELEGRAM_TOKEN", "").strip()
    tg_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

    all_surebets = []
    source = "Demo"

    if oddspapi_key:
        log("Using OddsPapi")
        client = OddsPapiClient(oddspapi_key)
        try:
            found = scan_oddspapi(client)
            all_surebets.extend(found)
            source = "OddsPapi"
            log(f"Requests used: {client.requests_used}")
        except Exception as e:
            log(f"OddsPapi failed: {e}")
    else:
        log("No ODDSPAPI_KEY — demo mode")

    if len(all_surebets) < 2:
        log("Adding demo data")
        existing = {s["id"] for s in all_surebets}
        for d in demo_surebets():
            if d["id"] not in existing:
                all_surebets.append(d)

    all_surebets.sort(key=lambda x: -x["profit_pct"])
    all_surebets = all_surebets[:35]

    output = {"updated_at": iso_now(), "source": source, "surebets": all_surebets}
    with open("surebets.json", "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)
    log(f"Wrote surebets.json ({len(all_surebets)} items)")

    if tg_token and tg_chat and source != "Demo":
        notified = load_notified("notified.json")
        new_count = 0
        for s in all_surebets:
            if s["profit_pct"] < TELEGRAM_MIN_PROFIT or s["id"] in notified or s["id"].startswith("demo_"):
                continue
            send_telegram(tg_token, tg_chat, format_telegram(s))
            notified[s["id"]] = iso_now()
            new_count += 1
            time.sleep(1.1)
        save_notified("notified.json", notified)
        log(f"Telegram: {new_count} alerts")

    log("Done.")

if __name__ == "__main__":
    main()
