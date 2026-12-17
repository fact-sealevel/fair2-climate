"""
Project climate with any model supported by openscm-runner

A demonstration of how `fair2_project_climate` could become a function
that runs any adapter openscm-runner supports
(see `NOTES.md` for the open questions).

Needs the `demo` dependency group (`uv sync --group demo`).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import xarray as xr
from openscm_runner.adapters.magicc_ar6 import (
    MAGICCAR6AdapterAR6EmissionsInput1750Start,
    MAGICCAR6AdapterConfiguration,
)
from openscm_runner.ar6_emissions_input_1750_start import (
    AdapterAR6EmissionsInput1750Start,
    run_ar6_emissions_input_1750_start,
)
from openscm_runner.output_specs import OutputSpecs

from fair2_climate.fair2_climate_project import CenterSmooth
from fair2_climate.fair_adapter import FaIRAdapterAR6EmissionsInput1750Start, FaIRFiles
from fair2_climate.rcmip import read_rcmip_scenario, to_ar6_emissions_input

# ---------------------------------------------------------------------------
# Picking the models to run
# ---------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class AdapterSetup:
    """
    Everything needed to make the adapters

    Each adapter only uses the pieces it needs,
    so only the pieces for the models you run have to be given.
    """

    magicc_ar6_configuration: MAGICCAR6AdapterConfiguration | None = None
    """Configuration for the MAGICC AR6 adapter"""

    fair_files: FaIRFiles | None = None
    """Files that define the FaIR setup"""

    testing_only_n_members: int | None = None
    """
    Only run the first this many members of each model's ensemble

    /// warning | For testing only
    Each adapter runs a fixed ensemble, the one it has been set up (and vetted) with.
    If you change the number of members, the results are no longer
    the ones of that setup: don't use them for anything other than testing.
    ///
    """


def _make_magicc_ar6(setup: AdapterSetup) -> AdapterAR6EmissionsInput1750Start:
    if setup.magicc_ar6_configuration is None:
        msg = "MAGICCAR6 needs `magicc_ar6_configuration`"
        raise ValueError(msg)

    configuration = setup.magicc_ar6_configuration
    if setup.testing_only_n_members is not None:
        configuration = dataclasses.replace(
            configuration, testing_only_n_members=setup.testing_only_n_members
        )

    return MAGICCAR6AdapterAR6EmissionsInput1750Start(configuration=configuration)


def _make_fair(setup: AdapterSetup) -> AdapterAR6EmissionsInput1750Start:
    if setup.fair_files is None:
        msg = "FaIR needs `fair_files`"
        raise ValueError(msg)

    return FaIRAdapterAR6EmissionsInput1750Start(
        files=setup.fair_files, testing_only_n_members=setup.testing_only_n_members
    )


ADAPTER_FACTORIES: dict[
    str, Callable[[AdapterSetup], AdapterAR6EmissionsInput1750Start]
] = {
    "MAGICCAR6": _make_magicc_ar6,
    "FaIR-2.1.4-calibration-1.2.0": _make_fair,
}
"""
Model name to the function that makes its adapter

The name identifies everything that determines the model's response,
e.g. for FaIR, both the model version and the calibration.

This is one way of answering "how do I pick the models to run?".
FACTS developers can pick a different pattern if they want
(e.g. entry points, so models can be added without changing this module).
"""


def get_adapter(model: str, setup: AdapterSetup) -> AdapterAR6EmissionsInput1750Start:
    """
    Get the adapter for a model

    Parameters
    ----------
    model
        Model name (a key of [ADAPTER_FACTORIES][(m).])

    setup
        Everything needed to make the adapter

    Returns
    -------
    :
        Adapter

    Raises
    ------
    ValueError
        `model` isn't known, or `setup` doesn't have what the model needs
    """
    try:
        factory = ADAPTER_FACTORIES[model]
    except KeyError:
        msg = f"Unknown model {model!r}. Known models: {sorted(ADAPTER_FACTORIES)}"
        raise ValueError(msg) from None

    return factory(setup)


# ---------------------------------------------------------------------------
# Outputs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OutputVariable:
    """An output we write, and how"""

    openscm_runner_variable: str
    """openscm-runner's name for the variable"""

    name: str
    """Name of the variable in the netCDF file"""

    file_label: str
    """Label used in the file name"""

    unit: str
    """Unit to write in (as understood by openscm-units)"""

    netcdf_units: str
    """
    The netCDF's `units` attribute

    The same as `fair2_project_climate`'s, in case anything downstream checks it.
    """


