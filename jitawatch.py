#!/usr/bin/env python3
#
# JitaWatch
#
# Reads EVE Online market prices for the items and places in the config file
# and saves them where the desktop widget picks them up.
#
#   jitawatch            read the market once (the timer runs this every 5 minutes)
#   jitawatch --print    read the market once and print what was found
#   jitawatch --login    log a pilot in, to add your own orders and sales
#   jitawatch --logout   forget that login
#
# Everything comes from CCP's public API (ESI). Prices need no login.

import base64
import datetime
import fcntl
import hashlib
import http.server
import json
import os
import pathlib
import secrets
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

# --- FILES ---
HOME = pathlib.Path.home()
CONFIG_FILE = HOME / ".config/jitawatch/config.txt"    # the one file you edit
LOGIN_FILE = HOME / ".config/jitawatch/login.json"     # written by --login
DATA_FOLDER = HOME / ".local/share/jitawatch"
WIDGET_FILE = DATA_FOLDER / "current.json"              # what the widget shows
DATABASE_FILE = DATA_FOLDER / "market.db"               # the history
LOCK_FILE = DATA_FOLDER / "lock"

# --- SETTINGS ---
HISTORY_DAYS = 90               # how long history is kept
DAYS_SHOWN = 7                  # lines under "Sold since downtime"
SALES_PRINTED = 6               # latest sales listed by --print
PAID_A_SELLER = 1.05            # a day's top price this far over the best buy order: somebody bought from a seller
DOWNTIME_HOUR = 11              # EVE's day starts at downtime, 11:00 UTC

# --- CCP ---
ESI_URL = "https://esi.evetech.net/latest"
LOGIN_URL = "https://login.eveonline.com/v2/oauth/authorize"
TOKEN_URL = "https://login.eveonline.com/v2/oauth/token"
CALLBACK_PORT = 8635
CALLBACK_URL = f"http://localhost:{CALLBACK_PORT}/callback"
USER_AGENT = "jitawatch/1.0"
SCOPES = [
    "esi-markets.read_corporation_orders.v1",
    "esi-wallet.read_corporation_wallets.v1",
    "esi-markets.read_character_orders.v1",
    "esi-wallet.read_character_wallet.v1",
    "esi-characters.read_corporation_roles.v1",
]
WALLET_DIVISIONS = 7            # a corporation has seven wallets
SYSTEM_NAME_WORDS = 4           # the longest system name is four words
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"   # how CCP writes a time

# What can go wrong talking to CCP: no network, a timeout, or an answer that isn't JSON
CCP_ERRORS = (urllib.error.URLError, TimeoutError, ValueError)

DEFAULT_CONFIG = """# JitaWatch config
#
# Save the file and the widget picks up the change within five minutes.
# Click the widget's header to refresh right away.
# Lines starting with # are notes.

[login]
# Only needed to show your own orders and sales. Leave it empty for prices only.
#   1. Paste the Client ID of your EVE application after the = sign.
#   2. Run:  jitawatch --login
# The README shows how to get a Client ID.
client id =

[locations]
# Stations or whole systems, one per line, spelled the way the game spells them.
#   Jita IV - Moon 4 - Caldari Navy Assembly Plant
#   Jita
Amarr VIII (Oris) - Emperor Family Academy

[items]
# One item per line, spelled the way the game spells it.
Tritanium
Pyerite
Mexallon
Isogen
Nocxium
Zydrine
Megacyte
Morphite
"""


# --- CONFIG ---

def read_config(problems):
    if not CONFIG_FILE.exists():
        CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(DEFAULT_CONFIG)

    config = {"client id": "", "locations": [], "items": []}
    section = ""
    number = 0
    for line in CONFIG_FILE.read_text().splitlines():
        number += 1
        line = line.strip()
        if line == "" or line.startswith("#"):
            pass
        elif line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().lower()
            if section not in ("login", "locations", "items"):
                problems.append(f"config line {number}: there is no section {line}")
        elif section == "login":
            name, _, value = line.partition("=")
            if name.strip().lower() == "client id":
                config["client id"] = value.strip()
            else:
                problems.append(f"config line {number}: \"{name.strip()}\" is not a setting")
        elif section in ("locations", "items"):
            is_listed = line.lower() in [name.lower() for name in config[section]]
            if not is_listed:
                config[section].append(line)
        else:
            problems.append(f"config line {number}: \"{line}\" is not under a section")
    return config


