"""Offline tests for the grain generation service + store, on synthetic data only.

No live sheets, no real customers, no network, no sends. Validates the engine wiring the
API depends on: BUY arithmetic, week-over-week diff from a snapshot, price extraction,
email payload shape, and a LocalJsonStore round-trip.
"""
import pytest

from pricing import grain_service as svc
from pricing import grain_store
from pricing.grain_store import LocalJsonStore
from pricing.render import render_text_sheet
from pricing_io.grain import DeliveredGradeCell, DeliveredPoint, GrainCustomer


def _cust(**kw):
    base = dict(sf_id="SF1", customer_id="C1", name="Test Farmer", phone="400000000",
                address="1 Test Rd", account="SUB", shire="TestShire", sf_type="Contact",
                production="Grain", dnl={d: 1.0 for d in "N E S W".split()},
                buy=frozenset({"Wheat - SFW1"}), sell=frozenset(), var_sell=frozenset())
    base.update(kw)
    return GrainCustomer(**base)


def _inputs(customers):
    cell = DeliveredGradeCell(price=300.0, poa="SHOW BOTH", dnl_dir="N", dnl_adj=1.0,
                              freight_adj=1.0, cotw="OFF", active_market=False,
                              sell_brokerage=0.0, buy_brokerage=4.0)
    point = DeliveredPoint(shire="TestShire", name="Test Shire", suburb="Town", address="",
                           control_rate=0.1, bands=((0.0, None, 0.1),),
                           grades={"Wheat - SFW1": cell})
    return svc.GrainInputs(
        customers=customers, matrix={"TestShire": point},
        delivered_distances={c.customer_id: {"TestShire": 0.0} for c in customers},
        pref_order={"buy": ["Wheat - SFW1"], "sell": [], "var_sell": []},
        origin_prices={}, origin_distances={}, freight_adj={},
    )


def test_buy_delivered_arithmetic():
    inp = _inputs([_cust()])
    ct = svc.build_one(inp, "C1")
    # 300 base + round(1*1*0.1*1)=0 freight add + 4 buy brokerage = 304
    assert svc.prices_of(ct) == {"Wheat - SFW1": 304}
    assert "$304" in render_text_sheet([ct])


def test_week_over_week_diff_from_snapshot():
    inp = _inputs([_cust()])
    prev = {"C1": {"Wheat - SFW1": 300}}          # last run was 300, now 304 -> +4
    ct = svc.build_one(inp, "C1", prev=prev)
    assert "$304 / +4" in render_text_sheet([ct])
    # no snapshot -> no diff suffix
    assert "/ +" not in render_text_sheet([svc.build_one(inp, "C1")])


def test_unknown_customer_raises():
    with pytest.raises(KeyError):
        svc.build_one(_inputs([_cust()]), "NOPE")


def test_snapshot_and_email_payload():
    inp = _inputs([_cust()])
    texts = svc.build_all(inp)
    snap = svc.snapshot(texts, inp)
    assert snap == {"C1": {"Wheat - SFW1": 304}}
    payload = svc.email_payload(texts[0])
    assert payload["customer"]["sf_id"] == "SF1"
    line = payload["sections"][0]["sub_sections"][0]["lines"][0]
    assert line == {"grade": "Wheat - SFW1", "price": 304, "diff": ""}


def test_local_store_roundtrip(tmp_path):
    store = LocalJsonStore(root=str(tmp_path))
    assert store.save_snapshot(2026, 50, {"C1": {"Wheat - SFW1": 300}}) == 1
    assert store.load_snapshot(2026, 50) == {"C1": {"Wheat - SFW1": 300}}
    assert store.save_generated("run1", "text", [{"customer_id": "C1", "sf_id": "SF1",
                                                  "content": "x"}]) == 1


def test_prev_week_wraps_year():
    assert grain_store.prev_year_week(2026, 1) == (2025, 52)
    assert grain_store.prev_year_week(2026, 50) == (2026, 49)


def test_store_has_no_send_path():
    # the store persists; it must never expose a delivery method
    for bad in ("send", "deliver", "enqueue", "queue"):
        assert not hasattr(LocalJsonStore, bad)


def test_build_all_isolates_bad_customer():
    good = _cust()
    bad = _cust(customer_id="C2", sf_id="SF2", shire="NoSuchShire")  # no matrix point
    errs = []
    texts = svc.build_all(_inputs([good, bad]), errors=errs)
    assert [t.sf_id for t in texts] == ["SF1"]            # bad one skipped, run survives
    assert errs and errs[0]["customer_id"] == "C2"


def test_data_delivered_sheet():
    from pricing import data_sheet
    rows = data_sheet.build_data_delivered(_inputs([_cust()]))
    assert rows[0] == ["Customer ID", "Customer Name", "Customer Shire",
                       "Wheat - SFW1", "Selling Shire"]
    assert rows[1] == ["C1", "Test Farmer", "TestShire", 304, ""]   # BUY: price, no sell shire
    csv_text = data_sheet.rows_to_csv(rows)
    assert csv_text.endswith("\r\n") and "Wheat - SFW1" in csv_text


def test_data_origin_sheet_no_origins():
    from pricing import data_sheet
    rows = data_sheet.build_data_origin(_inputs([_cust()]))   # fixture has no origin_prices
    assert rows[0] == ["Customer ID", "Customer Name", "Customer Shire"]
    assert rows[1] == ["C1", "Test Farmer", "TestShire"]
