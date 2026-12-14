"""
Cafe web app, serverless version.

    Customer -> Amazon API Gateway (HTTP API) -> AWS Lambda (this file) -> Amazon DynamoDB

One Lambda function serves the pages (home, menu, order confirmation, order
history), the css/images packaged with it, and a small JSON API. It replaces the
PHP app, the EC2 servers, the load balancer and the MariaDB database.

Configuration comes from Lambda environment variables (all optional):
    PRODUCT_TABLE     DynamoDB table with the menu            (default cafe-product)
    ORDER_TABLE       DynamoDB table with the orders          (default cafe-order)
    CURRENCY          currency symbol shown on pages          (default $)
    TIME_ZONE         time zone used for order timestamps     (default America/New_York)
    SHOW_SERVER_INFO  "true" shows region and function name   (default false)

Changes from the PHP app are marked "# CHANGE:".
"""
import base64
import html
import json
import mimetypes
import os
import urllib.parse
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

PRODUCT_TABLE = os.environ.get("PRODUCT_TABLE", "cafe-product")
ORDER_TABLE = os.environ.get("ORDER_TABLE", "cafe-order")
CURRENCY = os.environ.get("CURRENCY", "$")
TIME_ZONE = os.environ.get("TIME_ZONE", "America/New_York")
SHOW_SERVER_INFO = os.environ.get("SHOW_SERVER_INFO", "false").lower() == "true"

STATIC_DIR = Path(__file__).parent / "static"
BASE = "/cafe"
MAX_QUANTITY = 15  # same limit as the menu form in the PHP app
CENT = Decimal("0.01")

_resource = None


def _table(name):
    """Return a DynamoDB Table. boto3 is imported here so tests can run without it."""
    global _resource
    if _resource is None:
        import boto3

        _resource = boto3.resource("dynamodb")
    return _resource.Table(name)


# ---------------------------------------------------------------- data access


def _scan_all(table):
    """Scan a table, following pagination."""
    resp = table.scan()
    items = list(resp.get("Items", []))
    while "LastEvaluatedKey" in resp:
        resp = table.scan(ExclusiveStartKey=resp["LastEvaluatedKey"])
        items.extend(resp.get("Items", []))
    return items


def get_products():
    # CHANGE: replaces "SELECT ... FROM product a, product_group b" (MariaDB).
    items = _scan_all(_table(PRODUCT_TABLE))
    return sorted(items, key=lambda p: (int(p["product_group"]), int(p["id"])))


def get_orders():
    # CHANGE: replaces the three-table join in orderHistory.php. Each order item
    # holds its own line items, so no join is needed. Item 0 is the order counter.
    items = [o for o in _scan_all(_table(ORDER_TABLE)) if int(o["order_number"]) > 0]
    return sorted(items, key=lambda o: int(o["order_number"]), reverse=True)


def next_order_number():
    # CHANGE: replaces AUTO_INCREMENT. An atomic counter item (order_number 0)
    # hands out unique, increasing order numbers even for concurrent requests.
    resp = _table(ORDER_TABLE).update_item(
        Key={"order_number": 0},
        UpdateExpression="ADD last_order :one",
        ExpressionAttributeValues={":one": 1},
        ReturnValues="UPDATED_NEW",
    )
    return int(resp["Attributes"]["last_order"])


def now_string():
    try:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo(TIME_ZONE)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:  # unknown zone or no tz database: fall back to UTC
        return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


# ------------------------------------------------------------------- helpers


def esc(value):
    return html.escape(str(value), quote=True)


def money(value):
    return f"{CURRENCY}{Decimal(value).quantize(CENT):,.2f}"


def _json_default(value):
    if isinstance(value, Decimal):
        return float(value) if value % 1 else int(value)
    raise TypeError(f"not serializable: {type(value)}")


def html_response(body, status=200):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "text/html; charset=utf-8"},
        "body": body,
    }


def json_response(data, status=200):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(data, default=_json_default),
    }


def redirect(location):
    return {"statusCode": 302, "headers": {"Location": location}, "body": ""}


