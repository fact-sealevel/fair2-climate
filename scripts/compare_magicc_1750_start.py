"""
Check MAGICC's AR6-style emissions from 1750 adapter

1. Is MAGICC's historical emissions input the same as RCMIP's (1750-2014)?
1. How different is the 1750-start adapter (emissions-driven from 1750)
   from the AR6 scenario adapter (concentration-driven until 2014,
   emissions-driven from 2015) for RCMIP ssp245?
   (With RCMIP's NOx not corrected, because MAGICC's history isn't.)
1. What effect does correcting RCMIP's NOx have on MAGICC?
1. Control: hold emissions at their 1750 values
   and switch natural forcing off. Is the response zero?

Like for the FaIR script, this isn't really relevant for FACTS developers.
It's a handy reference for me though potentially, so I've kept it.

How to run it (from the root of this repository):

```sh
uv sync --group demo
uv run --group demo python scripts/compare_magicc_1750_start.py --n-members 20
```

The input data is downloaded (and cached) as in
`scripts/demo_project_climate_openscm_runner.py`.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from openscm_runner.adapters.magicc_ar6 import (
    MAGICCAR6AdapterAR6EmissionsInput1750Start,
    MAGICCAR6AdapterAR6Scenario,
)
from openscm_runner.adapters.magicc_ar6.ar6_emissions_input_1750_start import (
    SECTOR_SPLIT_GASES,
    load_historical_emissions,
)
from openscm_runner.adapters.magicc_ar6.naming import to_magicc_emissions
from openscm_runner.output_specs import OutputSpecs


sys.path.insert(0, str(Path(__file__).parent))
from demo_project_climate_openscm_runner import (  # noqa: E402
    get_facts_fair_data,
    get_magicc_ar6_configuration,
    get_rcmip_emissions_file,
    read_rcmip_scenario,
    to_ar6_emissions_input,
)

LAST_YEAR = 2300
OUTPUTS = OutputSpecs(
    (
        "Surface Air Temperature Change",
        "Surface Air Ocean Blended Temperature Change",
        "Heat Content|Ocean",
        "Effective Radiative Forcing",
        "Effective Radiative Forcing|Anthropogenic",
        "Effective Radiative Forcing|CO2",
        "Effective Radiative Forcing|CH4",
        "Effective Radiative Forcing|N2O",
        "Effective Radiative Forcing|Aerosols",
        "Effective Radiative Forcing|Tropospheric Ozone",
        "Atmospheric Concentrations|CO2",
        "Atmospheric Concentrations|CH4",
        "Atmospheric Concentrations|N2O",
    )
)
YEARS = [1750, 1800, 1850, 1900, 1950, 2000, 2014, 2015, 2020, 2050, 2100, 2200, 2300]
"""Years to show"""

pd.set_option("display.width", 250)
pd.set_option("display.max_rows", 200)
pd.set_option("display.max_columns", 30)


def check_history(emissions: pd.DataFrame, magicc_root_config) -> None:  # noqa: ANN001
    """Compare MAGICC's historical emissions with the input's (1750-2014)"""
    history = load_historical_emissions(magicc_root_config.installation).droplevel(
        "unit"
    )
    inp = to_magicc_emissions(emissions).droplevel("unit").loc[:, 1750:2014]

    rows = []
    for gas in inp.index:
        if gas in SECTOR_SPLIT_GASES:
            magicc = history.loc[f"{gas}I"] + history.loc[f"{gas}B"]
        else:
            magicc = history.loc[gas]

        magicc = magicc.loc[1750:2014]
        diff = inp.loc[gas] - magicc
        scale = max(np.abs(magicc).max(), 1e-12)
        worst_year = int(np.abs(diff).idxmax())
        rows.append(
            {
                "gas": gas,
                "max |diff| / max |MAGICC|": np.abs(diff).max() / scale,
                "year of max |diff|": worst_year,
                "input": inp.loc[gas, worst_year],
                "MAGICC": magicc.loc[worst_year],
            }
        )

    df = (
        pd.DataFrame(rows)
        .set_index("gas")
        .sort_values("max |diff| / max |MAGICC|", ascending=False)
    )
    print("\n## 1. Input (RCMIP ssp245) vs MAGICC's historical emissions, 1750-2014")
    print(df.to_string(float_format=lambda x: f"{x:.3g}"))


def median_table(df: pd.DataFrame) -> pd.DataFrame:
    """Median over the ensemble of each variable"""
    out = df.groupby(["variable", "unit"]).median()
    out.columns = out.columns.astype(int)

    return out[[y for y in YEARS if y in out.columns]]


def median_diff(a: pd.DataFrame, b: pd.DataFrame) -> pd.DataFrame:
    """Median over the ensemble of b - a (matched by member)"""
    key = ["ensemble_member", "variable", "unit"]
    a = a.reset_index([n for n in a.index.names if n not in key], drop=True)
    b = b.reset_index([n for n in b.index.names if n not in key], drop=True)
    common = [y for y in YEARS if y in a.columns and y in b.columns]
    diff = b[common] - a.reindex(b.index)[common]

    return diff.groupby(["variable", "unit"]).median()


def centred_table(results: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Median temperature change relative to 1850-1900 for each run"""
    rows = {}
    years = [y for y in YEARS if y >= 1950]  # noqa: PLR2004
    for name, df in results.items():
        for variable in (
            "Surface Air Temperature Change",
            "Surface Air Ocean Blended Temperature Change",
        ):
            selected = df.xs(variable, level="variable")
            centred = selected.sub(
                selected.loc[:, 1850:1900].mean(axis="columns"), axis=0
            )
            rows[(variable, name)] = centred[years].median()

    return pd.DataFrame(rows).T


