"""
Demo: project climate with any openscm-runner adapter

Runs an RCMIP scenario through `project_climate_openscm_runner`
with MAGICC (AR6 setup) and FaIR (v2.1.4, calibration v1.2.0),
then describes the output.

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
import pooch
import xarray as xr
from openscm_runner.adapters.magicc_ar6 import MAGICCAR6AdapterConfiguration

from fair2_climate.fair_adapter import FaIRFiles
from fair2_climate.openscm_runner_project import (
    ADAPTER_FACTORIES,
    OUTPUT_VARIABLES,
    AdapterSetup,
    get_output_file,
    project_climate_openscm_runner,
)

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
        "--models",
        nargs="+",
        default=list(ADAPTER_FACTORIES),
        choices=list(ADAPTER_FACTORIES),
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
    setup = AdapterSetup(
        magicc_ar6_configuration=(
            get_magicc_ar6_configuration(n_workers=args.n_workers)
            if "MAGICCAR6" in args.models
            else None
        ),
        fair_files=get_fair_files(data_dir),
        testing_only_n_members=args.n_members,
    )

    start = time.perf_counter()
    project_climate_openscm_runner(
        args.scenario,
        get_rcmip_emissions_file(data_dir),
        args.models,
        adapter_setup=setup,
        pipeline_id=args.pipeline_id,
        output_dir=args.output_dir,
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