def static_response(kind, name):
    """Serve a packaged css or image file. Only plain file names are accepted."""
    # CHANGE: replaces Apache serving /var/www/html/cafe/css and /images.
    if Path(name).name != name or not name:
        return html_response(error_page("Not found"), 404)
    path = STATIC_DIR / kind / name
    if not path.is_file():
        return html_response(error_page("Not found"), 404)
    ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
    data = path.read_bytes()
    return {
        "statusCode": 200,
        "headers": {"Content-Type": ctype, "Cache-Control": "public, max-age=86400"},
        "body": base64.b64encode(data).decode("ascii"),
        "isBase64Encoded": True,
    }


# ---------------------------------------------------------------------- pages


def server_info_html():
    # CHANGE: the PHP app showed the EC2 instance IP and instance ID read from the
    # instance metadata service (and, because it asked for the wrong metadata paths,
    # printed "404 - Not Found"). Lambda has no instances, so this shows the region,
    # the function name and a per-execution-environment id instead.
    if not SHOW_SERVER_INFO:
        return ""
    region = os.environ.get("AWS_REGION", "unknown")
    function = os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "local")
    env_id = os.environ.get("AWS_LAMBDA_LOG_STREAM_NAME", "local")[-8:]
    sp = "&nbsp;" * 5
    return (
        "<hr>\n"
        '<div class="center">\n'
        "\t<h3>Server Information</h3>\n"
        f"\t<p>Region: {esc(region)}{sp}Function: {esc(function)}"
        f"{sp}Execution environment: {esc(env_id)}</p>\n"
        "</div>\n"
    )


def nav(active):
    links = [
        ("home", f"{BASE}/", "Home"),
        ("about", f"{BASE}/#aboutUs", "About Us"),
        ("contact", f"{BASE}/#contactUs", "Contact Us"),
        ("menu", f"{BASE}/menu", "Menu"),
        ("history", f"{BASE}/orderHistory", "Order History"),
    ]
    if active != "home":  # the PHP app only showed About/Contact on the home page
        links = [l for l in links if l[0] not in ("about", "contact")]
    anchors = []
    for key, href, label in links:
        css = ' class="active"' if key == active else ""
        anchors.append(f'<a href="{href}"{css}>{label}</a>')
    inner = "\n\t\t".join(anchors)
    return f'<div class="topnav">\n\t\t{inner}\n\t</div>'


COPYRIGHT = (
    '<div id="Copyright" class="center">\n'
    "\t<h5>&copy; 2020, Amazon Web Services, Inc. or its Affiliates. "
    "All rights reserved.</h5>\n</div>"
)


def page(title, body, active, extra_css=False, script=""):
    menu_css = f'<link rel="stylesheet" href="{BASE}/css/menu.css">\n' if extra_css else ""
    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<title>{title}</title>
<link rel="stylesheet" href="{BASE}/css/styles.css">
{menu_css}</head>

<body class="bodyStyle">

\t<div id="header" class="mainHeader">
\t\t<hr>
\t\t<div class="center">Caf&eacute;</div>
\t</div>
\t<br>
{server_info_html()}\t<hr>
\t{nav(active)}
\t<hr>
{body}
\t<br>
\t{COPYRIGHT}
{script}
</body>
</html>
"""


def error_page(message):
    body = f'<br><p class="center">{esc(message)}</p>'
    return page("Caf&eacute;", body, active="")


def home_page():
    body = """\t<div id="mainContent">
