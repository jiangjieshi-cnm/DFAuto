"""阶段 4 服务层测试用的 fake backend（无 IO、无点击）。

所有 fake 都记录调用序列，供“dry-run 与实跑差异仅在提交一步”的断言使用。
"""
from __future__ import annotations


class FakeBuyBackend:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.submit_count = 0
        self.cancel_count = 0
        self.find_result = {"found": True, "cell": {"x": 0.5, "y": 0.5}}
        self.quote_result = {"unit_price": 100}
        self.prepare_result = {"dialog_open": True, "confirm_total": 100}
        self.verify_result = "ok"
        self.submit_error: Exception | None = None
        self.cancel_error: Exception | None = None

    def find_item(self, name):
        self.calls.append(("find_item", name))
        return self.find_result

    def quote(self):
        self.calls.append(("quote",))
        return self.quote_result

    def prepare_order(self, qty):
        self.calls.append(("prepare_order", qty))
        return self.prepare_result

    def cancel(self):
        self.calls.append(("cancel",))
        self.cancel_count += 1
        if self.cancel_error is not None:
            raise self.cancel_error

    def submit(self):
        self.calls.append(("submit",))
        self.submit_count += 1
        if self.submit_error is not None:
            raise self.submit_error

    def verify_bought(self, name, qty):
        self.calls.append(("verify_bought", name, qty))
        return self.verify_result


class FakeSellBackend:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.submit_count = 0
        self.close_count = 0
        self.find_result = {"x": 0.4, "y": 0.3}
        self.probe_result = {
            "ok": True,
            "reason": "",
            "form": {"qty": 3, "qty_max": 3, "selected_all": True,
                     "price_input": 1000, "expected_income": 2610,
                     "net_per_unit": 870.0},
        }
        self.verify_result = "ok"
        self.submit_error: Exception | None = None
        self.close_error: Exception | None = None

    def find_item(self, item):
        self.calls.append(("find_item", item))
        return self.find_result

    def probe(self, cell, undercut=True):
        safe_cell = dict(cell) if isinstance(cell, dict) else cell
        self.calls.append(("probe", safe_cell, undercut))
        return self.probe_result

    def submit(self, cell, unit_price, qty):
        self.calls.append(("submit", unit_price, qty))
        self.submit_count += 1
        if self.submit_error is not None:
            raise self.submit_error

    def verify_listed(self, item, qty):
        self.calls.append(("verify_listed", item, qty))
        return self.verify_result

    def close_form(self):
        self.calls.append(("close_form",))
        self.close_count += 1
        if self.close_error is not None:
            raise self.close_error


class FakeCraftBackend:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.submit_count = 0
        self.open_ok = True
        self.state = {"state": "idle", "kind": "craft", "timer": None}
        self.recipe_ok = True
        self.prepare_result = {"kind": "craft", "timer": None}
        self.verify_result = "ok"
        self.claim_ok = True
        self.submit_error: Exception | None = None
        self.close_error: Exception | None = None

    def open_facility(self, facility):
        self.calls.append(("open_facility", facility))
        return self.open_ok

    def read_state(self):
        self.calls.append(("read_state",))
        return self.state

    def select_recipe(self, item):
        self.calls.append(("select_recipe", item))
        return self.recipe_ok

    def prepare(self):
        self.calls.append(("prepare",))
        return self.prepare_result

    def submit_craft(self):
        self.calls.append(("submit_craft",))
        self.submit_count += 1
        if self.submit_error is not None:
            raise self.submit_error

    def verify_started(self, pre_timer, item=""):
        self.calls.append(("verify_started", pre_timer))
        return self.verify_result

    def claim(self):
        self.calls.append(("claim",))
        self.submit_count += 1
        return self.claim_ok

    def close(self):
        self.calls.append(("close",))
        if self.close_error is not None:
            raise self.close_error
        if self.close_error is not None:
            raise self.close_error


class FakeExchangeBackend:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.submit_count = 0
        self.cancel_count = 0
        self.open_ok = True
        self.find_result = {"found": True}
        self.price_result = {"unit_price": 500}
        self.prepare_result = {"confirm_open": True, "cost": 500}
        self.verify_result = "ok"
        self.submit_error: Exception | None = None
        self.cancel_error: Exception | None = None
        self.close_error: Exception | None = None

    def open_department(self, department):
        self.calls.append(("open_department", department))
        return self.open_ok

    def find_item(self, item):
        self.calls.append(("find_item", item))
        return self.find_result

    def read_price(self):
        self.calls.append(("read_price",))
        return self.price_result

    def prepare_exchange(self):
        self.calls.append(("prepare_exchange",))
        return self.prepare_result

    def cancel(self):
        self.calls.append(("cancel",))
        self.cancel_count += 1
        if self.cancel_error is not None:
            raise self.cancel_error

    def submit(self):
        self.calls.append(("submit",))
        self.submit_count += 1
        if self.submit_error is not None:
            raise self.submit_error

    def verify_received(self, item):
        self.calls.append(("verify_received", item))
        return self.verify_result

    def close(self):
        self.calls.append(("close",))
        if self.close_error is not None:
            raise self.close_error
