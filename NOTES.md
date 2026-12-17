# Notes: running any openscm-runner model from FACTS (prototype)

A demonstration of turning `fair2_project_climate` into
`project_climate_openscm_runner`, which runs any model openscm-runner supports.
This is a prototype for discussion, not a finished design.

## What's here

- `src/fair2_climate/openscm_runner_project.py`:
  `project_climate_openscm_runner` and the model registry (`get_adapter`).
- `src/fair2_climate/rcmip.py`: reading RCMIP emissions
  into openscm-runner's AR6-style emissions input (including the NOx correction).
- `src/fair2_climate/fair_adapter.py`: an openscm-runner-style adapter
  for FaIR v2.1.4 with calibration v1.2.0, the same setup as `fair2_project_climate`.
- `scripts/demo_project_climate_openscm_runner.py`: the demo.
  It downloads (and caches, with pooch) everything it needs.
  ```sh
  uv sync --group demo
  # Quick (10 members of each model, for testing only)
  uv run --group demo python scripts/demo_project_climate_openscm_runner.py --n-members 10
  # Full (600 MAGICC members, 1001 FaIR members)
  uv run --group demo python scripts/demo_project_climate_openscm_runner.py
  ```
- `scripts/compare_fair_old_new.py`: `fair2_project_climate`
  vs FaIR via openscm-runner.
- `scripts/compare_magicc_1750_start.py`: checks of the MAGICC adapter
  (history, the AR6 scenario adapter, the NOx correction, a control run).

In openscm-runner (branch `facts2-prototype`):

- `openscm_runner.ar6_emissions_input_1750_start`: the new input type
  (`AR6EmissionsInput1750Start`, `verify_ar6_emissions_input_1750_start`),
  protocol (`AdapterAR6EmissionsInput1750Start`) and run function
  (`run_ar6_emissions_input_1750_start`).
- `openscm_runner.adapters.magicc_ar6.MAGICCAR6AdapterAR6EmissionsInput1750Start`:
  the MAGICC adapter (its module docstring describes the setup in detail).
- New MAGICC outputs: `"Surface Air Ocean Blended Temperature Change"` (GMST),
  `"Heat Content"` and `"Heat Content|Ocean"`.

openscm-runner is pinned (non-editable) to commit `f8fc88e`
on the `facts2-prototype` branch on GitHub
(`[tool.uv.sources]` in `pyproject.toml`).
The full demo gives byte-identical output with the editable local install
and the pinned GitHub install.

## How it works

`project_climate_openscm_runner(scenario, rcmip_emissions_file, models, ...)`:

