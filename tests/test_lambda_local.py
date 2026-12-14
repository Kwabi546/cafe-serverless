"""
Local tests for lambda_function.py. They use a small in-memory stand-in for
DynamoDB, so they need neither boto3 nor an AWS account.

Run from the project folder:   python3 -I -m unittest discover -s tests -v
"""
import base64
import json
import sys
import tempfile
import unittest
import urllib.parse
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import lambda_function as app  # noqa: E402

SEED = Path(__file__).resolve().parent.parent / "seed" / "products.json"


def _from_dynamodb_json(attr):
    (kind, value), = attr.items()
    return Decimal(value) if kind == "N" else value


class FakeTable:
    def __init__(self, items=None, key="id"):
        self.key = key
        self.items = {int(i[key]): dict(i) for i in (items or [])}

    def scan(self, **_):
        return {"Items": [dict(v) for v in self.items.values()]}

    def update_item(self, Key, ExpressionAttributeValues, **_):
        k = int(Key[self.key])
        item = self.items.setdefault(k, {self.key: k})
        item["last_order"] = item.get("last_order", 0) + int(ExpressionAttributeValues[":one"])
        return {"Attributes": {"last_order": Decimal(item["last_order"])}}

    def put_item(self, Item):
        self.items[int(Item[self.key])] = dict(Item)


def load_products():
    data = json.loads(SEED.read_text())["cafe-product"]
    return [
        {k: _from_dynamodb_json(v) for k, v in row["PutRequest"]["Item"].items()}
        for row in data
    ]


def get(path):
    return {"requestContext": {"http": {"method": "GET"}}, "rawPath": path}


def post_order(pairs):
    body = urllib.parse.urlencode(pairs)
    return {
        "requestContext": {"http": {"method": "POST"}},
        "rawPath": "/cafe/processOrder",
        "body": body,
        "isBase64Encoded": False,
    }


