"""
Demo: project climate with any openscm-runner adapter

Runs an RCMIP scenario through `project_climate_openscm_runner`
with MAGICC (AR6 setup) and FaIR (v2.1.4, calibration v1.2.0),
then describes the output.

The steps:

1. Create the input: read RCMIP and turn it into
   openscm-runner's AR6-style emissions from 1750
   (renaming, unit conversion and the NOx correction).
   This is pre-processing: `project_climate_openscm_runner`
   checks its input, it doesn't change it.
1. Initialise the adapters (one per model).
1. Run `project_climate_openscm_runner`.

How to run it (from the root of this repository):

```sh
# Install the dependencies (once)
uv sync --group demo

# Quick run (the first 10 members of each model's ensemble, for testing only)
uv run --group demo python scripts/demo_project_climate_openscm_runner.py --n-members 10

# Full run (all members: 600 for MAGICC, 1001 for FaIR)
uv run --group demo python scripts/demo_project_climate_openscm_runner.py
```

Options: `--scenario` (default `ssp245`), `--models` (default both),
`--output-dir` (default `data/output-openscm-runner-demo`),
`--n-workers` (MAGICC processes, default: number of CPUs).

The inputs are downloaded (and cached) with pooch on the first run:

- FACTS' fair2-climate input data from Zenodo
  (RCMIP emissions and FaIR's calibration)
- MAGICC v7.5.3 and the AR6 probabilistic distribution
  from a temporary Google Drive copy (see [get_magicc_ar6_configuration][])

On macOS, MAGICC needs gfortran (`brew install gcc`).
"""

from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pooch
import xarray as xr
from openscm_runner.adapters.fair_v2_1_4_calibration_v1_2_0 import (
    FaIRAdapterAR6EmissionsInput1750Start,
    FaIRFiles,
)
from openscm_runner.adapters.magicc_ar6 import (
    MAGICCAR6AdapterAR6EmissionsInput1750Start,
    MAGICCAR6AdapterConfiguration,
)
from openscm_runner.ar6_emissions_input_1750_start import (
    AdapterAR6EmissionsInput1750Start,
)

from fair2_climate.openscm_runner_project import (
    OUTPUT_VARIABLES,
    get_output_file,
    project_climate_openscm_runner,
)

LAST_YEAR = 2300
"""Last year to run"""

CORRECT_RCMIP_NOX = True
"""
Whether to correct RCMIP's NOx emissions (see `correct_rcmip_nox`)

This is a choice. It is made here, when creating the input,
rather than hard-coded in the run function:
the run function can't know whether its input needs correcting,
and correcting correct input makes it wrong.
It applies to every model run with the input.
"""

# ---------------------------------------------------------------------------
# Creating the input: RCMIP to openscm-runner's AR6-style emissions from 1750
# ---------------------------------------------------------------------------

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
"""RCMIP's NOx burning sectors (which are NO, not NO2, see `correct_rcmip_nox`)"""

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
        Output of `read_rcmip_scenario`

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
        Output of `read_rcmip_scenario`

    scenario
        Name of the scenario (used for the `scenario` index level)

    last_year
        Last year to keep

    correct_nox
        Whether to correct RCMIP's NOx emissions
        (see `correct_rcmip_nox`).
        This applies to every model run with the input.

    Returns
    -------
    :
        AR6-style emissions from 1750
        (`scenario`, `region`, `variable` and `unit` index levels),
        ready to pass to `project_climate_openscm_runner`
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
    (see FaIR's adapter's `testing_only_nox_aviation`).

    Parameters
    ----------
    rcmip
        Output of `read_rcmip_scenario`

    last_year
        Last year to keep

    Returns
    -------
    :
        Aviation NOx emissions (Mt NO2 / yr), years as the index
    """
    return rcmip.droplevel("Unit").loc[RCMIP_NOX_AVIATION, START_YEAR:last_year]


# ---------------------------------------------------------------------------
# Initialising the adapters
# ---------------------------------------------------------------------------

MODELS: tuple[str, ...] = ("MAGICCAR6", "FaIR-2.1.4-calibration-1.2.0")
"""
Models we know how to initialise

