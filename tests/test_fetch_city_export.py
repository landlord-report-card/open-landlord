"""fetch_city_export.py keeps contact details out and refuses an incomplete list."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fetch_city_export as fetch  # noqa: E402
import populate_owners as po  # noqa: E402

HEADER = ('"Parcel ID","Address","Zip Code","Property Type","Current Use","Owner_1","OwnAddr_1","OwnPhone_1",'
          '"OwnEmail_1","Owner_2"\n')
ROW = ('="76.73-4-16","141 BROAD ST - 141 Broad St, Albany, NY, 12202","12202","Land","2 Family Res",'
       '"Elm Homes, LLC","9 Elm St, Troy, NY 12180","555-0100","a@example.com",""\n')


@pytest.mark.parametrize("above", ["", "Filters:\n\n\n\n"])
def test_export_reads_into_the_refresh(tmp_path, above):
    fields, rows = fetch.clean(above + HEADER + ROW)
    assert not any("Phone" in f or "Email" in f for f in fields)
    path = tmp_path / "tolemi-city-2027-01-02.csv"
    fetch.save(str(path), fields, rows)
    assert "555-0100" not in path.read_text() and "example.com" not in path.read_text()

    rows, kind = po.read_rows(str(path))
    parcel = po.normalize(rows[0], kind)
    assert parcel["parcel_id"] == "76.73-4-16"      # the =" " is gone
    assert parcel["street"] == "141 BROAD ST"       # first address part only
    assert parcel["house_number"] == "141" and parcel["zip"] == "12202"
    assert parcel["owner"] == "Elm Homes, LLC" and parcel["use"] == "2 Family Res"


def test_plain_values_read_the_same():
    row = {"Parcel ID": "76.73-4-16", "Address": "141 BROAD ST", "Zip Code": "12202", "Owner_1": "A"}
    parcel = po.normalize(row, "tolemi")
    assert (parcel["parcel_id"], parcel["street"]) == ("76.73-4-16", "141 BROAD ST")


def test_incomplete_list_is_refused(monkeypatch, tmp_path):
    fields, rows = fetch.clean(HEADER + ROW)
    assert any("have an owner" in p for p in fetch.problems(fields, rows))
    assert fetch.problems(fields, rows * fetch.MIN_OWNERS) == []
    no_use = [dict(r, **{"Current Use": ""}) for r in rows] * fetch.MIN_OWNERS
    assert any("Current Use" in p for p in fetch.problems(fields, no_use))
    assert any("Missing column" in p for p in fetch.problems([f for f in fields if f != "Current Use"], rows))

    out = tmp_path / "out.csv"
    monkeypatch.setattr(fetch, "request_export", lambda: HEADER + ROW)
    monkeypatch.setattr(sys, "argv", ["fetch_city_export.py", "--out", str(out)])
    assert fetch.main() == 1 and not out.exists()