class CafeTests(unittest.TestCase):
    def setUp(self):
        self.products = FakeTable(load_products(), key="id")
        self.orders = FakeTable(key="order_number")
        tables = {app.PRODUCT_TABLE: self.products, app.ORDER_TABLE: self.orders}
        self._orig_table = app._table
        app._table = lambda name: tables[name]
        self.static = Path(tempfile.mkdtemp())
        (self.static / "css").mkdir()
        (self.static / "images").mkdir()
        (self.static / "css" / "styles.css").write_text("body{}")
        (self.static / "images" / "a.jpg").write_bytes(b"\xff\xd8\xffjpegbytes")
        self._orig_static = app.STATIC_DIR
        app.STATIC_DIR = self.static

    def tearDown(self):
        app._table = self._orig_table
        app.STATIC_DIR = self._orig_static

    def test_seed_has_nine_products_in_two_groups(self):
        self.assertEqual(len(self.products.items), 9)
        self.assertEqual({int(p["product_group"]) for p in load_products()}, {1, 2})

    def test_root_redirects_to_cafe(self):
        r = app.lambda_handler(get("/"), None)
        self.assertEqual((r["statusCode"], r["headers"]["Location"]), (302, "/cafe/"))

    def test_home_page(self):
        r = app.lambda_handler(get("/cafe/"), None)
        self.assertEqual(r["statusCode"], 200)
        self.assertIn("Our caf&eacute; offers", r["body"])
        self.assertIn("About Us", r["body"])

    def test_menu_lists_every_item_grouped(self):
        r = app.lambda_handler(get("/cafe/menu"), None)
        self.assertEqual(r["statusCode"], 200)
        for name in ("Croissant", "Donut", "Chocolate Chip Cookie", "Latte", "Hot Chocolate"):
            self.assertIn(name, r["body"])
        self.assertLess(r["body"].index("Pastries"), r["body"].index("Drinks"))
        self.assertEqual(r["body"].count('name="productId[]"'), 9)
        self.assertNotIn('name="price[]"', r["body"])

    def test_order_matches_the_real_order_from_the_cloudformation_run(self):
        # 4 croissants ($1.50), 3 donuts ($1.00), 3 chocolate chip cookies ($2.50) = $16.50
        quantities = {1: 4, 2: 3, 3: 3}
        form = []
        for product_id in range(1, 10):
            form.append(("productId[]", product_id))
            form.append(("quantity[]", quantities.get(product_id, 0)))
        r = app.lambda_handler(post_order(form), None)
        self.assertEqual(r["statusCode"], 200, r["body"])
        self.assertIn("Order Number: 1", r["body"])
        self.assertIn("$16.50", r["body"])
        self.assertIn("Croissant", r["body"])
        stored = self.orders.items[1]
        self.assertEqual(stored["amount"], Decimal("16.50"))
        self.assertEqual([i["quantity"] for i in stored["items"]], [4, 3, 3])
        self.assertEqual([i["order_item_number"] for i in stored["items"]], [1, 2, 3])

    def test_order_numbers_increase(self):
        form = [("productId[]", 7), ("quantity[]", 1)]
        for expected in (1, 2, 3):
            r = app.lambda_handler(post_order(form), None)
            self.assertIn(f"Order Number: {expected}", r["body"])

    def test_server_side_price_ignores_tampered_form(self):
        form = [("productId[]", 1), ("quantity[]", 2), ("price[]", "0.01")]
        r = app.lambda_handler(post_order(form), None)
        self.assertIn("$3.00", r["body"])

    def test_order_history_newest_first_and_hides_counter(self):
        for _ in range(2):
            app.lambda_handler(post_order([("productId[]", 2), ("quantity[]", 1)]), None)
        r = app.lambda_handler(get("/cafe/orderHistory"), None)
        self.assertEqual(r["statusCode"], 200)
        self.assertLess(r["body"].index("Order Number: 2"), r["body"].index("Order Number: 1"))
        self.assertNotIn("Order Number: 0", r["body"])

    def test_empty_history_message(self):
        r = app.lambda_handler(get("/cafe/orderHistory"), None)
        self.assertIn("You have no orders at this time.", r["body"])

    def test_invalid_orders_are_rejected_and_not_saved(self):
        bad = [
            [("productId[]", 1), ("quantity[]", 0)],            # nothing selected
            [("productId[]", 1), ("quantity[]", 99)],           # over the limit
            [("productId[]", 1), ("quantity[]", -1)],           # negative
            [("productId[]", 1), ("quantity[]", "abc")],        # not a number
            [("productId[]", 777), ("quantity[]", 1)],          # not on the menu
            [("productId[]", 1)],                               # missing quantity
        ]
        for form in bad:
            r = app.lambda_handler(post_order(form), None)
            self.assertEqual(r["statusCode"], 400, form)
        self.assertEqual([k for k in self.orders.items if k > 0], [])

    def test_base64_encoded_body_is_accepted(self):
        ev = post_order([("productId[]", 3), ("quantity[]", 2)])
        ev["body"] = base64.b64encode(ev["body"].encode()).decode()
        ev["isBase64Encoded"] = True
        r = app.lambda_handler(ev, None)
        self.assertIn("$5.00", r["body"])

    def test_html_in_data_is_escaped(self):
        self.products.items[1]["product_name"] = "<script>alert(1)</script>"
        r = app.lambda_handler(get("/cafe/menu"), None)
        self.assertNotIn("<script>alert(1)</script>", r["body"])
        self.assertIn("&lt;script&gt;", r["body"])

    def test_json_api(self):
        app.lambda_handler(post_order([("productId[]", 1), ("quantity[]", 2)]), None)
        menu = json.loads(app.lambda_handler(get("/cafe/api/menu"), None)["body"])
        self.assertEqual(len(menu["items"]), 9)
        orders = json.loads(app.lambda_handler(get("/cafe/api/orders"), None)["body"])
        self.assertEqual(orders["orders"][0]["amount"], 3)
        self.assertEqual(orders["orders"][0]["order_number"], 1)

    def test_static_files(self):
        css = app.lambda_handler(get("/cafe/css/styles.css"), None)
        self.assertEqual((css["statusCode"], css["headers"]["Content-Type"]), (200, "text/css"))
        img = app.lambda_handler(get("/cafe/images/a.jpg"), None)
        self.assertTrue(img["isBase64Encoded"])
        self.assertEqual(base64.b64decode(img["body"]), b"\xff\xd8\xffjpegbytes")
        self.assertEqual(img["headers"]["Content-Type"], "image/jpeg")

    def test_static_path_traversal_is_blocked(self):
        for p in ("/cafe/images/..%2Fcss%2Fstyles.css", "/cafe/images/../css/styles.css",
                  "/cafe/images/missing.jpg"):
            self.assertEqual(app.lambda_handler(get(p), None)["statusCode"], 404, p)

    def test_unknown_route_and_method(self):
        self.assertEqual(app.lambda_handler(get("/nope"), None)["statusCode"], 404)
        ev = get("/cafe/menu")
        ev["requestContext"]["http"]["method"] = "DELETE"
        self.assertEqual(app.lambda_handler(ev, None)["statusCode"], 404)

    def test_server_error_hides_details(self):
        app._table = lambda name: (_ for _ in ()).throw(RuntimeError("secret detail"))
        r = app.lambda_handler(get("/cafe/menu"), None)
        self.assertEqual(r["statusCode"], 500)
        self.assertNotIn("secret detail", r["body"])


if __name__ == "__main__":
    unittest.main()