The name identifies everything that determines the model's response,
e.g. for FaIR, both the model version and the calibration.
"""


def make_adapters(
    models: list[str],
    *,
    data_dir: Path,
    n_workers: int | None,
    testing_only_n_members: int | None,
) -> dict[str, AdapterAR6EmissionsInput1750Start]:
    """
    Initialise the adapters

    Where to initialise the adapters is a subjective choice:
    it could be done in FACTS (e.g. from its configuration),
    in a FACTS module, or somewhere else.
    We've kept the run function (`project_climate_openscm_runner`)
    as thin as possible, so it takes initialised adapters
    and the initialisation is done here.

    Parameters
    ----------
    models
        Models to initialise (see [MODELS][])

    data_dir
        FACTS' fair2-climate input data (for FaIR's calibration)

    n_workers
        Number of MAGICC processes to run in parallel

    testing_only_n_members
        Only run the first this many members of each model's ensemble.

        /// warning | For testing only
        Each adapter runs a fixed ensemble,
        the one it has been set up (and vetted) with.
        If you change the number of members, the results are no longer
        the ones of that setup: don't use them for anything other than testing.
        ///

    Returns
    -------
    :
        Model name to its adapter
    """
    adapters: dict[str, AdapterAR6EmissionsInput1750Start] = {}
    for model in models:
        if model == "MAGICCAR6":
            adapters[model] = MAGICCAR6AdapterAR6EmissionsInput1750Start(
                configuration=get_magicc_ar6_configuration(
                    n_workers=n_workers,
                    testing_only_n_members=testing_only_n_members,
                )
            )
        elif model == "FaIR-2.1.4-calibration-1.2.0":
            adapters[model] = FaIRAdapterAR6EmissionsInput1750Start(
                files=get_fair_files(data_dir),
                testing_only_n_members=testing_only_n_members,
            )
        else:
            msg = f"Unknown model {model!r}. Known models: {MODELS}"
            raise ValueError(msg)

    return adapters


# ---------------------------------------------------------------------------
# Downloads
# ---------------------------------------------------------------------------

CACHE_DIR = Path(pooch.os_cache("fair2-climate-demo"))
"""Where the downloads are cached"""

# This is a temporary copy, to save people signing up to magicc.org for the demo.
# It will be taken down at some point.
# The archives are byte for byte the ones magicc.org serves
# (once decompressed, their sha256 hashes are the ones openscm-runner checks,
# see `openscm_runner.adapters.magicc_ar6.download`).
# Once the copy has gone, use
# `MAGICCAR6AdapterConfiguration.from_token` (or `.from_environment`) instead.
GOOGLE_DRIVE_URL = (
    "https://drive.usercontent.google.com/download?id={id}&export=download&confirm=t"
)
MAGICC_DOWNLOAD = {
    "id": "11jROnRBrTyTPav94Dc8ElFFuzE8NnpoK",
    "fname": "magicc-v7.5.3.tar.gz",
    "sha256": "e027fbb788bb0ed2fb7a5785bc046ae18a8a9b2651910c57e6a574a41e215c43",
}
AR6_DISTRIBUTION_DOWNLOAD = {
    "id": "1xAmKB1mDSxlaOdJfFZqbpzPlSqPztuDL",
    "fname": "magicc-ar6-0fd0f62-f023edb-drawnset.tar.gz",
    "sha256": "329b7595da2abd7ecf159c666f5ea54bc393de242ef014bd0e6745c77ec52a8b",
}
AR6_DISTRIBUTION_FILE = "0fd0f62-derived-metrics-id-f023edb-drawnset.json"

FACTS_FAIR_DATA = {
    "url": "https://zenodo.org/records/18190680/files/fair2_climate_project_data.tgz",
    "fname": "fair2_climate_project_data.tgz",
    "sha256": "0774658862d66e368fd61aca6a5202492dbb6929c09abd09ce8d9091dee83f9c",
}


def _retrieve_and_untar(url: str, fname: str, sha256: str) -> Path:
    extract_dir = fname.removesuffix(".tar.gz").removesuffix(".tgz")
    pooch.retrieve(
        url,
        known_hash=f"sha256:{sha256}",
        fname=fname,
        path=CACHE_DIR,
        processor=pooch.Untar(extract_dir=extract_dir),
    )

    return CACHE_DIR / extract_dir


def get_magicc_ar6_configuration(**kwargs: object) -> MAGICCAR6AdapterConfiguration:
    """
    Get MAGICC v7.5.3 and the AR6 distribution from the temporary Google Drive copy

    Downloads (once, cached with pooch), unpacks
    and returns a configuration which points at them.

    Parameters
    ----------
    **kwargs
        Passed to `MAGICCAR6AdapterConfiguration` (e.g. `n_workers`)

    Returns
    -------
    :
        Configuration for the MAGICC AR6 adapters
    """
    magicc_root = _retrieve_and_untar(
        GOOGLE_DRIVE_URL.format(id=MAGICC_DOWNLOAD["id"]),
        MAGICC_DOWNLOAD["fname"],
        MAGICC_DOWNLOAD["sha256"],
    )
    distribution_dir = _retrieve_and_untar(
        GOOGLE_DRIVE_URL.format(id=AR6_DISTRIBUTION_DOWNLOAD["id"]),
        AR6_DISTRIBUTION_DOWNLOAD["fname"],
        AR6_DISTRIBUTION_DOWNLOAD["sha256"],
    )
    # pooch doesn't keep the executable bit
    for binary in (magicc_root / "bin").iterdir():
        binary.chmod(binary.stat().st_mode | 0o111)

    return MAGICCAR6AdapterConfiguration(
        magicc_root=magicc_root,
        ar6_probabilistic_distribution=distribution_dir / AR6_DISTRIBUTION_FILE,
        **kwargs,  # type: ignore[arg-type]
    )


def get_facts_fair_data() -> Path:
    """
    Get FACTS' fair2-climate input data (RCMIP and FaIR's calibration)

    Returns
    -------
    :
        Directory with the `rcmip` and `parameters` directories
    """
    return _retrieve_and_untar(
        FACTS_FAIR_DATA["url"], FACTS_FAIR_DATA["fname"], FACTS_FAIR_DATA["sha256"]
    )


def get_fair_files(data_dir: Path) -> FaIRFiles:
    """Get the FaIR files from FACTS' input data"""
    parameters = data_dir / "parameters"

    return FaIRFiles(
        calibration_file=parameters / "calibrated_constrained_parameters.csv",
        species_config_file=parameters
        / "species_configs_properties_calibration1.2.0.csv",
        volcanic_erf_file=parameters / "volcanic_ERF_1750-2101_timebounds.csv",
        solar_erf_file=parameters / "solar_erf_timebounds.csv",
    )


