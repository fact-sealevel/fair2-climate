import importlib.metadata
from datetime import datetime

from fair2_climate.fair2_climate_project import build_output_attrs, get_fair_version


def test_get_fair_version_uses_package_metadata(monkeypatch):
    # A version that can't match the installed one, so a hardcoded value would fail.
    versions = {"fair": "999.0.0"}
    monkeypatch.setattr(importlib.metadata, "version", lambda name: versions[name])

    assert get_fair_version() == "999.0.0"


def test_build_output_attrs():
    before = datetime.now()
    attrs = build_output_attrs(
        scenario="ssp245",
        fair_version="999.0.0",
        rcmip_emissions_file="emissions.csv",
        calibration_file="calibration.csv",
        cyear_start=1995,
        cyear_end=2014,
        smooth_win=19,
    )
    after = datetime.now()

    # Attrs that depend on the time of the run or are free text are checked separately.
    date_created = attrs.pop("Date Created")
    description = attrs.pop("Description")
    method = attrs.pop("Method")
    note = attrs.pop("Note")

    assert attrs == {
        "Source": "FACTS",
        "Scenario emissions file": "emissions.csv",
        "FAIR Parameters file": "calibration.csv",
        "FaIR version": "999.0.0",
        "Scenario": "ssp245",
        "Centered": "1995-2014 mean",
        "Smoothing window": "19 years",
    }
    assert before <= datetime.fromisoformat(date_created) <= after
    assert "v=999.0.0 " in description
    assert "FAIR(ch4_method='Thornhill2021')" in method
    assert note