\t\t<div id="mainPictures" class="center">
\t\t\t<table>
\t\t\t\t<tr>
\t\t\t\t\t<td><img src="/cafe/images/Coffee-and-Pastries.jpg" height=auto width="490"></td>
\t\t\t\t\t<td><img src="/cafe/images/Cake-Vitrine.jpg" height=auto width="450"></td>
\t\t\t\t</tr>
\t\t\t</table>
\t\t\t<hr>
\t\t\t<p>Our caf&eacute; offers an assortment of delicious and delectable pastries and coffees that will put a smile on your face. From cookies to croissants, tarts and cakes, each treat is especially prepared to excite your tastebuds and brighten your day!</p>
\t\t\t<br>
\t\t\t<table>
\t\t\t\t<tr>
\t\t\t\t\t<td bgcolor="aquamarine">
\t\t\t\t\t\t<div class="cursiveText">Frank bakes a rich variety of cookies. Try them all!</div>
\t\t\t\t\t\t<table><tr><td><img src="/cafe/images/Cookies.jpg" height=auto width="300"></td></tr></table>
\t\t\t\t\t</td>
\t\t\t\t\t<td bgcolor="orange">
\t\t\t\t\t\t<table>
\t\t\t\t\t\t\t<tr>
\t\t\t\t\t\t\t\t<td><img src="/cafe/images/Cup-of-Hot-Chocolate.jpg" height=auto width="200"></td>
\t\t\t\t\t\t\t\t<td class="cursiveText">Tea,<br>Coffee,<br>Lattes,<br> and Hot Chocolate.<br>Yes, we have it!</td>
\t\t\t\t\t\t\t</tr>
\t\t\t\t\t\t</table>
\t\t\t\t\t</td>
\t\t\t\t\t<td bgcolor="aquamarine">
\t\t\t\t\t\t<div class="cursiveText">Our tarts are always <br/> a customer favorite!<br><br></div>
\t\t\t\t\t\t<table>
\t\t\t\t\t\t\t<tr>
\t\t\t\t\t\t\t\t<td><img src="/cafe/images/Strawberry-Tarts.jpg" height=auto width="170"></td>
\t\t\t\t\t\t\t\t<td><img src="/cafe/images/Strawberry-Blueberry-Tarts.jpg" height=auto width="170"></td>
\t\t\t\t\t\t\t</tr>
\t\t\t\t\t\t</table>
\t\t\t\t\t</td>
\t\t\t\t</tr>
\t\t\t</table>
\t\t\t<hr>
\t\t</div>
\t</div>

\t<div id="aboutUs" class="center">
\t\t<hr>
\t\t<div><h2>About Us</h2></div>
\t\t<table>
\t\t\t<tr>
\t\t\t\t<td><img src="/cafe/images/Frank-Martha.jpg" height=auto width="400"></td>
\t\t\t\t<td><p>Frank and Martha have been adding sweetness to their customers' lives since 2020.  Frank's recipes have been passed down from his mother and use simple and fresh ingredients to produce delightful flavors.  Both of them will personally greet you with a welcoming smile when you visit!</p></td>
\t\t\t</tr>
\t\t</table>
\t\t<hr>
\t</div>

\t<div id="contactUs" align="center">
\t\t<hr>
\t\t<div><h2>Contact Us</h2></div>
\t\t<table><tr><td><img src="/cafe/images/Coffee-Shop.jpg" height=auto width="120"></td></tr></table>
\t\t<div><p>123 Any Street<br>Any Town, USA<br><br>Tel: +1-800-555-0193</p></div>
\t\t<div><h3>Hours</h3></div>
\t\t<div>Weekdays: 6:00am - 6:00pm<br>Saturday: 7:00am - 7:00pm<br>Closed on Sundays</div>
\t</div>"""
    return html_response(page("Caf&eacute;!", body, "home"))


MENU_SCRIPT = """<script>
\t/* Per-item totals, keyed by product id. */
\tvar itemTotals = {};

\tfunction calculateOrderTotal() {
\t\tvar total = 0.00;
\t\tfor (var id in itemTotals) { total += itemTotals[id]; }
\t\treturn total;
\t}

\tfunction resetForm() {
\t\tdocument.getElementById("orderForm").reset();
\t\titemTotals = {};
\t\tdocument.getElementById("orderTotal").innerHTML = "0.00";
\t}

\tfunction updateTotal(itemNo, quantity, price) {
\t\titemTotals[itemNo] = quantity * price;
\t\tdocument.getElementById("orderTotal").innerHTML = calculateOrderTotal().toFixed(2);
\t}

