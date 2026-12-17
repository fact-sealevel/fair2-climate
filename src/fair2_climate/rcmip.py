"""
Reading RCMIP emissions into openscm-runner's AR6-style emissions input

This is the "shape data into openscm-runner form" step
(plus joining with history, if needed).
It is deliberately separate from running the models:
the same input goes to every model.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

START_YEAR = 1750
"""First year of the input (and of the runs)"""

RCMIP_LAST_YEAR = 2500
"""Last year in the RCMIP files"""

RCMIP_HISTORY_SCENARIO = "historical"
"""RCMIP's name for the history-only scenario"""

RCMIP_TO_AR6_EMISSIONS: dict[str, str] = {
    "Emissions|CO2|MAGICC Fossil and Industrial": "Emissions|CO2|Fossil",
    "Emissions|CO2|MAGICC AFOLU": "Emissions|CO2|Biosphere",
    "Emissions|CH4": "Emissions|CH4",
    "Emissions|N2O": "Emissions|N2O",
    "Emissions|Sulfur": "Emissions|SOx",
    "Emissions|NOx": "Emissions|NOx",
    "Emissions|VOC": "Emissions|NMVOC",
    "Emissions|CO": "Emissions|CO",
    "Emissions|BC": "Emissions|BC",
    "Emissions|OC": "Emissions|OC",
    "Emissions|NH3": "Emissions|NH3",
    **{
        f"Emissions|F-Gases|{path}": f"Emissions|{path.split('|')[-1]}"
        for path in (
            "HFC|HFC125",
            "HFC|HFC134a",
            "HFC|HFC143a",
            "HFC|HFC152a",
            "HFC|HFC227ea",
            "HFC|HFC23",
            "HFC|HFC236fa",
            "HFC|HFC245fa",
            "HFC|HFC32",
            "HFC|HFC365mfc",
            "HFC|HFC4310mee",
            "NF3",
            "PFC|C2F6",
            "PFC|C3F8",
            "PFC|C4F10",
            "PFC|C5F12",
            "PFC|C6F14",
            "PFC|C7F16",
            "PFC|C8F18",
            "PFC|CF4",
            "PFC|cC4F8",
            "SF6",
            "SO2F2",
        )
    },
    **{
        f"Emissions|Montreal Gases|{path}": f"Emissions|{path.split('|')[-1]}"
        for path in (
            "CCl4",
            "CFC|CFC11",
            "CFC|CFC113",
            "CFC|CFC114",
            "CFC|CFC115",
            "CFC|CFC12",
            "CH2Cl2",
            "CH3Br",
            "CH3CCl3",
            "CH3Cl",
            "CHCl3",
            "HCFC141b",
            "HCFC142b",
            "HCFC22",
            "Halon1202",
            "Halon1211",
            "Halon1301",
            "Halon2402",
        )
    },
}
"""RCMIP's variable name to openscm-runner's (AR6) name for each species"""

RCMIP_NOX_BURNING_SECTORS: tuple[str, ...] = (
    "Emissions|NOx|MAGICC AFOLU|Agricultural Waste Burning",
    "Emissions|NOx|MAGICC AFOLU|Forest Burning",
    "Emissions|NOx|MAGICC AFOLU|Grassland Burning",
    "Emissions|NOx|MAGICC AFOLU|Peat Burning",
)
"""RCMIP's NOx burning sectors (which are NO, not NO2, see [correct_rcmip_nox][(m).])"""

RCMIP_NOX_OTHER_SECTORS: tuple[str, ...] = (
    "Emissions|NOx|MAGICC AFOLU|Agriculture",
    "Emissions|NOx|MAGICC Fossil and Industrial",
)
"""RCMIP's other NOx sectors (NO2)"""

RCMIP_NOX_AVIATION = "Emissions|NOx|MAGICC Fossil and Industrial|Aircraft"
"""RCMIP's aviation NOx emissions"""

NO_TO_NO2 = 46.006 / 30.006
"""Molar mass of NO2 over molar mass of NO (as used in FaIR's RCMIP handling)"""


