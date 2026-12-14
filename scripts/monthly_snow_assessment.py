"""Audit a report month's precipitation, SWE and snow depth against untreated years.

Precipitation uses next-month-start minus month-start. Snow comparisons use
monthly means; the legacy analog check uses the last day's start-of-day reading.
No positive departure is labelled a causal treatment effect.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from config import REPORT_STATION_PAIRS, OUTPUT_DIR
from plot_generators import (
    load_station_data, _find_precip_accum_column, _month_precip_total,
    _find_swe_or_snow_depth_column, _month_swe_mean, handle_snotel_cumulative,
)

FIRST_OPERATION = pd.Timestamp(2025, 11, 15)


def assess(month, year, output):
    output.mkdir(parents=True, exist_ok=True)
    history = [y for y in range(2013, year)
               if pd.Timestamp(y, month, 1) + pd.offsets.MonthEnd(0) < FIRST_OPERATION]
    stations = sorted({s for pair in REPORT_STATION_PAIRS for s in pair})
    records, daily = [], {}
    for station in stations:
        df, dc = load_station_data(station)
        assert not df[dc].duplicated().any(), f"Duplicate dates: {station}"
        pc = _find_precip_accum_column(df)
        sc, sk = _find_swe_or_snow_depth_column(df, prefer_swe=True)
        nc, nk = _find_swe_or_snow_depth_column(df, prefer_swe=False)
        assert sk == "swe" and nk == "depth", station
        for y in history + [year]:
            start = pd.Timestamp(y, month, 1)
            end = start + pd.offsets.MonthEnd(0)
            part = df.set_index(dc).reindex(pd.date_range(start, end))
            row = dict(station=station, year=y,
                       precip=_month_precip_total(df, dc, pc, y, month))
            for label, col in (("swe", sc), ("sd", nc)):
                row[label + "_mean"] = _month_swe_mean(df, dc, col, y, month)
                row[label + "_end"] = part[col].iloc[-1]
                row[label + "_n"] = int(part[col].count())
                assert not (part[col].dropna() < 0).any(), (station, y, label)
                if y == year:
                    assert part[col].notna().all(), (station, label, "missing report-day data")
            records.append(row)
        dates, values = handle_snotel_cumulative(df, dc, pc)
        series = pd.Series(values.to_numpy(), index=dates)
        daily[station] = series[(series.index.year == year) & (series.index.month == month)]
        assert daily[station].notna().all(), (station, "missing daily precipitation")
        assert np.isclose(daily[station].sum(), records[-1]["precip"])

    frame = pd.DataFrame(records)
    frame.to_csv(output / "station_summary.csv", index=False)
    indexed = {s: frame[frame.station == s].set_index("year") for s in stations}
    rank = (indexed["La sal upper"].precip + indexed["Lasal Mtn lower"].precip) / 2
    analog = rank.reindex(history).dropna().nsmallest(5).index.tolist()
    assert len(analog) == 5
    comparisons, analog_rows = [], []
    for target, control in REPORT_STATION_PAIRS:
        a, b = indexed[target], indexed[control]
        for metric in ["precip", "swe_mean", "sd_mean", "swe_end", "sd_end"]:
            gap = a[metric] - b[metric]
            h = gap.reindex(history).dropna()
            actual = gap.loc[year]
            comparisons.append(dict(target=target, control=control, metric=metric,
                observed_target=a.loc[year, metric], observed_control=b.loc[year, metric],
                observed_gap=actual, baseline_gap=h.mean(),
                departure_from_baseline=actual-h.mean(), baseline_min=h.min(),
                baseline_max=h.max(), n_years=len(h)))
        # The established analog procedure applies to Upper and Lower only.
        if target == "Gold Basin":
            continue
        closest = (b.precip.reindex(history)-b.loc[year, "precip"]).abs().dropna().nsmallest(5).index.tolist()
        for method, years in (("five_driest_targets", analog), ("five_closest_control_precip", closest)):
            for metric in ["precip", "swe_end", "sd_end"]:
                gap = a[metric]-b[metric]
                selected = gap.reindex(years)
                assert selected.notna().all(), (target, metric, years)
                analog_rows.append(dict(method=method, target=target, control=control,
                    metric=metric, analog_years=",".join(map(str, years)),
                    observed_gap=gap.loc[year], expected_gap=selected.mean(),
                    departure=gap.loc[year]-selected.mean()))
    pd.DataFrame(comparisons).to_csv(output / "paired_comparisons.csv", index=False)
    pd.DataFrame(analog_rows).to_csv(output / "analog_comparisons.csv", index=False)
    targets = [t for t, _ in REPORT_STATION_PAIRS]
    wet = sorted({int(d.day) for s in targets for d in daily[s][daily[s] > .05].index})
    pd.DataFrame(daily).to_csv(output / "daily_precipitation.csv")
    metadata = dict(month=month, year=year, untreated_history=history,
        first_operation=str(FIRST_OPERATION.date()), wet_days=wet,
        wet_day_threshold_in=.05, analog_years=analog,
        precip_definition="PREC(next month first day) - PREC(month first day)",
        snow_plot_definition="mean of daily start-of-day values; >=90% completeness",
        analog_snow_definition="last calendar day's start-of-day value",
        interpretation="Descriptive departures, not estimates of an identified causal effect")
    (output / "assessment_metadata.json").write_text(json.dumps(metadata, indent=2))
    print(json.dumps(metadata, indent=2))
    print(pd.DataFrame(analog_rows).to_string(index=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("month", type=int)
    parser.add_argument("year", type=int)
    args = parser.parse_args()
    assess(args.month, args.year, OUTPUT_DIR / f"enhancement_{args.year}{args.month:02d}")