def run(adapter, inp: pd.DataFrame, *, allow_failures: bool = False) -> pd.DataFrame:  # noqa: ANN001
    """Run one input through an adapter"""
    (out,) = adapter((inp,), output_specs=OUTPUTS)
    if not allow_failures:
        return out.as_df()

    failed = [m for m in out.members if m.error is not None]
    if failed:
        first_error = str(failed[0].error).splitlines()
        print(
            f"\n{len(failed)} of {len(out.members)} members failed "
            f"(e.g. member {failed[0].ensemble_member}: "
            f"{[line for line in first_error if 'FATAL' in line or 'NaN' in line][:3]})"
        )

    succeeded = [m for m in out.members if m.error is None]
    print(f"Members that ran: {[m.ensemble_member for m in succeeded]}")

    return out.as_df(raise_if_any_failed=False)


def main() -> None:
    """Run the checks"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", default="ssp245")
    parser.add_argument("--n-members", type=int, default=20)
    parser.add_argument("--n-workers", type=int, default=os.cpu_count())
    parser.add_argument("--save-dir", type=Path, default=None)
    args = parser.parse_args()

    data_dir = get_facts_fair_data()
    config = get_magicc_ar6_configuration(
        n_workers=args.n_workers, testing_only_n_members=args.n_members
    )
    rcmip = read_rcmip_scenario(get_rcmip_emissions_file(data_dir), args.scenario)
    uncorrected = to_ar6_emissions_input(
        rcmip, scenario=args.scenario, last_year=LAST_YEAR, correct_nox=False
    )
    corrected = to_ar6_emissions_input(
        rcmip, scenario=args.scenario, last_year=LAST_YEAR, correct_nox=True
    )

    print(
        f"MAGICC, {args.scenario}, first {args.n_members} members of the AR6 distribution"
    )
    check_history(uncorrected, config)

    adapter_1750 = MAGICCAR6AdapterAR6EmissionsInput1750Start(configuration=config)
    adapter_ar6 = MAGICCAR6AdapterAR6Scenario(configuration=config)

    res_1750 = run(adapter_1750, uncorrected)
    res_ar6 = run(adapter_ar6, uncorrected.loc[:, 2015:])
    print(
        "\n## 2. 1750-start adapter vs AR6 scenario adapter (RCMIP NOx not corrected)"
    )
    print("\n### AR6 scenario adapter (median)")
    print(median_table(res_ar6).round(3).to_string())
    print("\n### 1750-start adapter (median)")
    print(median_table(res_1750).round(3).to_string())
    print("\n### 1750-start minus AR6 scenario adapter (median of member differences)")
    print(median_diff(res_ar6, res_1750).round(3).to_string())
    print("\n### Relative to 1850-1900 (as FACTS outputs), median")
    print(
        centred_table({"AR6 scenario adapter": res_ar6, "1750-start": res_1750})
        .round(3)
        .to_string()
    )

    res_1750_corrected = run(adapter_1750, corrected)
    print(
        "\n## 3. Effect of correcting RCMIP's NOx (1750-start adapter, corrected minus not)"
    )
    print(median_diff(res_1750, res_1750_corrected).round(3).to_string())

    # Control: emissions held at their 1750 values, no natural forcing
    control_input = pd.concat(
        [uncorrected[[1750]]] * uncorrected.shape[1], axis="columns"
    )
    control_input.columns = uncorrected.columns
    control = run(
        MAGICCAR6AdapterAR6EmissionsInput1750Start(
            configuration=config, testing_only_zero_natural_forcing=True
        ),
        control_input,
        allow_failures=True,
    )
    print(
        "\n## 4. Control: emissions held at 1750 values, natural forcing off (median)"
    )
    print(median_table(control).round(4).to_string())

    if args.save_dir is not None:
        args.save_dir.mkdir(parents=True, exist_ok=True)
        for name, df in (
            ("ar6-scenario-adapter", res_ar6),
            ("1750-start", res_1750),
            ("1750-start-nox-corrected", res_1750_corrected),
            ("control", control),
        ):
            df.to_csv(args.save_dir / f"magicc_{args.scenario}_{name}.csv")


if __name__ == "__main__":
    main()