def read_rcmip_scenario(
    rcmip_emissions_file: Path | str, scenario: str
) -> pd.DataFrame:
    """
    Read a scenario's World emissions from RCMIP, joined with history if needed

    RCMIP's scenario timeseries (e.g. the SSPs) already include history.
    If a scenario's timeseries start after 1750,
    the missing years are filled from RCMIP's `historical` scenario.

    Gaps (e.g. RCMIP only has some years after 2100)
    are filled by linear interpolation,
    and the last value is held after the last year with data.
    This is the same as FaIR's RCMIP handling
    (`fair2_project_climate` relies on it).

    Parameters
    ----------
    rcmip_emissions_file
        RCMIP emissions file (e.g. `rcmip-emissions-annual-means-v5-1-0.csv`)

    scenario
        Scenario to read (e.g. `"ssp245"`)

    Returns
    -------
    :
        Emissions, RCMIP's `Variable` as the index (all variables),
        integer years (1750 to 2500) as columns
    """
    raw = pd.read_csv(rcmip_emissions_file)
    years = [str(y) for y in range(START_YEAR, RCMIP_LAST_YEAR + 1)]

    def get(scen: str) -> pd.DataFrame:
        selected = raw.loc[(raw["Scenario"] == scen) & (raw["Region"] == "World")]
        out = selected.set_index(["Variable", "Unit"])[years]
        out.columns = out.columns.astype(int)

        return out

    scenario_df = get(scenario)
    if scenario_df.empty:
        msg = f"{scenario!r} isn't in {rcmip_emissions_file}"
        raise ValueError(msg)

    # Join with history, if needed
    starts_late = scenario_df[START_YEAR].isna()
    if starts_late.any():
        history = get(RCMIP_HISTORY_SCENARIO)
        scenario_df = scenario_df.combine_first(history.reindex(scenario_df.index))

    # Same as FaIR's `fill_from_rcmip`
    return scenario_df.interpolate(axis=1)


def correct_rcmip_nox(rcmip: pd.DataFrame) -> pd.Series[float]:
    """
    Get total NOx emissions from RCMIP, correcting the burning sectors' units

    /// warning | Only for RCMIP data
    RCMIP's NOx burning sector emissions (from GFED) are NO
    (although they're labelled as NOx, which everything else treats as NO2).
    So the total `Emissions|NOx` in RCMIP is too low.
    This takes the sum of the sectors,
    converting the burning sectors from NO to NO2.
    This is what `fair2_project_climate` (and FaIR's calibration) does.

    Don't apply this to data that isn't RCMIP's:
    if the NOx emissions are already correct, this makes them wrong.
    (AR6-style emissions don't have the sectors anyway, so you can't).
    ///

    Parameters
    ----------
    rcmip
        Output of [read_rcmip_scenario][(m).]

    Returns
    -------
    :
        Total NOx emissions (Mt NO2 / yr), years as the index
    """
    values = rcmip.droplevel("Unit")

    return values.loc[list(RCMIP_NOX_BURNING_SECTORS)].sum(
        axis="index"
    ) * NO_TO_NO2 + values.loc[list(RCMIP_NOX_OTHER_SECTORS)].sum(axis="index")


def to_ar6_emissions_input(
    rcmip: pd.DataFrame,
    *,
    scenario: str,
    last_year: int,
    correct_nox: bool = True,
) -> pd.DataFrame:
    """
    Convert RCMIP emissions to openscm-runner's AR6-style emissions input

    Parameters
    ----------
    rcmip
        Output of [read_rcmip_scenario][(m).]

    scenario
        Name of the scenario (used for the `scenario` index level)

    last_year
        Last year to keep

    correct_nox
        Whether to correct RCMIP's NOx emissions
        (see [correct_rcmip_nox][(m).]).
        This applies to every model run with the input.

    Returns
    -------
    :
        AR6-style emissions from 1750
        (`scenario`, `region`, `variable` and `unit` index levels),
        ready to pass to
        `openscm_runner.ar6_emissions_input_1750_start.run_ar6_emissions_input_1750_start`
    """
    years = list(range(START_YEAR, last_year + 1))
    rows = []
    for rcmip_variable, variable in RCMIP_TO_AR6_EMISSIONS.items():
        selected = rcmip.xs(rcmip_variable, level="Variable")
        if selected.shape[0] != 1:  # pragma: no cover
            msg = f"Expected one {rcmip_variable} timeseries, found {selected.shape[0]}"
            raise ValueError(msg)

        (unit,) = selected.index
        values = selected.iloc[0]
        if variable == "Emissions|NOx":
            # RCMIP's unit is "Mt NOx/yr", which means NO2
            unit = "Mt NO2/yr"
            if correct_nox:
                values = correct_rcmip_nox(rcmip)

        rows.append(((scenario, "World", variable, unit), values.loc[years]))

    out = pd.DataFrame(
        [v for _, v in rows],
        index=pd.MultiIndex.from_tuples(
            [k for k, _ in rows], names=["scenario", "region", "variable", "unit"]
        ),
    )
    out.columns = out.columns.astype(int)
    if out.isna().to_numpy().any():
        missing = out.index[out.isna().any(axis="columns")].tolist()
        msg = f"Missing data for {missing}"
        raise ValueError(msg)

    return out.astype(np.float64)


def get_rcmip_nox_aviation(rcmip: pd.DataFrame, *, last_year: int) -> pd.Series:
    """
    Get RCMIP's aviation NOx emissions

    Only for comparing with `fair2_project_climate`
    (see `FaIRAdapterAR6EmissionsInput1750Start.testing_only_nox_aviation`).

    Parameters
    ----------
    rcmip
        Output of [read_rcmip_scenario][(m).]

    last_year
        Last year to keep

    Returns
    -------
    :
        Aviation NOx emissions (Mt NO2 / yr), years as the index
    """
    return rcmip.droplevel("Unit").loc[RCMIP_NOX_AVIATION, START_YEAR:last_year]
