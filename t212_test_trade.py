"""
SmartAlpha: one end to end test trade in the Trading 212 DEMO account.

What it does (asks before every step that places or cancels orders):
  1. Connects to the demo account and checks the US market is open
  2. Buys 1 share with an emulated bracket: market entry, stop loss 5% below,
     take profit 10% above (wide on purpose, so neither triggers during the test)
  3. Shows that the stop order really exists at Trading 212
  4. Closes the position (cancels the stop, sells the share) and verifies it is flat

Demo only. It refuses to run against the live account.
Run from the project root:  py t212_test_trade.py
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from core.stocks.brokers.trading212 import Trading212Broker, Trading212Error  # noqa: E402

DEFAULT_SYMBOL = "F"        # Ford: cheap US stock, highly liquid
STOP_PCT = 0.05
TAKE_PROFIT_PCT = 0.10
FILL_TIMEOUT_SECONDS = 90


def ask(prompt: str) -> bool:
    return input(f"\n{prompt} [y/N]: ").strip().lower() == "y"


def fail(message: str) -> None:
    print(f"\nSTOPPED: {message}")
    sys.exit(1)


def main() -> None:
    broker = Trading212Broker(paper=True)
    if broker.env != "demo" or "demo." not in broker.base_url:
        fail("not connected to the demo environment, refusing to trade")

    print("=" * 60)
    print("  TRADING 212 DEMO TEST TRADE")
    print("=" * 60)

    account = broker.get_account()
    if not account:
        fail("could not read the demo account (check config/.env)")
    print(f"Account {account.get('id')}  free cash: {(account.get('cash') or {}).get('availableToTrade')} "
          f"{account.get('currency')}")

    raw = input(f"\nSymbol to test with (Enter for {DEFAULT_SYMBOL}): ").strip() or DEFAULT_SYMBOL
    try:
        ticker = broker.resolve_ticker(raw)
    except Trading212Error as exc:
        fail(str(exc))
    print(f"Trading 212 ticker: {ticker}")

    if not broker.is_market_open(ticker):
        fail("market is closed for this stock; run the test during US hours (15:30 to 22:00 Berlin)")

    if broker.get_position(ticker) or ticker in broker.get_brackets():
        fail(f"you already hold {ticker} or a bracket exists; pick another symbol")

    price_text = input(f"\nCurrent price of {ticker} as shown in the Trading 212 app (USD): ").strip()
    try:
        price = float(price_text.replace(",", "."))
        if price <= 0:
            raise ValueError
    except ValueError:
        fail("price must be a positive number, for example 10.42")

    stop_loss = round(price * (1 - STOP_PCT), 2)
    take_profit = round(price * (1 + TAKE_PROFIT_PCT), 2)
    print(f"\nPlan: BUY 1 {ticker} at market (about {price})")
    print(f"      stop loss {stop_loss}, take profit {take_profit}")
    if not ask("Place this DEMO order?"):
        fail("cancelled by you, nothing was ordered")

    result = broker.place_bracket_order(ticker, 1, price, stop_loss, take_profit, wait_seconds=20)
    if not isinstance(result, dict):
        fail(f"order blocked before reaching Trading 212 (system kill switch?): {result!r}")
    if "error" in result:
        extra = " Check open orders in the app before retrying." if result.get("uncertain") else ""
        fail(f"entry order failed: {result['error']}.{extra}")
    print(f"Entry order sent, id {result['order'].get('id')}")

    deadline = time.monotonic() + FILL_TIMEOUT_SECONDS
    bracket = result.get("bracket", {})
    while bracket.get("state") == "entry_pending" and time.monotonic() < deadline:
        print("  waiting for fill...")
        time.sleep(10)
        broker.manage_brackets(only=[ticker])
        bracket = broker.get_brackets().get(ticker, {"state": "closed"})

    state = bracket.get("state")
    print(f"\nBracket state: {state}, protection: {bracket.get('protection')}")
    if state == "entry_pending":
        fail("entry not filled yet. Check the app; rerun this script later to clean up.")
    if state == "closed":
        fail(f"bracket closed early ({bracket.get('close_reason')}). Check the app.")

    position = broker.get_position(ticker)
    print(f"Position: {position.get('quantity')} share(s), avg price {position.get('averagePricePaid')}, "
          f"now {position.get('currentPrice')}")

    stops = [o for o in broker.get_orders("open")
             if o.get("ticker") == ticker and o.get("type") == "STOP" and o.get("side") == "SELL"]
    if stops:
        print(f"Exchange stop order found: id {stops[0].get('id')} at {stops[0].get('stopPrice')}  PASS")
    elif bracket.get("protection") == "software":
        print("No exchange stop: Trading 212 rejected it, so the stop runs in software  (NOTE THIS)")
    else:
        print("WARNING: no stop order visible at Trading 212")

    print("\nOpen the Trading 212 app (Practice mode) now: you should see the share and the stop order.")
    while not ask("Close the test position now?"):
        print("Waiting. The stop loss stays active meanwhile.")

    close = broker.close_position(ticker)
    if "error" in close:
        fail(f"close failed: {close['error']}. Close it manually in the app.")
    print(f"Sell order sent, id {close.get('id')}")

    for _ in range(9):
        time.sleep(10)
        if not broker.get_position(ticker):
            break
        print("  waiting for the sale to fill...")

    leftover_orders = [o for o in broker.get_orders("open") if o.get("ticker") == ticker]
    flat = not broker.get_position(ticker)
    print("\n" + "=" * 60)
    print(f"  Position closed:        {'PASS' if flat else 'FAIL'}")
    print(f"  No leftover orders:     {'PASS' if not leftover_orders else 'FAIL'}")
    print(f"  Bracket tracking clean: {'PASS' if ticker not in broker.get_brackets() else 'FAIL'}")
    print("=" * 60)


if __name__ == "__main__":
    main()