1. Reads the scenario from RCMIP, joined with RCMIP's `historical` if needed
   (RCMIP's SSPs already include history).
2. Shapes it into openscm-runner's input: the 52 AR6 emissions species,
   from 1750, emissions only. The same input goes to every model.
3. Runs each model (`models` is a list of names, e.g.
   `["MAGICCAR6", "FaIR-2.1.4-calibration-1.2.0"]`) with hard-coded outputs.
4. Centres on 1850-1900 and smooths (19 years), as `fair2_project_climate` does.
5. Writes one netCDF per model per variable, e.g.
   `{pipeline_id}_MAGICCAR6_gmst.nc`, with the same layout as
   `fair2_project_climate`'s files: `(samples, years, locations)`,
   plus the ensemble member IDs.
   **FACTS developers would have to decide on the layout**
   (e.g. one file with a `model` dimension). This is easy to change.

The input is emissions only, AR6/CMIP6-style, from 1750.
The run starts from the AR6 (CMIP6) 1750 state,
so this isn't a CMIP7 setup and it isn't a CMIP experiment.

### Picking models

`get_adapter(model, setup)` looks the name up in `ADAPTER_FACTORIES`.
The name identifies everything that determines the model's response:
for FaIR, that's the model version *and* the calibration
(`FaIR-2.1.4-calibration-1.2.0`;
the calibration is https://zenodo.org/records/8399112, v1.2.0,
made with FaIR v2.1.1, 1001 members).
Unknown names raise an error which lists the known ones.

### Fixed ensembles

Each model runs its fixed ensemble (600 members for MAGICCAR6,
1001 for FaIR): the ensemble is part of the model's (vetted) setup.
`AdapterSetup.testing_only_n_members` runs only the first n members.
**This is for testing only**: if you change the members, the results are
no longer those of the vetted setup (it's a different, unvetted, setup).

`fair2_project_climate` also has `nsamps` and `seed`:
it uses the first `nsamps` members if `nsamps <= 1001`,
otherwise draws with replacement.
`project_climate_openscm_runner` doesn't do this: it writes every member.
If FACTS needs a fixed number of samples (e.g. to combine with other modules),
that's a post-processing step for FACTS to decide on
(and it should be the same for every model).

### Natural forcing belongs to each adapter

Solar and volcanic forcing aren't part of the input:
each adapter uses the natural forcing its model was calibrated with
(MAGICC: its AR6/CMIP6 files; FaIR: FACTS' solar and volcanic files,
with the calibration's scalings, as in `fair2_project_climate`).
For testing, both adapters can switch natural forcing off
(`testing_only_zero_natural_forcing`).

### FaIR via openscm-runner: what differs from `fair2_project_climate`

FaIR through `project_climate_openscm_runner` (the openscm-runner adapter route)
differs from `fair2_project_climate` in two ways
(numbers below, under "FaIR: `fair2_project_climate` vs FaIR via openscm-runner"):

- **No contrails.** FaIR's contrail forcing is driven by aviation NOx
  emissions (`NOx aviation`). AR6-style scenarios don't give any aviation
  information (they only have total NOx), so the adapter's aviation NOx
  emissions are zero and FaIR has no contrail forcing.
  This lowers GSAT by about 0.03 K in 2020 and 0.1 K in 2100 (median).
  **Getting FaIR's contrails back would need a custom solution**
  (e.g. aviation emissions as an extra input, or deriving them from
  other information). `fair2_project_climate` gets aviation NOx from RCMIP's
  sectoral data, which AR6-style scenarios don't have.
  (`testing_only_nox_aviation` lets you pass aviation NOx in,
  to compare with `fair2_project_climate`; it's for testing only.)
- **Annual means rather than start-of-year values.** FaIR calculates
  temperatures and heat content on timebounds (the start of each year).
  `fair2_project_climate` writes the start-of-year value, labelled with the year.
  The adapter returns annual means (the mean of the value at the start of
  the year and at the start of the next year), which is what the other
  models return. This raises GSAT by about 0.01 K around 2020-2050
  and 0.003 K in 2100 (median).
  (`testing_only_start_of_year_output` gives start-of-year values,
  to compare with `fair2_project_climate`.)

With both testing-only switches set, the adapter reproduces
`fair2_project_climate` to float32 precision.

### The NOx correction (RCMIP only)

RCMIP's NOx burning emissions (from GFED) are NO, labelled as NOx (i.e. NO2),
so RCMIP's `Emissions|NOx` total is too low.
`fair2_project_climate` (and FaIR's calibration) use the sum of the sectors,
with the burning sectors converted from NO to NO2
(1750: 19.42 Mt NO2/yr rather than 12.74).

- The correction is applied in the RCMIP-reading step
  (`fair2_climate.rcmip.correct_rcmip_nox`), so it applies to every model,
  never only to FaIR (`correct_rcmip_nox=True` by default).
- **Don't apply it to data that isn't RCMIP's**: if the NOx emissions are
  already correct, it makes them wrong
  (and AR6-style data doesn't have the sectors anyway).
- MAGICC's own historical NOx emissions are the uncorrected RCMIP total.
  FaIR's calibration uses the corrected values
  (its baseline NOx emissions are the corrected 1750 value, 19.42).
  So each model's calibration assumes different NOx history.
- The effect is small: correcting NOx changes ssp245 GSAT by
  less than 0.005 K for MAGICC and about +0.01 K for FaIR
  (FaIR with uncorrected NOx: +0.010 K in 2020, +0.009 K in 2100).

## Outputs: open questions for FACTS

- **GMST or GSAT?** `fair2_project_climate`'s "gsat" file holds
  FaIR's surface temperature. We write GMST
  (`"Surface Air Ocean Blended Temperature Change"`) for now.
    - MAGICC calculates GMST (`SURFACE_MIXEDLAYERTEMP`,
      which pymagicc maps to "Surface Air Ocean Blended Temperature Change")
      and GSAT (`SURFACE_TEMP`). GMST is about GSAT / 1.06.
    - FaIR doesn't calculate GMST: we use GSAT / 1.04
      (the default of openscm-runner v1's FaIR adapter).
      This constant is a choice to revisit.
- **Ocean heat content or total heat content?**
    - FaIR's `ocean_heat_content_change` is the integral of the
      top-of-atmosphere imbalance over the whole Earth, i.e. the change in
      total Earth system heat content, despite its name.
      `fair2_project_climate` writes this into its "ohc" file.
    - MAGICC: `HEATCONTENT_AGGREG_TOTAL` is the ocean
      (pymagicc: "Heat Content|Ocean"), `HEATCONTENT_EBALANCE_TOTAL` is the total
      ("Heat Content"). The ocean is about 91% of the total.
      MAGICC writes these in 10^22 J (we convert to J).
    - For FaIR, "Heat Content|Ocean" is 0.92 x the total
      (openscm-runner v1's FaIR adapter default; AR6 WG1 Ch 7 gives 91%
      for 1971-2018). Another constant to revisit.
    - We write "Heat Content|Ocean" for now.
- **Ocean layer temperatures.** `fair2_project_climate` also writes
  FaIR's three-layer temperatures (for the thermal expansion modules).
  These aren't a standard openscm-runner output (most models don't have
  three layers). It's an open question whether FACTS can move to ocean heat
  content (perhaps by layer/depth), or whether models have to provide
  layer temperatures (and openscm-runner has to support them as an output).

## The temporary Google Drive copy of MAGICC

The demo downloads MAGICC v7.5.3 and the AR6 probabilistic distribution
from a temporary Google Drive copy, to save signing up to magicc.org.
The archives are byte for byte the ones magicc.org serves
(their decompressed sha256 hashes are the ones openscm-runner checks).
**This copy will be taken down at some point.**
After that, use `MAGICCAR6AdapterConfiguration.from_token`
(or `.from_environment`) instead of `get_magicc_ar6_configuration`.

## FaIR: `fair2_project_climate` vs FaIR via openscm-runner

`scripts/compare_fair_old_new.py --n-members 50`, ssp245,
all centred on 1850-1900 and smoothed, median over the 50 members
(GSAT and total heat content, the variables both routes calculate).

| Setup | GSAT 2020 | GSAT 2100 | Heat content 2100 (10^22 J) |
|---|---|---|---|
| `fair2_project_climate` | 1.211 | 2.802 | 223.64 |
| openscm-runner, same setup (start-of-year values, aviation NOx from RCMIP) | 1.211 | 2.802 | 223.64 |
| openscm-runner defaults (annual means, no aviation NOx) | 1.202 | 2.715 | 220.59 |

- **With the same setup, the two routes agree to float32 precision**
  (max |diff| 2e-7 K, 3e-5 x 10^22 J; the old route writes float32).
  So the adapter reproduces `fair2_project_climate`.
- **Aviation NOx (contrails)** is the main difference.
  FaIR's contrail forcing comes from `NOx aviation` emissions,
  which aren't in the AR6-style input, so they're zero by default
  (no contrails). This lowers GSAT by 0.026 K in 2020, 0.096 K in 2100
  (up to 0.17 K for some members).
  `testing_only_nox_aviation` lets you provide them (as the comparison does).
  AR6-style scenarios don't give aviation information,
  so FaIR's contrails would need a custom solution (see above).
- **Annual means vs start-of-year values.** FaIR's temperatures are on
  timebounds (the start of each year). `fair2_project_climate` labels the
  start-of-year value with the year. The adapter returns annual means
  (the mean of the start of the year and the next), which is what other
  models return. Effect: +0.01 K around 2020-2050, +0.003 K in 2100.
- **NOx correction**: see above (about +0.01 K if not corrected).
- **Members**: the old route's first `nsamps` members are the adapter's
  first `testing_only_n_members` members (FaIR's configs are independent
  and seeded per config, so they're identical).
- **Control** (emissions held at 1750 values, natural forcing off,
  not centred or smoothed): ERF +0.02 to +0.06 W/m^2
  (FaIR's baseline CO2 emissions are zero, so the 1750 land-use CO2
  emissions accumulate), median GSAT within +-0.05 K,
  with a 5-95% range of about -0.12 to +0.19 K from FaIR's stochastic
  internal variability (`stochastic_run=True`, as in `fair2_project_climate`).

## MAGICC: the AR6-style emissions from 1750 adapter

See the module docstring of
`openscm_runner.adapters.magicc_ar6.ar6_emissions_input_1750_start`
for the full setup. In short:

- MAGICC spins up for 20 years (1730-1749) with everything at its 1750 state,
  then is emissions-driven from 1750 (AR6 is concentration-driven to 2014).
- The natural CH4 and N2O emissions balance the 1750 concentrations
  with the input's 1750 emissions
  (CH4/N2O budgets over 1740-1749). This is fixed (not an option).
  AR6's budget years (1995-2004, 1982-1991) were explored
  and rejected (see below).
- The aerosol, land-use etc. files are written from the input's emissions,
  with the year-by-year relationship in MAGICC's history
  (held at its 2013 value after that).
  With MAGICC's historical emissions, they're MAGICC's history files.
- The aerosol normalisation (`RF_REGIONS_NORMYEAR`, 2000 in AR6)
  uses MAGICC's historical 2000 state (in anchor years after the output),
  so it doesn't depend on the input.
- Natural forcing is MAGICC's AR6 (CMIP6) forcing.

How this was arrived at (the "rabbit holes"):

- With AR6's budget years and no spin-up, holding emissions at 1750 values
  sends CH4 to ~1800 ppb and N2O to ~390 ppb within decades:
  the natural emissions are derived from the input's emissions in the
  budget years, so in that control they are the whole recent budget.
  Even with realistic inputs, the natural emissions depend on the input's
  emissions in 1982-2004.
- MAGICC's default volcanic forcing is NaN before 1750,
  and its solar forcing isn't at its 1750 value,
  so the spin-up has its own natural forcing files (zero, as AR6 starts
  at zero temperature in 1750) and concentration files (1750 values).
- With the input's year 2000 as `RF_REGIONS_NORMYEAR`,
  a control run either fails (NaN aerosol forcing: the change in 2000 is zero)
  or blows tiny changes up to the calibrated aerosol forcing
  (about -1.2 to -1.4 W/m^2). Anchoring the normalisation fixes this.
  (Moving the `RF_*_YR = 2019` settings to an anchor year made no difference,
  so they're left.)
- MAGICC uses the 1927 CH4 lifetime (`CH4_FEED_YRSTART`) for all earlier years.
  So if emissions change by 1927, CH4 drifts in the spin-up
  (731.4 to 737.3 ppb by 1750 with RCMIP history).
  Starting the feedbacks in 1730 removes this but makes
  historical CH4 far too high (over 2000 ppb in 2014),
  so the feedback start years are left as in AR6.

### History: RCMIP vs MAGICC

RCMIP's ssp245 history (1750-2014) is MAGICC's historical emissions
to within ~1e-6 (relative) for every species except C5F12
(RCMIP's is up to ~50% lower, e.g. 0.23 vs 0.48 kt/yr in 1993;
a negligible forcing). So with RCMIP input, the aerosol etc. files
are MAGICC's history files.

### vs the AR6 scenario adapter (ssp245)

`scripts/compare_magicc_1750_start.py --n-members 20`, RCMIP ssp245
with RCMIP's NOx not corrected (as MAGICC's history isn't).
The AR6 scenario adapter takes the same emissions from 2015
(concentration-driven before). Medians over 20 members.

Relative to 1850-1900 (as FACTS outputs):

| | GSAT 2014 | GSAT 2050 | GSAT 2100 | GSAT 2300 | GMST 2100 |
|---|---|---|---|---|---|
| AR6 scenario adapter | 1.129 | 2.035 | 2.694 | 3.090 | 2.640 |
| 1750 start | 1.189 | 2.203 | 2.882 | 3.347 | 2.811 |

Concentrations in 2014 (AR6 adapter: MAGICC's historical concentrations):

| | CO2 (ppm) | CH4 (ppb) | N2O (ppb) |
|---|---|---|---|
| AR6 scenario adapter | 397.5 | 1831 | 327.0 |
| 1750 start | 404.2 | 1870 | 341.7 |

(1750 start minus AR6 adapter, per member then median, in 2014:
CO2 +6.7 ppm, CH4 +39 ppb, N2O +14.7 ppb.)

Where the differences come from:

- **N2O**: MAGICC's AR6 N2O lifetime and historical emissions can't reproduce
  both a pre-industrial balance and the historical rise.
  Balancing pre-industrial (as the adapter does), N2O is 15 ppb too high
  by 2014 (+0.05 W/m^2), growing to +25 ppb by 2100.
  (With AR6's budget years, which we explored and rejected,
  N2O was 19 ppb too low in 2014 and fell by ~20 ppb from 1750 to 1900;
  GSAT relative to 1850-1900 was 1.164 K in 2014 and 2.845 K in 2100,
  and the control drifted badly, see below.)
- **CO2**: MAGICC's carbon cycle (emissions-driven) gives 2 to 6 ppm less
  than history before 1950 and ~6.7 ppm more by 2014
  (the carbon cycle feedbacks only start in 1900, as in AR6).
- **Aerosols**: identical to AR6 to within 0.005 W/m^2 to 2013.
  From 2014, the 1750-start adapter's aerosol forcing is ~0.05-0.09 W/m^2
  less negative. RCMIP's ssp245 has a step between history (2014) and the
  scenario (2015) (e.g. SOx 55.9 to 49.4 Mt S, -12%).
  MAGICC's own extension (AR6 adapter) carries its history files to 2015 and
  only applies relative changes after that, so the step doesn't show.
  The 1750-start adapter follows the input's emissions, so it does.
- Net: GSAT relative to 1850-1900 is +0.06 K in 2014, +0.19 K in 2100
  and +0.26 K in 2300 compared with the AR6 scenario adapter.

**The AR6 calibration was constrained with concentration-driven history**,
so no emissions-driven setup is exactly "the AR6 setup".
We chose the pre-industrial balance (stable pre-industrial state,
no dependence on the input's emissions in particular years).
Whether MAGICC needs a recalibration for emissions-driven history
is an open question.

### The NOx correction (MAGICC)

Correcting RCMIP's NOx changes MAGICC's GSAT by less than 0.005 K
(CH4 by a few ppb).

### Control: emissions held at 1750 values, natural forcing off

Median over 20 members (not centred):

| | 1850 | 1900 | 2014 | 2100 | 2300 |
|---|---|---|---|---|---|
| CH4 (ppb) | 731.4 | 731.4 | 730.2 | 727.8 | 726.9 |
| N2O (ppb) | 273.87 | 273.87 | 273.86 | 273.82 | 273.75 |
| CO2 (ppm) | 278.5 | 278.9 | 280.3 | 281.5 | 282.8 |
| Aerosol ERF (W/m^2) | +0.06 | +0.12 | +0.40 | +0.40 | +0.40 |
| GSAT (K) | +0.04 | +0.07 | +0.14 | +0.19 | +0.21 |

- CH4 and N2O are steady (with AR6's budget years, which we rejected:
  CH4 jumps to ~1800 ppb and N2O rises to ~400 ppb, GSAT +0.9 K by 2014).
- CO2 rises because RCMIP's 1750 CO2 emissions aren't zero
  (0.3 Gt CO2/yr, mostly land use).
- The remaining aerosol forcing comes from the optical thicknesses
  (mostly biomass burning): their files follow MAGICC's historical regional
  pattern in each calendar year, which changes even if the emissions don't.
  This is what lets the files reproduce MAGICC's history exactly from global
  totals. A form which is exactly constant with constant emissions
  made no difference for the industrial files
  and makes MAGICC fail for the biomass burning files.
- So the response isn't zero: about +0.14 K by 2014, +0.2 K by 2300,
  almost all from the aerosols.

## Demo results (full ensembles, ssp245)

`uv run --group demo python scripts/demo_project_climate_openscm_runner.py`
(600 MAGICC members, 1001 FaIR members) took about 45 s on a laptop
(MAGICC with one process per CPU), once the downloads were cached.
RCMIP ssp245 with the NOx correction, relative to 1850-1900, 19-year smoothed:

| | GMST 2020 | GMST 2050 | GMST 2100 | GMST 2300 | Ocean heat content 2100 (10^22 J) |
|---|---|---|---|---|---|
| MAGICCAR6 | 1.35 (1.09-1.64) | 2.07 (1.63-2.73) | 2.80 (2.03-4.06) | 3.09 (1.98-5.28) | 197 (130-285) |
| FaIR-2.1.4-calibration-1.2.0 | 1.14 (0.96-1.28) | 1.79 (1.43-2.25) | 2.50 (1.84-3.58) | 2.88 (1.81-4.95) | 199 (146-252) |

Median (5-95%). FaIR's GMST is GSAT / 1.04, has no contrails
(AR6-style scenarios have no aviation information) and is an annual mean
(not a start-of-year value). FaIR's ocean heat content is 0.92 x its
total heat content (see above). MAGICC's history is emissions-driven
(see the MAGICC section for how that differs from AR6).
