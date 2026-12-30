import QtQuick 2.15
import QtQuick.Layouts 1.15
import org.kde.plasma.plasmoid 2.0
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.components 3.0 as PlasmaComponents
import org.kde.plasma.plasma5support 2.0 as P5Support

PlasmoidItem {
    id: root

    // --- CONFIGURATION ---
    Plasmoid.backgroundHints: "NoBackground"
    preferredRepresentation: fullRepresentation

    // jitawatch.py writes this file every five minutes
    readonly property string readCommand: "cat \"$HOME/.local/share/jitawatch/current.json\""
    // Runs jitawatch.py now instead of waiting for the timer
    readonly property string fetchCommand: "systemctl --user start jitawatch.service"
    // Opens the config in the default text editor
    readonly property string editCommand: "xdg-open \"$HOME/.config/jitawatch/config.txt\""
    // The time turns orange when the prices are older than this
    readonly property int staleMinutes: 15

    // --- RIGHT-CLICK MENU ---
    Plasmoid.contextualActions: [
        PlasmaCore.Action {
            text: "Edit Config"
            icon.name: "document-edit"
            onTriggered: shell.connectSource(root.editCommand)
        }
    ]

    // --- STATE ---
    property var places: []
    property var problems: []
    // Own orders and sales. Stays null when no pilot is logged in.
    property var account: null
    property string accountReadText: "--:--"
    property string updatedText: "--:--"
    property bool isStale: false
    property string status: "Loading..."

    // --- DATA ---
    P5Support.DataSource {
        id: shell
        engine: "executable"
        connectedSources: []
        onNewData: function(source, data) {
            disconnectSource(source);
            if (source === root.readCommand) {
                root.show(data["stdout"]);
            } else {
                root.reload();
            }
        }
    }

    function reload() {
        shell.connectSource(readCommand);
    }

    function fetchNow() {
        root.updatedText = "Refreshing...";
        shell.connectSource(fetchCommand);
    }

    function show(text) {
        var read = null;
        try {
            read = JSON.parse(text);
        } catch (e) {
            read = null;
        }
        if (read === null) {
            root.places = [];
            root.problems = [];
            root.account = null;
            root.status = "No market data yet";
        } else {
            root.places = read.locations || [];
            root.account = read.account || null;
            root.problems = (read.problems || []).concat(root.account ? (root.account.problems || []) : []);
            root.accountReadText = root.account ? formatTime(new Date(root.account.read * 1000)) : "--:--";
            root.status = root.places.length === 0 ? "Nothing on the watch list" : "";
            var at = new Date(read.updated);
            root.updatedText = formatTime(at);
            root.isStale = (Date.now() - at.getTime()) > staleMinutes * 60 * 1000;
        }
    }

    // --- HELPERS ---
    function formatTime(date) {
        var h = date.getHours();
        var m = date.getMinutes();
        var ampm = h >= 12 ? 'pm' : 'am';
        h = h % 12;
        h = h ? h : 12;
        return h + ':' + (m < 10 ? '0' + m : m) + ' ' + ampm;
    }

    // 13,000,000.00 -> "13.00M"
    function formatPrice(value) {
        if (value === null || value === undefined) return "--";
        var n = Number(value);
        if (Math.abs(n) >= 1e6) {
            return (n / 1e6).toLocaleString(Qt.locale("en_US"), 'f', 2) + "M";
        }
        return n.toLocaleString(Qt.locale("en_US"), 'f', 2);
    }

    // Our orders' prices in thousands, to four figures: 3,275,000 -> "3,275K",
    // 287,500 -> "287.5K", 17,500 -> "17.5K", 395 -> "0.395K". Up to 100 they stay
    // as they are, so a mineral reads "3.24", not "0.00324K".
    readonly property real thousandsFrom: 100
    function formatThousands(value) {
        if (value === null || value === undefined) return "--";
        if (Number(value) <= root.thousandsFrom) {
            return Number(value).toLocaleString(Qt.locale("en_US"), 'f', 2);
        }
        var k = Number(value) / 1e3;
        var decimals = 0;
        if (k > 0 && k < 1000) {
            decimals = Math.max(0, 3 - Math.floor(Math.log(k) / Math.LN10));
        }
        var text = k.toLocaleString(Qt.locale("en_US"), 'f', decimals);
        if (decimals > 0) {
            text = text.replace(/\.?0+$/, "");
        }
        return text + "K";
    }

    // 3275000 -> "3,275,000.00", for the tooltips
    function fullPrice(value) {
        if (value === null || value === undefined) return "--";
        return Number(value).toLocaleString(Qt.locale("en_US"), 'f', 2);
    }

    // "2026-12-21" or "2026-12-21T03:32:08Z" -> "Dec 21", the UTC day as written
    // (a Date would move it to the local day)
    function utcDay(text) {
        var months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
        return months[Number(text.substring(5, 7)) - 1] + " " + text.substring(8, 10);
    }

    // The tooltip under an open order's name: its price, our last sale, the market's
    function orderDetails(order) {
        var lines = [];
        lines.push("Price " + root.fullPrice(order.price) + ", " + order.left + " of " + order.total + " left");
        if (order.beaten_by !== null) {
            lines.push((order.is_buy ? "Higher buyer at " : "Cheaper seller at ") + root.fullPrice(order.beaten_by));
        }
        if (!order.is_buy) {
            lines.push("Best buy order here: " + root.fullPrice(order.best_buy));
        }
        var ours = order.is_buy ? "Our last purchase: " : "Our last sale: ";
        if (order.our_sale) {
            lines.push(ours + root.utcDay(order.our_sale.at) + ", " + order.our_sale.quantity
                       + " at " + root.fullPrice(order.our_sale.price));
        } else {
            lines.push(ours + "none in 90 days");
        }
        if (order.market_sale && order.is_buy) {
            lines.push("Market: last traded " + root.utcDay(order.market_sale.day));
        } else if (order.market_sale) {
            lines.push("Market: " + root.utcDay(order.market_sale.day) + ", high "
                       + root.fullPrice(order.market_sale.highest) + " over today's best buy");
        } else {
            lines.push("Market: no day over today's best buy in 90 days");
        }
        return lines.join("\n");
    }

    // The tooltip on a day's line: what sold, largest first, as a table so the
    // ISK, the names and the units line up. Past the first few, the rest are
    // added up on one line.
    readonly property int salesListed: 15
    function dayDetails(day) {
        var sales = day.sales || [];
        var rows = [];
        var restIsk = 0;
        for (var i = 0; i < sales.length; i++) {
            if (i < root.salesListed) {
                rows.push(root.saleRow(root.formatShort(sales[i].isk), root.escaped(root.shortName(sales[i].name)),
                                       "\u00d7" + root.formatUnits(sales[i].quantity)));
            } else {
                restIsk += sales[i].isk;
            }
        }
        if (sales.length > root.salesListed) {
            rows.push(root.saleRow(root.formatShort(restIsk), "and " + (sales.length - root.salesListed) + " more items", ""));
        }
        var text = "Nothing sold";
        if (rows.length > 0) {
            text = "<table cellspacing='0' cellpadding='0'>" + rows.join("") + "</table>";
        }
        return text;
    }

    // Every cell in the style's nowrap: Qt's tooltip text ignores the nowrap attribute, and squeezed
    // figures then broke a character to a line
    function saleRow(isk, name, units) {
        return "<tr><td align='right' style='white-space:nowrap'>" + isk + "</td><td style='white-space:nowrap'>&nbsp;&nbsp;" + name
               + "</td><td align='right' style='white-space:nowrap'>&nbsp;&nbsp;" + units + "</td></tr>";
    }

    // Long names cut short, so a row fits the tooltip's width
    readonly property int nameChars: 34
    function shortName(name) {
        return name.length > root.nameChars ? name.substring(0, root.nameChars - 1).trim() + "\u2026" : name;
    }

    // Units in full below 100,000; above, short like the ISK ("49.7M")
    readonly property int fullUnitsBelow: 100000
    function formatUnits(units) {
        return units < root.fullUnitsBelow ? units.toLocaleString(Qt.locale("en_US"), 'f', 0) : root.formatShort(units);
    }

    // Item names go into the tooltip's table as text, not markup, and on one line
    // (the table otherwise breaks a long name at a space)
    function escaped(text) {
        return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/ /g, "&nbsp;");
    }

    // Days since our last sale / since the market last bought from a seller: "3/1", "--/6"
    function formatDays(ours, market) {
        var left = (ours === null || ours === undefined) ? "--" : ours;
        var right = (market === null || market === undefined) ? "--" : market;
        return left + "/" + right;
    }

    // 12,345,678 -> "12.3M" and 12,345 -> "12K", for units and ISK totals
    function formatShort(value) {
        if (value === null || value === undefined) return "--";
        var n = Number(value);
        if (n >= 1e6) return (n / 1e6).toLocaleString(Qt.locale("en_US"), 'f', 1) + "M";
        if (n >= 1e3) return (n / 1e3).toFixed(0) + "K";
        return n.toFixed(0);
    }

    // The whole balance without cents, with the separators of the computer's own locale
    function formatBalance(value) {
        if (value === null || value === undefined) return "--";
        return Math.floor(Number(value)).toLocaleString(Qt.locale(), 'f', 0);
    }

    // "Mon" and "Dec 14" go in separate columns so the dates line up
    function dayName(stamp) {
        return Qt.formatDate(new Date(stamp), "ddd");
    }

    function dayDate(stamp) {
        return Qt.formatDate(new Date(stamp), "MMM dd");
    }

    // "Jita IV - Moon 4 - Caldari Navy Assembly Plant" -> "Caldari Navy Assembly Plant"
    function placeTitle(name) {
        var at = name.lastIndexOf(" - ");
        return at < 0 ? name : name.substring(at + 3);
    }

    // ...and "Jita IV - Moon 4" for the line under it
    function placeWhere(place) {
        var at = place.name.lastIndexOf(" - ");
        return at < 0 ? (place.kind === "system" ? "System" : "") : place.name.substring(0, at);
    }

    Component.onCompleted: reload()
    Timer { interval: 60 * 1000; running: true; repeat: true; onTriggered: reload() }

    // --- UI ---

    compactRepresentation: PlasmaComponents.Label {
        text: "ISK"
        font.pixelSize: 24
        Layout.minimumWidth: 50
    }

    fullRepresentation: Item {
        Layout.preferredWidth: 240
        Layout.preferredHeight: bg.height

        Rectangle {
            id: bg
            width: parent.width
            height: content.height + 30
            color: "#000000"
            opacity: 0.70
            radius: 5

            Column {
                id: content
                width: 220
                spacing: 12
                y: 15
                anchors.horizontalCenter: parent.horizontalCenter

                // --- NOTHING TO SHOW ---
                PlasmaComponents.Label {
                    visible: root.places.length === 0
                    text: root.status
                    color: "white"; font.pixelSize: 14; font.family: "DejaVu Sans"
                    width: parent.width; wrapMode: Text.WordWrap
                }

                // --- PRICES (one block per station or system) ---
                Repeater {
                    model: root.places

                    delegate: Column {
                        width: content.width
                        spacing: 0

                        // --- HEADER (click to refresh) ---
                        MouseArea {
                            width: parent.width
                            height: header.implicitHeight
                            cursorShape: Qt.PointingHandCursor
                            onClicked: root.fetchNow()

                            ColumnLayout {
                                id: header
                                spacing: 0
                                width: parent.width

                                PlasmaComponents.Label {
                                    text: root.placeTitle(modelData.name)
                                    color: "white"; font.pixelSize: 14; font.family: "DejaVu Sans"
                                    Layout.fillWidth: true; wrapMode: Text.NoWrap; elide: Text.ElideRight
                                }
                                PlasmaComponents.Label {
                                    visible: text !== ""
                                    text: root.placeWhere(modelData)
                                    color: "#AAAAAA"; font.pixelSize: 12; font.family: "DejaVu Sans"
                                    Layout.fillWidth: true; wrapMode: Text.NoWrap; elide: Text.ElideRight
                                }
                                RowLayout {
                                    spacing: 6
                                    PlasmaComponents.Label {
                                        text: root.updatedText
                                        color: root.isStale ? "#FF9F00" : "#AAAAAA"
                                        font.pixelSize: 12; font.family: "DejaVu Sans"
                                    }
                                    PlasmaComponents.Label {
                                        text: "ESI"
                                        color: "#666666"; font.pixelSize: 10; font.family: "DejaVu Sans"
                                    }
                                }
                            }
                        }

                        Item { width: 1; height: 8 }

                        // --- COLUMN HEADS ---
                        RowLayout {
                            width: parent.width
                            spacing: 6
                            Item { Layout.fillWidth: true }
                            PlasmaComponents.Label {
                                text: "Sell"
                                color: "#AAAAAA"; font.pixelSize: 10; font.family: "DejaVu Sans"
                                Layout.preferredWidth: 70; horizontalAlignment: Text.AlignRight
                            }
                            PlasmaComponents.Label {
                                text: "Buy"
                                color: "#AAAAAA"; font.pixelSize: 10; font.family: "DejaVu Sans"
                                Layout.preferredWidth: 70; horizontalAlignment: Text.AlignRight
                            }
                        }

                        // --- ITEMS ---
                        Repeater {
                            model: modelData.items

                            delegate: RowLayout {
                                width: content.width
                                spacing: 6

                                PlasmaComponents.Label {
                                    text: modelData.name
                                    color: "white"; font.pixelSize: 12; font.family: "DejaVu Sans"
                                    Layout.fillWidth: true; wrapMode: Text.NoWrap; elide: Text.ElideRight
                                }
                                PlasmaComponents.Label {
                                    text: root.formatPrice(modelData.sell)
                                    color: "#FF9F00"; font.pixelSize: 12; font.family: "DejaVu Sans"
                                    Layout.preferredWidth: 70; horizontalAlignment: Text.AlignRight
                                }
                                PlasmaComponents.Label {
                                    text: root.formatPrice(modelData.buy)
                                    color: "#34C9F6"; font.pixelSize: 12; font.family: "DejaVu Sans"
                                    Layout.preferredWidth: 70; horizontalAlignment: Text.AlignRight
                                }
                            }
                        }
                    }
                }

                // --- DIVIDER ---
                Rectangle {
                    visible: root.account !== null && root.places.length > 0
                    width: content.width
                    height: 1
                    color: "#666666"
                }

                // --- OWN ORDERS AND SALES (only with a pilot logged in) ---
                Column {
                    visible: root.account !== null
                    width: content.width
                    spacing: 0

                    PlasmaComponents.Label {
                        text: root.account ? (root.account.corporation || root.account.pilot) : ""
                        color: "white"; font.pixelSize: 14; font.family: "DejaVu Sans"
                        width: parent.width; wrapMode: Text.NoWrap; elide: Text.ElideRight
                    }
                    PlasmaComponents.Label {
                        readonly property var balance: root.account ? root.account.corporation_balance : null
                        visible: balance !== null && balance !== undefined
                        text: "Corp Wallet: " + root.formatBalance(balance) + " ISK"
                        color: "white"; font.pixelSize: 12; font.family: "DejaVu Sans"
                        width: parent.width; wrapMode: Text.NoWrap; elide: Text.ElideRight
                    }
                    PlasmaComponents.Label {
                        text: root.account ? ("Orders and sales, " + root.account.pilot) : ""
                        color: "#AAAAAA"; font.pixelSize: 12; font.family: "DejaVu Sans"
                        width: parent.width; wrapMode: Text.NoWrap; elide: Text.ElideRight
                    }
                    PlasmaComponents.Label {
                        text: root.accountReadText
                        color: "#AAAAAA"; font.pixelSize: 12; font.family: "DejaVu Sans"
                    }

                    Item { width: 1; height: 8 }

                    // --- OPEN ORDERS (orange with an arrow = someone has a better price) ---
                    RowLayout {
                        width: parent.width
                        spacing: 6
                        PlasmaComponents.Label {
                            text: "Open orders"
                            color: "#AAAAAA"; font.pixelSize: 10; font.family: "DejaVu Sans"
                            Layout.fillWidth: true
                        }
                        PlasmaComponents.Label {
                            text: "Price"
                            color: "#AAAAAA"; font.pixelSize: 10; font.family: "DejaVu Sans"
                            Layout.preferredWidth: 64; horizontalAlignment: Text.AlignRight
                        }
                        PlasmaComponents.Label {
                            text: "Left"
                            color: "#AAAAAA"; font.pixelSize: 10; font.family: "DejaVu Sans"
                            Layout.preferredWidth: 40; horizontalAlignment: Text.AlignRight
                        }
                        PlasmaComponents.Label {
                            text: "Days"
                            color: "#AAAAAA"; font.pixelSize: 10; font.family: "DejaVu Sans"
                            Layout.preferredWidth: 34; horizontalAlignment: Text.AlignRight
                        }
                    }
                    PlasmaComponents.Label {
                        visible: root.account !== null && root.account.orders.length === 0
                        text: "None"
                        color: "white"; font.pixelSize: 12; font.family: "DejaVu Sans"
                    }
                    Repeater {
                        model: root.account ? root.account.orders : []

                        delegate: PlasmaCore.ToolTipArea {
                            width: content.width
                            height: orderRow.implicitHeight
                            mainText: (modelData.is_buy ? "Buy " : "") + modelData.name
                            subText: root.orderDetails(modelData)
                            textFormat: Text.PlainText

                            RowLayout {
                                id: orderRow
                                anchors.fill: parent
                                spacing: 6

                                PlasmaComponents.Label {
                                    text: (modelData.is_buy ? "Buy " : "") + modelData.name
                                    color: "white"; font.pixelSize: 12; font.family: "DejaVu Sans"
                                    Layout.fillWidth: true; wrapMode: Text.NoWrap; elide: Text.ElideRight
                                }
                                PlasmaComponents.Label {
                                    text: (modelData.beaten_by === null ? "" : (modelData.is_buy ? "▲ " : "▼ "))
                                          + root.formatThousands(modelData.price)
                                    color: modelData.beaten_by === null ? "white" : "#FF9F00"
                                    font.pixelSize: 12; font.family: "DejaVu Sans"
                                    Layout.preferredWidth: 64; horizontalAlignment: Text.AlignRight
                                }
                                PlasmaComponents.Label {
                                    text: root.formatShort(modelData.left)
                                    color: "#AAAAAA"; font.pixelSize: 12; font.family: "DejaVu Sans"
                                    Layout.preferredWidth: 40; horizontalAlignment: Text.AlignRight
                                }
                                PlasmaComponents.Label {
                                    text: root.formatDays(modelData.our_days, modelData.market_days)
                                    color: "#AAAAAA"; font.pixelSize: 12; font.family: "DejaVu Sans"
                                    Layout.preferredWidth: 34; horizontalAlignment: Text.AlignRight
                                }
                            }
                        }
                    }

                    Item { width: 1; height: 8 }

                    // --- SOLD SINCE DOWNTIME (one line per day, today first) ---
                    RowLayout {
                        width: parent.width
                        spacing: 6
                        PlasmaComponents.Label {
                            text: "Sold since downtime"
                            color: "#AAAAAA"; font.pixelSize: 10; font.family: "DejaVu Sans"
                            Layout.fillWidth: true
                        }
                        PlasmaComponents.Label {
                            text: "ISK"
                            color: "#AAAAAA"; font.pixelSize: 10; font.family: "DejaVu Sans"
                            Layout.preferredWidth: 76; horizontalAlignment: Text.AlignRight
                        }
                    }
                    Repeater {
                        model: root.account ? (root.account.sold_days || []) : []

                        delegate: PlasmaCore.ToolTipArea {
                            width: content.width
                            height: dayRow.implicitHeight
                            mainText: root.dayName(modelData.from) + " " + root.dayDate(modelData.from)
                                      + ": " + root.formatShort(modelData.sold) + " sold"
                            subText: root.dayDetails(modelData)
                            textFormat: Text.RichText

                            RowLayout {
                                id: dayRow
                                anchors.fill: parent
                                spacing: 6

                                PlasmaComponents.Label {
                                    text: root.dayName(modelData.from)
                                    color: "white"; font.pixelSize: 12; font.family: "DejaVu Sans"
                                    Layout.preferredWidth: 28
                                }
                                PlasmaComponents.Label {
                                    text: root.dayDate(modelData.from)
                                    color: "white"; font.pixelSize: 12; font.family: "DejaVu Sans"
                                    Layout.fillWidth: true; wrapMode: Text.NoWrap; elide: Text.ElideRight
                                }
                                PlasmaComponents.Label {
                                    text: root.formatShort(modelData.sold)
                                    color: "#FF9F00"; font.pixelSize: 12; font.family: "DejaVu Sans"
                                    Layout.preferredWidth: 76; horizontalAlignment: Text.AlignRight
                                }
                            }
                        }
                    }
                }

                // --- PROBLEMS (a misspelled name, CCP not answering) ---
                Repeater {
                    model: root.problems

                    delegate: PlasmaComponents.Label {
                        text: modelData
                        color: "#FF9F00"; font.pixelSize: 10; font.family: "DejaVu Sans"
                        width: content.width; wrapMode: Text.WordWrap
                    }
                }
            }
        }
    }
}
