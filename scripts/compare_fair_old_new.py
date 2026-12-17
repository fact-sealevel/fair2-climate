"""
Compare `fair2_project_climate` with FaIR run via openscm-runner

Checks that the openscm-runner route (`FaIRAdapterAR6EmissionsInput1750Start`,
RCMIP input via the demo script's pre-processing, the same post-processing)
reproduces `fair2_project_climate`,
then shows the effect of each difference between the two.

This isn't really relevant for FACTS developers,
but does bring up some questions for writing an OpenSCM-Runner adapter for FaIR
(so I've kept it here so I can refer to it in those discussions).

How to run it (from the root of this repository):

```sh
uv sync --group demo
uv run --group demo python scripts/compare_fair_old_new.py --n-members 50
```

The input data is downloaded (and cached) as in
`scripts/demo_project_climate_openscm_runner.py`.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

import numpy as np
import xarray as xr
from openscm_runner.adapters.fair_v2_1_4_calibration_v1_2_0 import (
    FaIRAdapterAR6EmissionsInput1750Start,
)
from openscm_runner.adapters.fair_v2_1_4_calibration_v1_2_0.ar6_emissions_input_1750_start import (  # noqa: E501
    GMST_OVER_GSAT,
    OCEAN_SHARE_OF_HEAT_CONTENT,
)
from openscm_runner.ar6_emissions_input_1750_start import (
    run_ar6_emissions_input_1750_start,
)
from openscm_runner.output_specs import OutputSpecs

from fair2_climate.fair2_climate_project import fair2_project_climate
from fair2_climate.openscm_runner_project import (
    OutputVariable,
    get_member_values,
    post_process,
)

sys.path.insert(0, str(Path(__file__).parent))
from demo_project_climate_openscm_runner import (  # noqa: E402
    get_facts_fair_data,
    get_fair_files,
    get_rcmip_emissions_file,
    get_rcmip_nox_aviation,
    read_rcmip_scenario,
    to_ar6_emissions_input,
)

LAST_YEAR = 2300
GSAT = OutputVariable(
    "Surface Air Temperature Change", "surface_temperature", "gsat", "K", "degC"
)
HEAT_CONTENT = OutputVariable("Heat Content", "ocean_heat_content", "ohc", "J", "J")
CENTRING = {"cyear_start": 1850, "cyear_end": 1900, "smooth_win": 19}


def run_old(
    data_dir: Path, *, scenario: str, n_members: int, out_dir: Path
) -> dict[str, np.ndarray]:
    """Run `fair2_project_climate`, return (samples, years) arrays"""
    fair_files = get_fair_files(data_dir)
    rcmip_dir = data_dir / "rcmip"
    files = {
        k: out_dir / f"old_{k}.nc" for k in ("climate", "gsat", "oceantemp", "ohc")
    }
    # The old function wants strings (as its CLI passes)
    fair2_project_climate(
        scenario=scenario,
        rcmip_concentration_file=str(
            rcmip_dir / "rcmip-concentrations-annual-means-v5-1-0.csv"
        ),
        rcmip_forcing_file=str(
            rcmip_dir / "rcmip-radiative-forcing-annual-means-v5-1-0.csv"
        ),
        rcmip_emissions_file=str(get_rcmip_emissions_file(data_dir)),
        calibration_file=str(fair_files.calibration_file),
        species_config_file=str(fair_files.species_config_file),
        volcanic_erf=str(fair_files.volcanic_erf_file),
        solar_erf=str(fair_files.solar_erf_file),
        reference_year=1750,
        pipeline_id="compare",
        nsamps=n_members,
        pyear_start=2020,
        pyear_end=2100,
        seed=1234,
        output_climate_file=str(files["climate"]),
        output_gsat_file=str(files["gsat"]),
        output_oceantemp_file=str(files["oceantemp"]),
        output_ohc_file=str(files["ohc"]),
        **CENTRING,
    )

    return {
        "gsat": xr.load_dataset(files["gsat"])["surface_temperature"]
        .isel(locations=0)
        .to_numpy(),
        "ohc": xr.load_dataset(files["ohc"])["ocean_heat_content"]
        .isel(locations=0)
        .to_numpy(),
        "years": xr.load_dataset(files["gsat"])["years"].to_numpy(),
    }


def run_new(  # noqa: PLR0913
    data_dir: Path,
    *,
    scenario: str,
    n_members: int,
    start_of_year: bool,
    nox_aviation_from_rcmip: bool,
    correct_nox: bool = True,
    variables: tuple[OutputVariable, ...] = (GSAT, HEAT_CONTENT),
    control: bool = False,
    post_process_output: bool = True,
) -> dict[str, np.ndarray]:
    """
    Run FaIR via openscm-runner, post-process, return (members, years) arrays

    If `control`, emissions are held at their 1750 values
    and natural forcing is switched off.
    """
    rcmip = read_rcmip_scenario(get_rcmip_emissions_file(data_dir), scenario)
    emissions = to_ar6_emissions_input(
        rcmip, scenario=scenario, last_year=LAST_YEAR, correct_nox=correct_nox
    )
    if control:
        held = np.repeat(emissions[[1750]].to_numpy(), emissions.shape[1], axis=1)
        emissions = emissions.copy()
        emissions.loc[:, :] = held
    adapter = FaIRAdapterAR6EmissionsInput1750Start(
        files=get_fair_files(data_dir),
        testing_only_n_members=n_members,
        testing_only_start_of_year_output=start_of_year,
        testing_only_nox_aviation=(
            get_rcmip_nox_aviation(rcmip, last_year=LAST_YEAR)
            if nox_aviation_from_rcmip
            else None
        ),
        testing_only_zero_natural_forcing=control,
    )
    res = run_ar6_emissions_input_1750_start(
        (emissions,),
        adapters=(adapter,),
        output_specs=OutputSpecs(tuple(v.openscm_runner_variable for v in variables)),
    )
    res.raise_if_any_failed()
    raw = res[0].outputs[0].as_df()
    years = np.array(raw.columns, dtype=int)
    out = {"years": years}
    for v in variables:
        values, _ = get_member_values(raw, v)
        out[v.file_label] = (
            post_process(values, years=years, **CENTRING)
            if post_process_output
            else values
        )

    return out


def summarise(name: str, a: dict, b: dict) -> None:
    """Print the differences between two sets of results (b - a)"""
    print(f"\n{name}")
    for key, scale, unit in (("gsat", 1.0, "K"), ("ohc", 1e-22, "10^22 J")):
        diff = (b[key] - a[key]) * scale
        rel = np.abs(b[key] - a[key]).max() / np.abs(a[key]).max()
        print(
            f"  {key}: max |diff| {np.abs(diff).max():.3g} {unit} (relative to max |value|: {rel:.2g})"
        )
        for year in (1900, 2000, 2020, 2050, 2100, 2300):
            i = int(np.flatnonzero(a["years"] == year)[0])
            print(
                f"    {year}: median {np.median(a[key][:, i]) * scale:8.3f} -> "
                f"{np.median(b[key][:, i]) * scale:8.3f} "
                f"(median diff {np.median(diff[:, i]):+.4f})"
            )


def main() -> None:
    """Run the comparison"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", default="ssp245")
    parser.add_argument("--n-members", type=int, default=50)
    args = parser.parse_args()

    data_dir = get_facts_fair_data()
    with tempfile.TemporaryDirectory() as tmp:
        old = run_old(
            data_dir,
            scenario=args.scenario,
            n_members=args.n_members,
            out_dir=Path(tmp),
        )

    common = {"scenario": args.scenario, "n_members": args.n_members}
    same_setup = run_new(
        data_dir, start_of_year=True, nox_aviation_from_rcmip=True, **common
    )
    no_aviation = run_new(
        data_dir, start_of_year=True, nox_aviation_from_rcmip=False, **common
    )
    annual_mean = run_new(
        data_dir, start_of_year=False, nox_aviation_from_rcmip=True, **common
    )
    default = run_new(
        data_dir, start_of_year=False, nox_aviation_from_rcmip=False, **common
    )
    no_nox_correction = run_new(
        data_dir,
        start_of_year=False,
        nox_aviation_from_rcmip=False,
        correct_nox=False,
        **common,
    )

    if not np.array_equal(old["years"], same_setup["years"]):
        msg = f"Years differ: {old['years'][[0, -1]]} {same_setup['years'][[0, -1]]}"
        raise AssertionError(msg)

    print(
        f"FaIR, {args.scenario}, first {args.n_members} members, all centred on 1850-1900, 19-year smoothed"
    )
    print(
        f"(GMST = GSAT x {GMST_OVER_GSAT:.4f} and ocean heat content = heat content x "
        f"{OCEAN_SHARE_OF_HEAT_CONTENT} in the new route, so only GSAT and heat content are compared)"
    )
    summarise(
        "1. Old vs new with the same setup (start-of-year output, aviation NOx from RCMIP)",
        old,
        same_setup,
    )
    summarise(
        "2. Effect of no aviation NOx (so no contrails) (start-of-year output)",
        same_setup,
        no_aviation,
    )
    summarise(
        "3. Effect of annual-mean rather than start-of-year output (with aviation NOx)",
        same_setup,
        annual_mean,
    )
    summarise(
        "4. Old vs the new route's defaults (annual means, no aviation NOx)",
        old,
        default,
    )
    summarise(
        "5. Effect of not correcting RCMIP's NOx (new route's defaults otherwise)",
        default,
        no_nox_correction,
    )

    print(
        "\n6. Control: emissions held at 1750 values, natural forcing off (not centred or smoothed)"
    )
    erf = OutputVariable("Effective Radiative Forcing", "erf", "erf", "W/m^2", "W/m^2")
    for correct_nox in (True, False):
        control = run_new(
            data_dir,
            start_of_year=False,
            nox_aviation_from_rcmip=False,
            correct_nox=correct_nox,
            control=True,
            post_process_output=False,
            variables=(GSAT, HEAT_CONTENT, erf),
            **common,
        )
        print(f"  RCMIP NOx corrected: {correct_nox}")
        for key, scale, unit in (
            ("erf", 1.0, "W/m^2"),
            ("gsat", 1.0, "K"),
            ("ohc", 1e-22, "10^22 J"),
        ):
            line = ", ".join(
                f"{year}: {np.median(control[key][:, int(np.flatnonzero(control['years'] == year)[0])]) * scale:+.3f}"
                for year in (1751, 1850, 1900, 2000, 2100, 2300)
            )
            spread = np.percentile(control[key][:, -100:] * scale, [5, 95])
            print(
                f"    {key} median ({unit}) {line}; 5-95% over the last 100 years {spread[0]:+.3f} to {spread[1]:+.3f}"
            )


if __name__ == "__main__":
    main()
