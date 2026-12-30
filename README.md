# **JitaWatch**

**JitaWatch** is a market widget (Plasmoid) for the KDE Plasma 6 desktop that keeps EVE Online prices in view while you do something else.

Pick the items and the stations you care about and it shows the best Sell and best Buy price for each one, refreshed every five minutes. Log a pilot in and it adds your own open orders and what you sold each day.

Its style is borrowed from [NovaWeather](https://github.com/carycourson/NovaWeather).

<img src="screenshot.png" alt="JitaWatch on the desktop" width="260">

## 🌟 Features

* Best Sell and Best Buy: The cheapest sell order and the highest buy order for every item on your list, at a station or across a whole system.

* No Login for Prices: Prices come from CCP's public API (ESI). You only log in if you want your own orders and sales.

* Corp Wallet: The ISK in your corporation's wallet, all seven divisions together.

* Your Open Orders: Price (in thousands) and units left for your corporation's orders and your own. A price turns orange with an arrow (▼ or ▲) when someone at the same station has beaten it. Days shows how long since you last sold the item, then how long since anyone in the region last bought it from a seller (ours/market). Hover over an order for the full name, the full price, the best buy order and the sales behind those two numbers.

* Sold Since Downtime: ISK sold per day for the last seven days. A day runs from one downtime to the next, so the top line is today so far. Hover over a day to see what sold, largest first.

* 90 Day History: Every reading is saved to a SQLite database you can chart or query yourself.

* One Config File: Items, locations and login are in a single text file. Right-click the widget and choose Edit Config.

* Click-to-Refresh: Instant update by clicking the station header.

* Custom Design: Semi-transparent dark background (0.70 opacity) in the style of NovaWeather.

## 🛠️ Prerequisites

* KDE Plasma 6

* Python 3.8 or newer. No extra packages needed.

* systemd (runs the five minute timer)

* An EVE Online account, only if you want your own orders and sales.

## 📦 Installation

1. Download [JitaWatch.zip](https://github.com/carycourson/JitaWatch/releases/latest/download/JitaWatch.zip) from the latest release.

2. Unzip it.

```
unzip JitaWatch.zip
```

3. Run the installer.

```
cd JitaWatch
./install.sh
```

4. Right-click the desktop and choose Enter Edit Mode.

5. Click Add Widgets, search for JitaWatch, and drag it onto the desktop.

The widget starts with the eight minerals at the Amarr trade hub. Change that in the next section.

**Updating**

1. Download the latest [JitaWatch.zip](https://github.com/carycourson/JitaWatch/releases/latest/download/JitaWatch.zip) and unzip it over the old copy.

```
unzip -o JitaWatch.zip
```

2. Run the installer again.

```
./install.sh
```

3. Restart the desktop so it loads the new widget.

```
systemctl --user restart plasma-plasmashell.service
```

## ⚙️ Configuration

Everything is in one file: `~/.config/jitawatch/config.txt`

1. Right-click the widget and choose Edit Config.

2. Change the lists.

3. Save. The widget picks up the change within five minutes, or right away if you click the station header.

```
[login]
client id =

[locations]
Jita IV - Moon 4 - Caldari Navy Assembly Plant
Amarr

[items]
Tritanium
Pyerite
Retriever
```

* [login]: Only needed for your own orders and sales. Leave it empty for prices only.

* [locations]: One station or whole system per line. Each one gets its own block in the widget.

* [items]: One item per line.

* Spelling: Names must be spelled the way the game spells them. A name the game doesn't know is listed in orange at the bottom of the widget.

* Notes: Lines starting with `#` are ignored.

## 🔑 Your Own Orders and Sales

This part is optional. It takes about five minutes and you only do it once.

1. Go to [developers.eveonline.com](https://developers.eveonline.com) and log in with your EVE account.

2. Create a new application. Any name will do.

3. Set the Callback URL to `http://localhost:8635/callback`

4. Enable these five scopes:

```
esi-markets.read_corporation_orders.v1
esi-wallet.read_corporation_wallets.v1
esi-markets.read_character_orders.v1
esi-wallet.read_character_wallet.v1
esi-characters.read_corporation_roles.v1
```

5. Save the application and copy its Client ID. The Client Secret is not used.

6. Right-click the widget, choose Edit Config, and paste the Client ID after `client id =`. Save.

7. Run the login.

```
jitawatch --login
```

8. CCP's login page opens in your browser. Pick the pilot and approve.

9. Click the station header on the widget. Your orders and sales appear under the prices.

**Good to know**

* You log in on CCP's own page. JitaWatch never sees your password.

* The login is kept in `~/.config/jitawatch/login.json`, readable only by you. Run `jitawatch --logout` to forget it.

* Corporation orders need the Accountant or Trader role. The corporation wallet needs Accountant or Junior Accountant. Without them you still get the pilot's own orders and sales.

* Anything CCP refuses is listed in orange at the bottom of the widget.

## 📈 Reading the Widget

* Sell: The cheapest sell order at the station. For a system, the cheapest anywhere in it.

* Buy: The highest buy order you could sell to from there. That counts orders at the station, orders elsewhere in the system that buy system-wide or wider, and region-wide orders. Orders in other systems that reach by a number of jumps are not counted.

* Millions: A price of a million or more is shortened. 13,000,000.00 shows as 13.00M.

* Time: The time under the station name is the last refresh. It turns orange if the prices are more than 15 minutes old.

* How fresh: CCP updates market orders every 5 minutes, your own orders every 20 minutes and your wallet every hour. Asking more often returns the same numbers.

## 💻 Commands

```
jitawatch            # read the market once (the timer does this for you)
jitawatch --print    # read the market once and print it
jitawatch --login    # log a pilot in
jitawatch --logout   # forget the login
```

## 🗃️ History

Everything is kept for 90 days in `~/.local/share/jitawatch/market.db` (SQLite).

* `readings`: Best Sell and best Buy, with the units on offer at each, for every item and location every five minutes.

* `daily_history`: CCP's own daily numbers for each item and region: average, highest, lowest, units traded and number of orders.

* `transactions`: Wallet transactions for the logged in pilot and corporation.

* `own_orders`: Your open orders as last read.

## 📂 File Structure

```
JitaWatch/
├── jitawatch.py               # Reads the market and saves it for the widget
├── install.sh                  # Installs the three parts below
├── README.md                   # This file
├── screenshot.png
├── systemd/
│   ├── jitawatch.service      # Runs jitawatch.py once
│   └── jitawatch.timer        # Every five minutes
└── plasmoid/
    ├── metadata.json           # KDE Plugin Registration info
    └── contents/
        └── ui/
            └── main.qml        # Widget layout
```

## 🧹 Uninstall

1. Remove the widget from the desktop (Enter Edit Mode, hover over it, Remove).

2. Stop the timer.

```
systemctl --user disable --now jitawatch.timer
```

3. Delete the installed files.

```
rm ~/.local/bin/jitawatch
rm ~/.config/systemd/user/jitawatch.service ~/.config/systemd/user/jitawatch.timer
rm -rf ~/.local/share/plasma/plasmoids/com.scott.jitawatch
```

4. Delete your config and history, if you don't want them any more.

```
rm -rf ~/.config/jitawatch ~/.local/share/jitawatch
```

## 📄 License

This project is licensed under the **GPL-2.0+** License. Feel free to fork, modify, and share!

EVE Online is a trademark of CCP hf. JitaWatch is not affiliated with or endorsed by CCP.