# --- CCP'S API ---

def open_url(url, body=None, token=""):
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if token != "":
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(url, data=body, headers=headers)
    return urllib.request.urlopen(request, timeout=30)


def esi_get_page(path, page, token, params):
    query = dict(params)
    query["datasource"] = "tranquility"
    if page > 1:
        query["page"] = page
    url = ESI_URL + path + "?" + urllib.parse.urlencode(query)
    with open_url(url, token=token) as reply:
        pages = int(reply.headers.get("X-Pages", "1"))
        return json.load(reply), pages


def esi_get(path, token="", **params):
    data, _ = esi_get_page(path, 1, token, params)
    return data


# Long lists come a page at a time
def esi_get_all(path, token="", **params):
    rows, pages = esi_get_page(path, 1, token, params)
    for page in range(2, pages + 1):
        more, _ = esi_get_page(path, page, token, params)
        rows += more
    return rows


# Name -> ID for items, systems and stations. The names have to match exactly.
def lookup_ids(names):
    url = ESI_URL + "/universe/ids/?datasource=tranquility&language=en"
    with open_url(url, json.dumps(names).encode()) as reply:
        return json.load(reply)


# ID -> name. One ID CCP can't name (a player structure) fails the whole list,
# so when that happens they are asked one at a time and the unknown ones left out.
def lookup_names(ids):
    url = ESI_URL + "/universe/names/?datasource=tranquility"
    names = {}
    if len(ids) > 0:
        try:
            with open_url(url, json.dumps(ids).encode()) as reply:
                for entry in json.load(reply):
                    names[entry["id"]] = entry["name"]
        except urllib.error.HTTPError:
            for one in ids:
                try:
                    with open_url(url, json.dumps([one]).encode()) as reply:
                        names[one] = json.load(reply)[0]["name"]
                except urllib.error.HTTPError:
                    pass  # no public name for this one
    return names


# Why CCP said no, in its own words when it gives any
def why_refused(error):
    try:
        words = json.loads(error.read().decode()).get("error", "")
    except (ValueError, AttributeError):
        words = ""
    return f"{error.code} {words}".strip()


# --- DATABASE ---