OUTPUT_VARIABLES: tuple[OutputVariable, ...] = (
    # TODO: clarify whether FACTS wants GMST
    # ("Surface Air Ocean Blended Temperature Change")
    # or GSAT ("Surface Air Temperature Change").
    # `fair2_project_climate` writes FaIR's surface temperature (GSAT)
    # into its "gsat" file.
    OutputVariable(
        openscm_runner_variable="Surface Air Ocean Blended Temperature Change",
        name="surface_temperature",
        file_label="gmst",
        unit="K",
        netcdf_units="degC",
    ),
    # TODO: `fair2_project_climate` writes FaIR's `ocean_heat_content_change`,
    # which is the change in total Earth system heat content ("Heat Content"),
    # not ocean heat content ("Heat Content|Ocean").
    # FACTS needs to decide which it wants.
    OutputVariable(
        openscm_runner_variable="Heat Content|Ocean",
        name="ocean_heat_content",
        file_label="ohc",
        unit="J",
        netcdf_units="J",
    ),
    # TODO: `fair2_project_climate` also writes FaIR's two deep ocean layer
    # temperatures. These aren't a standard openscm-runner output.
    # It's an open question whether FACTS can switch to ocean heat content
    # (e.g. by layer) or whether models have to provide ocean layer temperatures
    # (and openscm-runner has to support them as an output).
)
"""
The outputs we write (hard-coded for now)

`fair2_project_climate` writes more (see the TODOs).
"""


def get_output_file(
    output_dir: Path, *, pipeline_id: str, model: str, label: str
) -> Path:
    """
    Get the file we write an output to

    One file per model and variable for now.
    FACTS developers would have to decide what they want
    (e.g. one file with a `model` dimension), changing this is easy.

    Parameters
    ----------
    output_dir
        Directory to write into

    pipeline_id
        FACTS pipeline ID

    model
        Model name

    label
        Variable label (e.g. `"gmst"`)

    Returns
    -------
    :
        Path of the file
    """
    return output_dir / f"{pipeline_id}_{model}_{label}.nc"


# ---------------------------------------------------------------------------
# The function
# ---------------------------------------------------------------------------