\tfunction validateOrder() {
\t\tif (calculateOrderTotal() <= 0.0) {
\t\t\talert('Please select at least one item to buy.');
\t\t\treturn false;
\t\t}
\t}
\tdocument.getElementById("orderTotal").innerHTML = "0.00";
</script>"""


def menu_page():
    products = get_products()
    if not products:
        body = '<br><p class="center">There are no items on the menu.</p>'
        return html_response(page("Caf&eacute; Menu", body, "menu", extra_css=True))

    parts = ['<form id="orderForm" action="/cafe/processOrder" method="post" '
             'onsubmit="return validateOrder()">']
    previous_group = 0
    for p in products:
        group = int(p["product_group"])
        if group != previous_group:
            parts.append("<hr>")
            parts.append('<div class="cursiveText">')
            parts.append(f"<p>{esc(p['product_group_name'])}</p>")
            parts.append("</div>")
            previous_group = group
        pid = int(p["id"])
        price = Decimal(p["price"]).quantize(CENT)
        # CHANGE: the form no longer sends productName[] or price[]. The server
        # looks both up in DynamoDB, so a customer cannot change the price.
        parts.append(f"""\t<div class="column">
\t\t<div class="card">
\t\t\t<img src="{BASE}/{esc(p['image_url'])}" style="width: 100%">
\t\t\t<div class="container">
\t\t\t\t<h2 class="productTitle">{esc(p['product_name'])}</h2>
\t\t\t\t<p class="center">{esc(CURRENCY)}{price}</p>
\t\t\t\t<p class="center">{esc(p['description'])}</p>
\t\t\t\t<input type="hidden" name="productId[]" value="{pid}">
\t\t\t\t<div class="center">
\t\t\t\t\tQuantity: <input name="quantity[]" type="number" min="0" max="{MAX_QUANTITY}" value="0" onchange="updateTotal({pid}, this.value, {price})">
\t\t\t\t</div>
\t\t\t\t<br>
\t\t\t</div>
\t\t</div>
\t</div>""")
    parts.append(
        f'<div><p class="center">Order Total: {esc(CURRENCY)}<span id="orderTotal"></span></p></div>'
    )
    parts.append('<br> <input type="Submit" value="Submit Order" class="button">')
    parts.append('<br> <br> <input type="Reset" value="Reset Order" class="button" onclick="resetForm()">')
    parts.append("</form>")
    return html_response(
        page("Caf&eacute; Menu", "\n".join(parts), "menu", extra_css=True, script=MENU_SCRIPT)
    )


def parse_form(event):
    body = event.get("body") or ""
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode("utf-8", "replace")
    return urllib.parse.parse_qs(body, keep_blank_values=True)


def build_order_lines(form, products_by_id):
    """Turn the submitted form into priced order lines. Raises ValueError if invalid."""
    ids = form.get("productId[]", [])
    quantities = form.get("quantity[]", [])
    if len(ids) != len(quantities):
        raise ValueError("The order form was incomplete.")
    lines = []
    for raw_id, raw_qty in zip(ids, quantities):
        try:
            pid, qty = int(raw_id), int(raw_qty or 0)
        except ValueError:
            raise ValueError("Quantities must be whole numbers.")
        if qty < 0 or qty > MAX_QUANTITY:
            raise ValueError(f"Quantity must be between 0 and {MAX_QUANTITY}.")
        if qty == 0:
            continue
        product = products_by_id.get(pid)
        if product is None:
            raise ValueError("That item is not on the menu.")
        price = Decimal(product["price"]).quantize(CENT)
        lines.append(
            {
                "product_id": pid,
                "product_name": product["product_name"],
                "price": price,
                "quantity": qty,
                "amount": (price * qty).quantize(CENT),
            }
        )
    if not lines:
        raise ValueError("Please select at least one item to buy.")
    for number, line in enumerate(lines, start=1):
        line["order_item_number"] = number
    return lines


def process_order(event):
    products_by_id = {int(p["id"]): p for p in get_products()}
    try:
        lines = build_order_lines(parse_form(event), products_by_id)
    except ValueError as err:
        return html_response(error_page(str(err)), 400)

    total = sum((l["amount"] for l in lines), Decimal("0.00")).quantize(CENT)
    timestamp = now_string()
    number = next_order_number()
    # CHANGE: replaces the INSERT into `order` and order_item. One put_item stores
    # the order and its line items together.
    _table(ORDER_TABLE).put_item(
        Item={
            "order_number": number,
            "order_date_time": timestamp,
            "amount": total,
            "items": lines,
        }
    )

    rows = "\n".join(
        f"<tr><td align=\"center\">{esc(l['product_name'])}</td>"
        f"<td align=\"center\">{money(l['price'])}</td>"
        f"<td align=\"center\">{l['quantity']}</td>"
        f"<td align=\"center\">{money(l['amount'])}</td></tr>"
        for l in lines
    )
    sp = "&nbsp;" * 5
    body = f"""\t<div class="cursiveText"><p>Order Confirmation</p></div>