def open_database():
    db = sqlite3.connect(DATABASE_FILE)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS items (
            asked TEXT PRIMARY KEY, type_id INTEGER, name TEXT);
        CREATE TABLE IF NOT EXISTS places (
            asked TEXT PRIMARY KEY, kind TEXT, place_id INTEGER, name TEXT,
            system_id INTEGER, region_id INTEGER);
        CREATE TABLE IF NOT EXISTS daily_history (
            region_id INTEGER, type_id INTEGER, day TEXT, average REAL, highest REAL,
            lowest REAL, volume INTEGER, order_count INTEGER,
            PRIMARY KEY (region_id, type_id, day));
        CREATE TABLE IF NOT EXISTS readings (
            at INTEGER, place_id INTEGER, type_id INTEGER, best_sell REAL, sell_units INTEGER,
            best_buy REAL, buy_units INTEGER,
            PRIMARY KEY (at, place_id, type_id));
        CREATE TABLE IF NOT EXISTS own_orders (
            order_id INTEGER PRIMARY KEY, owner TEXT, type_id INTEGER, region_id INTEGER,
            location_id INTEGER, is_buy INTEGER, price REAL, volume_remain INTEGER,
            volume_total INTEGER, issued TEXT);
        CREATE TABLE IF NOT EXISTS transactions (
            transaction_id INTEGER PRIMARY KEY, owner TEXT, division INTEGER, at TEXT,
            type_id INTEGER, location_id INTEGER, unit_price REAL, quantity INTEGER,
            is_buy INTEGER);
        CREATE TABLE IF NOT EXISTS names (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE IF NOT EXISTS account_state (key TEXT PRIMARY KEY, value TEXT);
    """)
    return db


def forget_old(db, now):
    oldest = utc(now) - datetime.timedelta(days=HISTORY_DAYS)
    db.execute("DELETE FROM readings WHERE at < ?", (int(oldest.timestamp()),))
    db.execute("DELETE FROM daily_history WHERE day < ?", (oldest.strftime("%Y-%m-%d"),))
    db.execute("DELETE FROM transactions WHERE at < ?", (oldest.strftime(TIME_FORMAT),))


def utc(seconds):
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc)


# --- ITEMS AND PLACES ---
# Names from the config are looked up once and remembered in the database.

def find_items(db, names, problems):
    known = {}
    for row in db.execute("SELECT asked, type_id, name FROM items"):
        known[row["asked"]] = {"id": row["type_id"], "name": row["name"]}

    new_names = [name for name in names if name.lower() not in known]
    if len(new_names) > 0:
        for entry in lookup_ids(new_names).get("inventory_types", []):
            asked = entry["name"].lower()
            known[asked] = {"id": entry["id"], "name": entry["name"]}
            db.execute("INSERT OR REPLACE INTO items VALUES (?, ?, ?)",
                       (asked, entry["id"], entry["name"]))

    items = []
    for name in names:
        if name.lower() in known:
            items.append(known[name.lower()])
        else:
            problems.append(f"no item called \"{name}\"")
    return items


def find_places(db, names, problems):
    known = {}
    for row in db.execute("SELECT asked, kind, place_id, name, system_id, region_id FROM places"):
        known[row["asked"]] = {"kind": row["kind"], "id": row["place_id"], "name": row["name"],
                               "system_id": row["system_id"], "region_id": row["region_id"]}

    places = []
    for name in names:
        asked = name.lower()
        if asked not in known:
            place = find_place(name)
            if place is not None:
                known[asked] = place
                db.execute("INSERT OR REPLACE INTO places VALUES (?, ?, ?, ?, ?, ?)",
                           (asked, place["kind"], place["id"], place["name"],
                            place["system_id"], place["region_id"]))
        if asked in known:
            places.append(known[asked])
        else:
            problems.append(f"no station or system called \"{name}\"")
    return places


# A place is a station or a whole system
def find_place(name):
    found = lookup_ids([name])
    if found.get("stations"):
        station = found["stations"][0]
        system_id = esi_get(f"/universe/stations/{station['id']}/")["system_id"]
        place = make_place("station", station["id"], station["name"], system_id)
    elif found.get("systems"):
        system = found["systems"][0]
        place = make_place("system", system["id"], system["name"], system["id"])
    else:
        place = find_station_in_system(name)
    return place


# CCP's name lookup misses some stations (the Amarr trade hub is one).
# A station's name starts with its system's name, so find the system
# and go through its stations.
def find_station_in_system(name):
    words = name.split()
    starts = []
    for count in range(min(SYSTEM_NAME_WORDS, len(words)), 0, -1):
        starts.append(" ".join(words[:count]))

    systems = {}
    for entry in lookup_ids(starts).get("systems", []):
        systems[entry["name"].lower()] = entry["id"]

    place = None
    for start in starts:    # longest first
        if place is None and start.lower() in systems:
            system_id = systems[start.lower()]
            system = esi_get(f"/universe/systems/{system_id}/")
            for station_id in system.get("stations", []):
                station = esi_get(f"/universe/stations/{station_id}/")
                if station["name"].lower() == name.lower():
                    place = make_place("station", station_id, station["name"], system_id)
    return place


# Markets are kept by region, so every place needs to know its region
def make_place(kind, place_id, name, system_id):
    system = esi_get(f"/universe/systems/{system_id}/")
    constellation = esi_get(f"/universe/constellations/{system['constellation_id']}/")
    return {"kind": kind, "id": place_id, "name": name, "system_id": system_id,
            "region_id": constellation["region_id"]}


# ID -> name for showing our own orders and sales
def get_names(db, ids):
    names = {}
    for row in db.execute("SELECT id, name FROM names"):
        names[row["id"]] = row["name"]

    new_ids = sorted(set(ids) - set(names))
    for one, name in lookup_names(new_ids).items():
        names[one] = name
        db.execute("INSERT OR REPLACE INTO names VALUES (?, ?)", (one, name))
    return names


# --- PRICES ---

market_orders = {}    # (region, item) -> every open order, read once per run


def get_market_orders(region_id, type_id):
    key = (region_id, type_id)
    if key not in market_orders:
        market_orders[key] = esi_get_all(f"/markets/{region_id}/orders/",
                                         order_type="all", type_id=type_id)
    return market_orders[key]


def read_price(db, place, item, now, problems):
    price = {"name": item["name"], "sell": None, "sell_units": 0, "buy": None, "buy_units": 0}
    try:
        orders = get_market_orders(place["region_id"], item["id"])
        update_history(db, place["region_id"], item["id"], f"{item['name']} at {place['name']}", now, problems)
        price.update(best_prices(orders, place))
        db.execute("INSERT OR REPLACE INTO readings VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (now, place["id"], item["id"], price["sell"], price["sell_units"],
                    price["buy"], price["buy_units"]))
    except CCP_ERRORS as error:
        problems.append(f"{item['name']} at {place['name']}: {error}")
    return price


# Sell = the cheapest sell order at the place.
# Buy  = the highest buy order someone at the place can sell to.
def best_prices(orders, place):
    sells = []
    buys = []
    for order in orders:
        if order["is_buy_order"]:
            if buy_order_reaches(order, place):
                buys.append(order)
        elif is_at_place(order, place):
            sells.append(order)

    best = {"sell": None, "sell_units": 0, "buy": None, "buy_units": 0}
    if len(sells) > 0:
        best["sell"] = min(order["price"] for order in sells)
        best["sell_units"] = units_at_price(sells, best["sell"])
    if len(buys) > 0:
        best["buy"] = max(order["price"] for order in buys)
        best["buy_units"] = units_at_price(buys, best["buy"])
    return best


def is_at_place(order, place):
    if place["kind"] == "station":
        is_there = order["location_id"] == place["id"]
    else:
        is_there = order["system_id"] == place["system_id"]
    return is_there


# A buy order can reach further than the station it was placed in.
# Orders in other systems that reach by a number of jumps are not counted.
def buy_order_reaches(order, place):
    if place["kind"] == "station" and order["location_id"] == place["id"]:
        reaches = True
    elif order["system_id"] == place["system_id"]:
        # same system: a station-only order buys in its own station and nowhere else
        reaches = place["kind"] == "system" or order["range"] != "station"
    else:
        reaches = order["range"] == "region"
    return reaches


def units_at_price(orders, price):
    units = 0
    for order in orders:
        if order["price"] == price:
            units += order["volume_remain"]
    return units


# CCP keeps one line a day per item and region: average, high, low and volume.
# A new line comes out once a day, so only ask when yesterday's is missing.
def update_history(db, region_id, type_id, label, now, problems):
    newest = db.execute("SELECT MAX(day) FROM daily_history WHERE region_id = ? AND type_id = ?",
                        (region_id, type_id)).fetchone()[0]
    yesterday = (utc(now) - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    is_missing = newest is None or newest < yesterday

    if is_missing:
        try:
            days = esi_get(f"/markets/{region_id}/history/", type_id=type_id)
        except CCP_ERRORS as error:
            problems.append(f"{label}: no daily history ({error})")
            days = []
        for day in days:
            db.execute("INSERT OR REPLACE INTO daily_history VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (region_id, type_id, day["date"], day["average"], day["highest"],
                        day["lowest"], day["volume"], day["order_count"]))


# --- LOGIN ---
# Logging in happens on CCP's own page in the browser, so JitaWatch never sees
# a password. CCP sends back a code, the code is swapped for a token, and the
# token is kept in LOGIN_FILE so the login only has to be done once.

def read_login():
    login = None
    if LOGIN_FILE.exists():
        login = json.loads(LOGIN_FILE.read_text())
    return login


# Written to a new file and swapped in, readable only by you
def save_login(login):
    LOGIN_FILE.parent.mkdir(parents=True, exist_ok=True)
    new_file = LOGIN_FILE.with_name(LOGIN_FILE.name + ".new")
    new_file.write_text(json.dumps(login, indent=1))
    new_file.chmod(0o600)
    os.replace(new_file, LOGIN_FILE)


def log_in(client_id):
    # 1. Open CCP's login page in the browser
    verifier = url_safe(secrets.token_bytes(32))
    state = secrets.token_urlsafe(16)
    page = LOGIN_URL + "?" + urllib.parse.urlencode({
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": CALLBACK_URL,
        "scope": " ".join(SCOPES),
        "state": state,
        "code_challenge": url_safe(hashlib.sha256(verifier.encode()).digest()),
        "code_challenge_method": "S256",
    })
    print("Opening CCP's login page. If no browser opens, go to:")
    print(page)
    print()
    webbrowser.open(page)

    # 2. Wait for CCP to send the browser back here with a code
    code = wait_for_code(state)

    # 3. Swap the code for a token
    try:
        tokens = post_form(TOKEN_URL, {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": client_id,
            "code_verifier": verifier,
        })
    except urllib.error.HTTPError as error:
        sys.exit(f"CCP refused the login code: {why_refused(error)}")

    # 4. The middle part of the token says which pilot it is for
    part = tokens["access_token"].split(".")[1]
    pilot = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))

    # 5. Keep the login
    login = {
        "client_id": client_id,
        "character_id": int(pilot["sub"].rsplit(":", 1)[1]),
        "name": pilot.get("name"),
        "refresh_token": tokens["refresh_token"],
    }
    save_login(login)
    print(f"{login['name']} is logged in. The login is kept in {LOGIN_FILE}.")


# Serves the one request CCP's page sends the browser back with
def wait_for_code(state):
    answer = {}

    class Callback(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            is_ours = self.path.startswith("/callback") and query.get("state", [""])[0] == state
            if is_ours and "code" in query:
                answer["code"] = query["code"][0]
                text = "Done. You can close this tab."
            else:
                answer["error"] = query.get("error_description", query.get("error", ["no code"]))[0]
                text = "No code came back: " + answer["error"]
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(text.encode())

        def log_message(self, *args):
            pass    # keep the terminal quiet

    with http.server.HTTPServer(("127.0.0.1", CALLBACK_PORT), Callback) as server:
        while len(answer) == 0:
            server.handle_request()

    if "code" not in answer:
        sys.exit("The login did not finish: " + answer["error"])
    return answer["code"]


# CCP hands out a new refresh token every time one is used, and the old one
# stops working. The new one is saved straight away.
def get_access_token(login):
    tokens = post_form(TOKEN_URL, {
        "grant_type": "refresh_token",
        "refresh_token": login["refresh_token"],
        "client_id": login["client_id"],
    })
    login["refresh_token"] = tokens.get("refresh_token", login["refresh_token"])
    save_login(login)
    return tokens["access_token"]


def post_form(url, fields):
    request = urllib.request.Request(
        url, data=urllib.parse.urlencode(fields).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as reply:
        return json.load(reply)


def url_safe(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


# --- OWN ORDERS AND SALES ---

# CCP refreshes own orders every 20 minutes and the wallet every hour.
# A read in between gets the same answer back.
def read_own(db, login, now, problems):
    token = ""
    try:
        token = get_access_token(login)
    except urllib.error.HTTPError as error:
        problems.append(f"{login['name']}'s login was refused ({why_refused(error)}). "
                        "Log in again with: jitawatch --login")
    if token != "":
        pilot_id = login["character_id"]
        corporation_id = esi_get(f"/characters/{pilot_id}/")["corporation_id"]
        read_own_orders(db, pilot_id, corporation_id, token, problems)
        read_own_transactions(db, pilot_id, corporation_id, token, problems)
        read_corporation_balance(db, corporation_id, token, problems)
        corporation = lookup_names([corporation_id]).get(corporation_id, "")
        save_state(db, "fetched", now)
        save_state(db, "character_id", pilot_id)
        save_state(db, "corporation_id", corporation_id)
        save_state(db, "corporation", corporation)
        save_state(db, "problems", json.dumps(problems))


def read_own_orders(db, pilot_id, corporation_id, token, problems):
    orders = []
    is_corporation_read = False
    is_pilot_read = False

    try:
        for order in esi_get_all(f"/corporations/{corporation_id}/orders/", token):
            orders.append(("corp", order))
        is_corporation_read = True
    except urllib.error.HTTPError as error:
        problems.append(f"the corporation's orders weren't given: {why_refused(error)}")

    try:
        for order in esi_get(f"/characters/{pilot_id}/orders/", token):
            if not order.get("is_corporation"):
                orders.append(("pilot", order))
            elif not is_corporation_read:
                orders.append(("corp", order))
            else:
                pass    # placed for the corporation: already in its list
        is_pilot_read = True
    except urllib.error.HTTPError as error:
        problems.append(f"the pilot's own orders weren't given: {why_refused(error)}")

    # Only a list that was read is replaced. When CCP times out on one,
    # the orders saved from the last read stay until the next one.
    if is_corporation_read:
        db.execute("DELETE FROM own_orders WHERE owner = 'corp'")
    if is_pilot_read:
        db.execute("DELETE FROM own_orders WHERE owner = 'pilot'")
    for owner, order in orders:
        db.execute("INSERT OR REPLACE INTO own_orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (order["order_id"], owner, order["type_id"], order["region_id"],
                    order["location_id"], int(bool(order.get("is_buy_order"))),
                    order["price"], order["volume_remain"], order["volume_total"],
                    order["issued"]))


def read_own_transactions(db, pilot_id, corporation_id, token, problems):
    try:
        for division in range(1, WALLET_DIVISIONS + 1):
            path = f"/corporations/{corporation_id}/wallets/{division}/transactions/"
            for transaction in esi_get(path, token):
                save_transaction(db, "corp", division, transaction)
    except urllib.error.HTTPError as error:
        problems.append(f"the corporation's wallet wasn't given: {why_refused(error)}")

    try:
        for transaction in esi_get(f"/characters/{pilot_id}/wallet/transactions/", token):
            # the pilot's list also has what the pilot traded for the corporation
            if transaction.get("is_personal", True):
                save_transaction(db, "pilot", 0, transaction)
            else:
                save_transaction(db, "corp", 0, transaction)
    except urllib.error.HTTPError as error:
        problems.append(f"the pilot's own wallet wasn't given: {why_refused(error)}")


# The ISK in the corporation's wallet, all divisions together. When it isn't
# given, the balance from the last read stays.
def read_corporation_balance(db, corporation_id, token, problems):
    try:
        divisions = esi_get(f"/corporations/{corporation_id}/wallets/", token)
        save_state(db, "corporation_balance", sum(division["balance"] for division in divisions))
    except urllib.error.HTTPError as error:
        problems.append(f"the corporation's balance wasn't given: {why_refused(error)}")


# A transaction already saved is left alone
def save_transaction(db, owner, division, transaction):
    db.execute("INSERT OR IGNORE INTO transactions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
               (transaction["transaction_id"], owner, division, transaction["date"],
                transaction["type_id"], transaction["location_id"], transaction["unit_price"],
                transaction["quantity"], int(bool(transaction["is_buy"]))))


def read_state(db):
    state = {}
    for row in db.execute("SELECT key, value FROM account_state"):
        state[row["key"]] = row["value"]
    return state


def save_state(db, key, value):
    db.execute("INSERT OR REPLACE INTO account_state VALUES (?, ?)", (key, str(value)))


# What the widget shows under the prices
def build_own_view(db, login, now, problems):
    state = read_state(db)
    orders = db.execute("SELECT * FROM own_orders ORDER BY is_buy, type_id, price").fetchall()
    sales = db.execute("SELECT * FROM transactions ORDER BY at DESC LIMIT ?",
                       (SALES_PRINTED,)).fetchall()

    ids = []
    for row in orders + sales:
        ids.append(row["type_id"])
        ids.append(row["location_id"])
    names = get_names(db, ids)

    shown_orders = []
    for order in orders:
        item_name = names.get(order["type_id"], "an item")
        beaten = None
        best_buy = None
        market_sale = None
        try:
            orders_on_market = get_market_orders(order["region_id"], order["type_id"])
            beaten = beaten_by(order, orders_on_market)
            best_buy = best_buy_at(order, orders_on_market)
            update_history(db, order["region_id"], order["type_id"], item_name, now, problems)
            market_sale = last_market_sale(db, order, best_buy)
        except CCP_ERRORS as error:
            problems.append(f"{item_name}: the market wasn't read ({error})")
        our_sale = last_our_sale(db, order)
        shown_orders.append({
            "owner": order["owner"],
            "name": item_name,
            "where": names.get(order["location_id"], "a structure"),
            "is_buy": bool(order["is_buy"]),
            "price": order["price"],
            "left": order["volume_remain"],
            "total": order["volume_total"],
            "issued": order["issued"],
            "beaten_by": beaten,
            "best_buy": best_buy,
            "our_sale": our_sale,
            "our_days": days_since(our_sale["at"][:10] if our_sale else None, now),
            "market_sale": market_sale,
            "market_days": days_since(market_sale["day"] if market_sale else None, now),
        })

    shown_sales = []
    for sale in sales:
        shown_sales.append({
            "owner": sale["owner"],
            "at": sale["at"],
            "name": names.get(sale["type_id"], "an item"),
            "where": names.get(sale["location_id"], "a structure"),
            "price": sale["unit_price"],
            "quantity": sale["quantity"],
            "is_buy": bool(sale["is_buy"]),
        })

    balance = state.get("corporation_balance")
    return {
        "pilot": login["name"],
        "corporation": state.get("corporation", ""),
        "corporation_balance": None if balance is None else float(balance),
        "read": int(state.get("fetched", 0)),
        "orders": shown_orders,
        "sales": shown_sales,
        "sold_days": sold_by_day(db, now),
        "problems": json.loads(state.get("problems", "[]")),
    }


# The price that beats our order at its own station: a cheaper sell order, or a
# higher buy order. None when ours is the best one there.
def beaten_by(order, orders_on_market):
    rivals = []
    for other in orders_on_market:
        is_same_station = other["location_id"] == order["location_id"]
        is_same_side = bool(other["is_buy_order"]) == bool(order["is_buy"])
        if is_same_station and is_same_side and other["order_id"] != order["order_id"]:
            rivals.append(other["price"])

    beaten = None
    if len(rivals) > 0:
        if order["is_buy"] and max(rivals) > order["price"]:
            beaten = max(rivals)
        elif not order["is_buy"] and min(rivals) < order["price"]:
            beaten = min(rivals)
    return beaten


# Our last sale of the item (purchase, for a buy order): when, at what, how many.
# None when not in the kept transactions.
def last_our_sale(db, order):
    row = db.execute("SELECT at, unit_price, quantity FROM transactions WHERE type_id = ? AND is_buy = ? "
                     "ORDER BY at DESC LIMIT 1", (order["type_id"], order["is_buy"])).fetchone()
    sale = None
    if row is not None:
        sale = {"at": row["at"], "price": row["unit_price"], "quantity": row["quantity"]}
    return sale


# The last day the market bought the item from a seller: the last day in the
# order's region whose top price stood clear of today's best buy order at its
# station. For a buy order: the last day it traded at all. None when not in the
# kept history.
def last_market_sale(db, order, best_buy):
    floor = 0
    if not order["is_buy"] and best_buy is not None:
        floor = best_buy * PAID_A_SELLER
    row = db.execute("SELECT day, highest, volume FROM daily_history WHERE region_id = ? AND type_id = ? "
                     "AND volume > 0 AND highest > ? ORDER BY day DESC LIMIT 1",
                     (order["region_id"], order["type_id"], floor)).fetchone()
    sale = None
    if row is not None:
        sale = {"day": row["day"], "highest": row["highest"], "volume": row["volume"]}
    return sale


# Whole days from a date ("2026-12-21") to today, UTC. CCP's daily history ends
# yesterday, so a market day is at least 1 old.
def days_since(day, now):
    days = None
    if day is not None:
        days = (utc(now).date() - datetime.date.fromisoformat(day)).days
    return days


# The highest buy order someone at our order's station can sell to
def best_buy_at(order, orders_on_market):
    system_id = None
    for other in orders_on_market:
        if other["location_id"] == order["location_id"]:
            system_id = other["system_id"]
    place = {"kind": "station", "id": order["location_id"], "system_id": system_id}
    buys = []
    for other in orders_on_market:
        if other["is_buy_order"] and buy_order_reaches(other, place):
            buys.append(other["price"])
    best = None
    if len(buys) > 0:
        best = max(buys)
    return best


# ISK sold in each of the last few days, today first, with what sold: one line
# per item, largest first. An EVE day runs from one downtime to the next.
def sold_by_day(db, now):
    today = utc(now).replace(hour=DOWNTIME_HOUR, minute=0, second=0, microsecond=0)
    if today.timestamp() > now:
        today = today - datetime.timedelta(days=1)    # not downtime yet today

    days = []
    for back in range(DAYS_SHOWN):
        start = today - datetime.timedelta(days=back)
        end = start + datetime.timedelta(days=1)
        sold = db.execute(
            "SELECT SUM(unit_price * quantity) FROM transactions "
            "WHERE is_buy = 0 AND at >= ? AND at < ?",
            (start.strftime(TIME_FORMAT), end.strftime(TIME_FORMAT))).fetchone()[0]
        days.append({"from": start.strftime(TIME_FORMAT), "sold": round(sold or 0, 2),
                     "sales": sales_between(db, start, end)})

    ids = []
    for day in days:
        for sale in day["sales"]:
            ids.append(sale["type_id"])
    names = get_names(db, ids)
    for day in days:
        for sale in day["sales"]:
            sale["name"] = names.get(sale["type_id"], "an item")
    return days


# Our sales from start to end, added up per item, largest first
def sales_between(db, start, end):
    rows = db.execute(
        "SELECT type_id, SUM(quantity) AS units, SUM(unit_price * quantity) AS isk FROM transactions "
        "WHERE is_buy = 0 AND at >= ? AND at < ? GROUP BY type_id ORDER BY isk DESC",
        (start.strftime(TIME_FORMAT), end.strftime(TIME_FORMAT))).fetchall()
    sales = []
    for row in rows:
        sales.append({"type_id": row["type_id"], "quantity": row["units"], "isk": round(row["isk"], 2)})
    return sales


# --- ONE RUN ---

def read_market():
    now = int(time.time())
    problems = []
    locations = []
    own = None

    # 1. Read the config and the kept login
    config = read_config(problems)
    login = read_login()

    db = open_database()
    try:
        # 2. Find the items and places by name
        items = find_items(db, config["items"], problems)
        places = find_places(db, config["locations"], problems)

        # 3. Read the prices at each place
        for place in places:
            prices = []
            for item in items:
                prices.append(read_price(db, place, item, now, problems))
            locations.append({"name": place["name"], "kind": place["kind"], "items": prices})

        # 4. Read our own orders and sales, if a pilot is logged in
        if login is not None:
            own_problems = []
            read_own(db, login, now, own_problems)
            own = build_own_view(db, login, now, problems)
            if len(own_problems) > 0:
                own["problems"] = own_problems

        # 5. Drop what is too old to keep
        forget_old(db, now)
    except CCP_ERRORS as error:
        problems.append(f"CCP's market data couldn't be reached: {error}")
    finally:
        db.commit()
        db.close()

    return {
        "updated": utc(now).strftime(TIME_FORMAT),
        "locations": locations,
        "account": own,
        "problems": problems,
    }


# Written to a new file and swapped in, so the widget never reads half a file
def save_for_widget(market):
    new_file = WIDGET_FILE.with_name(WIDGET_FILE.name + ".new")
    new_file.write_text(json.dumps(market, indent=1))
    os.replace(new_file, WIDGET_FILE)


def print_market(market):
    for place in market["locations"]:
        print(place["name"])
        for item in place["items"]:
            sell = "-" if item["sell"] is None else f"{item['sell']:,.2f}"
            buy = "-" if item["buy"] is None else f"{item['buy']:,.2f}"
            print(f"  {item['name']:<28} sell {sell:>14}   buy {buy:>14}")

    own = market["account"]
    if own is not None:
        print()
        print(f"{own['corporation']} and {own['pilot']}")
        if own["corporation_balance"] is not None:
            print(f"Corp Wallet: {own['corporation_balance']:,.2f} ISK")
        print("Open orders")
        for order in own["orders"]:
            side = "buy " if order["is_buy"] else "sell"
            beaten = "" if order["beaten_by"] is None else f"   beaten by {order['beaten_by']:,.2f}"
            print(f"  {order['owner']:<5} {side} {order['name']:<22} {order['price']:>14,.2f} "
                  f"{order['left']:>12,} of {order['total']:,}{beaten}")
        print("Sold since downtime")
        for day in own["sold_days"]:
            print(f"  {day['from'][:10]} {day['sold']:>18,.0f} ISK")
        print("Latest sales and purchases")
        for sale in own["sales"]:
            side = "bought" if sale["is_buy"] else "sold  "
            print(f"  {sale['at']} {sale['owner']:<5} {side} {sale['quantity']:>12,} "
                  f"{sale['name']:<22} at {sale['price']:,.2f}")
        for problem in own["problems"]:
            print(f"! {problem}")

    for problem in market["problems"]:
        print(f"! {problem}")


def main():
    command = sys.argv[1] if len(sys.argv) > 1 else ""

    if command == "--login":
        config = read_config([])
        if config["client id"] == "":
            sys.exit(f"Put your Client ID in {CONFIG_FILE} first. The README shows how to get one.")
        else:
            log_in(config["client id"])

    elif command == "--logout":
        LOGIN_FILE.unlink(missing_ok=True)
        print("Logged out.")

    elif command == "" or command == "--print":
        DATA_FOLDER.mkdir(parents=True, exist_ok=True)
        # One run at a time. Two at once would both use the kept login,
        # and CCP only takes it once.
        with open(LOCK_FILE, "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            market = read_market()
            save_for_widget(market)
        if command == "--print":
            print_market(market)

    else:
        sys.exit("Usage: jitawatch [--print | --login | --logout]")


if __name__ == "__main__":
    main()