def project_climate_openscm_runner(  # noqa: PLR0913
    scenario: str,
    rcmip_emissions_file: Path | str,
    models: Sequence[str],
    *,
    adapter_setup: AdapterSetup,
    pipeline_id: str,
    output_dir: Path | str,
    last_year: int = 2300,
    cyear_start: int = 1850,
    cyear_end: int = 1900,
    smooth_win: int = 19,
    correct_rcmip_nox: bool = True,
) -> None:
    """
    Project climate for an RCMIP emissions scenario with each model

    1. Join the input scenario with history if needed
    1. Shape the data into openscm-runner's form
       (AR6-style emissions from 1750)
    1. Run with openscm-runner, with hard-coded output variables
       ([OUTPUT_VARIABLES][(m).])
    1. Post-process (centre and smooth, as `fair2_project_climate` does)
    1. Write the output to netCDF (one file per model and variable,
       see [get_output_file][(m).])

    Parameters
    ----------
    scenario
        RCMIP scenario to run (e.g. `"ssp245"`)

    rcmip_emissions_file
        RCMIP emissions file

    models
        Models to run (see [ADAPTER_FACTORIES][(m).] for the options)

    adapter_setup
        Everything needed to make the models' adapters

    pipeline_id
        FACTS pipeline ID (used in the output file names)

    output_dir
        Directory to write the output into

    last_year
        Last year to run

    cyear_start
        First year of the period the output is centred on

    cyear_end
        Last year of the period the output is centred on

    smooth_win
        Number of years to smooth the output over

    correct_rcmip_nox
        Whether to correct RCMIP's NOx emissions
        (see `fair2_climate.rcmip.correct_rcmip_nox`).
        This applies to every model.
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    # 1. Join the input scenario with history if needed
    rcmip = read_rcmip_scenario(rcmip_emissions_file, scenario)

    # 2. Shape the data into openscm-runner's form
    emissions = to_ar6_emissions_input(
        rcmip, scenario=scenario, last_year=last_year, correct_nox=correct_rcmip_nox
    )

    # 3. Run with openscm-runner
    adapters = tuple(get_adapter(model, adapter_setup) for model in models)
    results = run_ar6_emissions_input_1750_start(
        (emissions,),
        adapters=adapters,
        output_specs=OutputSpecs(
            tuple(v.openscm_runner_variable for v in OUTPUT_VARIABLES)
        ),
    )
    results.raise_if_any_failed()

    for model, result in zip(models, results, strict=True):
        (output,) = result.outputs
        raw = output.as_df()
        for variable in OUTPUT_VARIABLES:
            values, members = get_member_values(raw, variable)

            # 4. Post-process
            processed = post_process(
                values,
                years=np.array(raw.columns, dtype=int),
                cyear_start=cyear_start,
                cyear_end=cyear_end,
                smooth_win=smooth_win,
            )

            # 5. Write output to netCDF
            write_output(
                processed,
                members=members,
                years=np.array(raw.columns, dtype=int),
                variable=variable,
                out_file=get_output_file(
                    output_dir,
                    pipeline_id=pipeline_id,
                    model=model,
                    label=variable.file_label,
                ),
                attrs={
                    "Source": "FACTS",
                    "Date Created": str(datetime.now()),
                    "Description": (
                        f"{model} run with openscm-runner "
                        "(AR6-style emissions from 1750, "
                        f"adapter: {type(result.adapter).__name__})"
                    ),
                    "Model": model,
                    "openscm-runner variable": variable.openscm_runner_variable,
                    "Scenario emissions file": str(rcmip_emissions_file),
                    "Scenario": scenario,
                    "RCMIP NOx corrected": str(correct_rcmip_nox),
                    "Centered": f"{cyear_start}-{cyear_end} mean",
                    "Smoothing window": f"{smooth_win} years",
                },
            )

    # 6. Return None


def get_member_values(
    raw: pd.DataFrame, variable: OutputVariable
) -> tuple[np.ndarray[Any, Any], list[str]]:
    """
    Get one variable's values for each ensemble member

    Parameters
    ----------
    raw
        Output of an adapter (`OpenSCMRunnerOutput.as_df()`)

    variable
        Variable to get (converted to `variable.unit`)

    Returns
    -------
    values :
        Values, (members, years)

    members :
        Ensemble member IDs, in order
    """
    import openscm_units  # noqa: PLC0415

    selected = raw.xs(variable.openscm_runner_variable, level="variable")
    (unit,) = selected.index.get_level_values("unit").unique()
    # Parse as a quantity, as some units have a scale (e.g. MAGICC's "10^22 J")
    factor = openscm_units.unit_registry(unit).to(variable.unit).magnitude
    members = [str(m) for m in selected.index.get_level_values("ensemble_member")]

    return selected.to_numpy(dtype=float) * factor, members


def post_process(
    values: np.ndarray[Any, Any],
    *,
    years: np.ndarray[Any, Any],
    cyear_start: int,
    cyear_end: int,
    smooth_win: int,
) -> np.ndarray[Any, Any]:
    """
    Post-process the output

    Centre (relative to the mean over `cyear_start` to `cyear_end`)
    and smooth, as `fair2_project_climate` does.

    `fair2_project_climate` also picks `nsamps` samples
    (the first `nsamps` members, or a random draw with replacement
    if `nsamps` is more than the number of members).
    We don't do that here (we write every member), see `NOTES.md`.

    Parameters
    ----------
    values
        Values (members, years)

    years
        Years

    cyear_start
        First year of the centring period

    cyear_end
        Last year of the centring period

    smooth_win
        Smoothing window (years)

    Returns
    -------
    :
        Post-processed values (members, years)
    """
    return np.asarray(
        CenterSmooth(
            values,
            years,
            cyear_start=cyear_start,
            cyear_end=cyear_end,
            smooth_win=smooth_win,
        )
    )


def write_output(  # noqa: PLR0913
    values: np.ndarray[Any, Any],
    *,
    members: list[str],
    years: np.ndarray[Any, Any],
    variable: OutputVariable,
    out_file: Path,
    attrs: dict[str, str],
) -> None:
    """
    Write an output to netCDF

    The layout is the same as `fair2_project_climate`'s
    single-variable files (e.g. its GSAT file):
    (samples, years, locations), with a single location (-1, global).
    The ensemble member IDs are kept too.

    Parameters
    ----------
    values
        Values (members, years)

    members
        Ensemble member IDs

    years
        Years

    variable
        Variable being written

    out_file
        File to write

    attrs
        Global attributes
    """
    ds = xr.Dataset(
        {
            variable.name: (
                ("samples", "years", "locations"),
                values[:, :, np.newaxis],
                {"units": variable.netcdf_units},
            ),
            "ensemble_member": (("samples",), np.array(members, dtype=str)),
            "lat": (("locations"), [np.inf]),
            "lon": (("locations"), [np.inf]),
        },
        coords={
            "years": years,
            "locations": [-1],
            "samples": np.arange(len(members)),
        },
        attrs=attrs,
    )
    ds.to_netcdf(
        out_file,
        encoding={variable.name: {"dtype": "float32", "zlib": True, "complevel": 4}},
        engine="netcdf4",
    )