def get_rcmip_emissions_file(data_dir: Path) -> Path:
    """Get the RCMIP emissions file from FACTS' input data"""
    return data_dir / "rcmip" / "rcmip-emissions-annual-means-v5-1-0.csv"


def describe(
    output_dir: Path, *, pipeline_id: str, models: list[str], scenario: str
) -> None:
    """Print a summary of the output files"""
    print(f"\nOutput ({scenario}, relative to 1850-1900, 19-year smoothed)")
    for variable in OUTPUT_VARIABLES:
        for model in models:
            out_file = get_output_file(
                output_dir,
                pipeline_id=pipeline_id,
                model=model,
                label=variable.file_label,
            )
            ds = xr.load_dataset(out_file)
            da = ds[variable.name].isel(locations=0)
            scale, unit = (1e-22, "10^22 J") if variable.unit == "J" else (1.0, "K")
            print(
                f"\n{out_file.name}: {variable.name} ({variable.openscm_runner_variable})"
                f", {da.sizes['samples']} members, "
                f"{int(ds['years'].min())}-{int(ds['years'].max())}"
            )
            print(f"    {'year':>6} {'5%':>9} {'50%':>9} {'95%':>9} ({unit})")
            for year in (1950, 2000, 2020, 2050, 2100, 2200, 2300):
                if year not in ds["years"]:
                    continue

                values = da.sel(years=year).to_numpy() * scale
                p5, p50, p95 = np.percentile(values, [5, 50, 95])
                print(f"    {year:>6} {p5:>9.3f} {p50:>9.3f} {p95:>9.3f}")


def main() -> None:
    """Run the demo"""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--scenario", default="ssp245")
    parser.add_argument(
        "--models", nargs="+", default=list(MODELS), choices=list(MODELS)
    )
    parser.add_argument(
        "--n-members",
        type=int,
        default=None,
        help="Only run this many members of each ensemble (for testing only)",
    )
    parser.add_argument("--n-workers", type=int, default=os.cpu_count())
    parser.add_argument(
        "--output-dir", type=Path, default=Path("data/output-openscm-runner-demo")
    )
    parser.add_argument("--pipeline-id", default="openscm-runner-demo")
    args = parser.parse_args()

    data_dir = get_facts_fair_data()
    rcmip_emissions_file = get_rcmip_emissions_file(data_dir)

    # 1. Create the input
    # (can be changed for other scenarios e.g. CMIP7, SCI etc.,
    # what we have here just mirrors FACTS' current approach,
    # which only works for SSPs)
    rcmip = read_rcmip_scenario(rcmip_emissions_file, args.scenario)
    emissions = to_ar6_emissions_input(
        rcmip,
        scenario=args.scenario,
        last_year=LAST_YEAR,
        correct_nox=CORRECT_RCMIP_NOX,
    )

    # 2. Initialise the adapters
    # (This could also be done in `project_climate_openscm_runner`.
    # The question of where to do initialisation is a design choice,
    # I've gone for the simplest one here.)
    adapters = make_adapters(
        args.models,
        data_dir=data_dir,
        n_workers=args.n_workers,
        testing_only_n_members=args.n_members,
    )

    # 3. Run
    start = time.perf_counter()
    project_climate_openscm_runner(
        emissions,
        adapters,
        pipeline_id=args.pipeline_id,
        output_dir=args.output_dir,
        attrs={
            "Scenario emissions file": str(rcmip_emissions_file),
            "RCMIP NOx corrected": str(CORRECT_RCMIP_NOX),
        },
    )
    print(f"Ran {args.models} in {time.perf_counter() - start:.1f}s")

    describe(
        args.output_dir,
        pipeline_id=args.pipeline_id,
        models=args.models,
        scenario=args.scenario,
    )


if __name__ == "__main__":
    main()