\t<p class="center">Thank for your order! It will be available for pickup within 15 minutes. Your order number and details are shown below.</p>
\t<div>
\t<p><b>Order Number: {number}{sp}Date: {esc(timestamp[:10])}{sp}Time: {esc(timestamp[11:19])}{sp}Total Amount: {money(total)}</b></p>
\t<table style="width: 80%">
<tr><th>Item</th><th>Price</th><th>Quantity</th><th>Amount</th></tr>
{rows}
</table>
\t</div>"""
    return html_response(page("Caf&eacute; Order Confirmation", body, "order"))


def order_history_page():
    orders = get_orders()
    parts = ['\t<div class="cursiveText"><p>Order History</p></div>']
    if not orders:
        parts.append('<p class="center">You have no orders at this time.</p>')
    sp = "&nbsp;" * 5
    for o in orders:
        stamp = str(o["order_date_time"])
        rows = "\n".join(
            f"<tr><td align=\"center\">{esc(i['product_name'])}</td>"
            f"<td align=\"center\">{money(i['price'])}</td>"
            f"<td align=\"center\">{int(i['quantity'])}</td>"
            f"<td align=\"center\">{money(i['amount'])}</td></tr>"
            for i in sorted(o["items"], key=lambda i: int(i["order_item_number"]))
        )
        parts.append(
            f"""<div>
<p><b>Order Number: {int(o['order_number'])}{sp}Date: {esc(stamp[:10])}{sp}Time: {esc(stamp[11:19])}{sp}Total Amount: {money(o['amount'])}</b></p>
<table style="width: 80%">
<tr><th>Item</th><th>Price</th><th>Quantity</th><th>Amount</th></tr>
{rows}
</table>
</div>
<hr>"""
        )
    return html_response(page("Caf&eacute; Order History", "\n".join(parts), "history"))


# ------------------------------------------------------------------- JSON API


def api_menu():
    # CHANGE: new. A JSON view of the menu, handy for checking with curl.
    return json_response({"items": get_products()})


def api_orders():
    # CHANGE: new. A JSON view of the order history, handy for checking with curl.
    return json_response({"orders": get_orders()})


# -------------------------------------------------------------------- handler


def lambda_handler(event, context):
    """Route an API Gateway HTTP API (payload format 2.0) request."""
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    path = event.get("rawPath", "/") or "/"
    if len(path) > 1:
        path = path.rstrip("/")

    try:
        if path == "/":
            return redirect(f"{BASE}/")
        if method == "GET":
            if path in (BASE, f"{BASE}/index", f"{BASE}/index.php"):
                return home_page()
            if path == f"{BASE}/menu":
                return menu_page()
            if path == f"{BASE}/orderHistory":
                return order_history_page()
            if path == f"{BASE}/api/menu":
                return api_menu()
            if path == f"{BASE}/api/orders":
                return api_orders()
            if path.startswith(f"{BASE}/css/"):
                return static_response("css", path[len(f"{BASE}/css/"):])
            if path.startswith(f"{BASE}/images/"):
                return static_response("images", path[len(f"{BASE}/images/"):])
        if method == "POST" and path == f"{BASE}/processOrder":
            return process_order(event)
        return html_response(error_page("Page not found."), 404)
    except Exception as err:  # keep details in the logs, not on the page
        print(f"ERROR {type(err).__name__}: {err}")
        return html_response(error_page("Something went wrong. Please try again."), 500)
