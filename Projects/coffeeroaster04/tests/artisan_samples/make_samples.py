"""Make the made-up Artisan roasts in this folder.

usage: python tests/artisan_samples/make_samples.py

Nothing here came from a real roaster. Each roast is a small simulation: the burner and fan
set the air temperature, the air heats the beans, and the bean probe lags behind them, which
gives the dip after the charge and the slowing climb a real roast shows. The files are laid
out as Artisan writes them (one Python dictionary per file), holding the fields Crackle reads
and a few it must ignore. The numbers are seeded, so running this again changes nothing.

- kaleido-complete.alog: a drum roast in Celsius with nothing missing.
- bullet-gaps.alog: Fahrenheit, with no first crack, no finished weight, and probe dropouts.
- sr900-cold-start.alog: an air roaster in Fahrenheit, weighed in ounces, with no dip.
- no-drop-mark.alog: a roast Artisan was never told had ended, which can't be imported.
"""

import random
from pathlib import Path

FOLDER = Path(__file__).resolve().parent
CONTROLS = ("Air", "Drum", "Damper", "Burner")
AFTER_DROP_S = 40


def fahrenheit(celsius):
    return celsius * 9 / 5 + 32


def simulate(
    *,
    seed,
    seconds,
    preheat_s,
    controls,
    full_scale,
    air_start,
    air_max,
    fan_cooling,
    heating,
    probe_lag_s=30,
    probe_start=None,
):
    """Reading times with air and bean-probe temperatures in Celsius, one a second."""
    noise = random.Random(seed)
    settings = {name: steps[0][1] for name, steps in controls.items()}
    air, beans = air_start, 22.0
    probe = air_start - 15 if probe_start is None else probe_start
    times, airs, probes = [], [], []
    for second in range(-preheat_s, seconds + AFTER_DROP_S):
        for name, steps in controls.items():
            for when, value in steps:
                if when == second:
                    settings[name] = value
        burner = settings["Burner"] / full_scale
        fan = settings["Air"] / full_scale
        if second >= 0:
            air += (air_max * (0.55 + 0.45 * burner) - fan_cooling * fan - air) / 70
            if second >= seconds:  # dropped into the cooling tray: the probe reads air
                beans = air - 25
            beans += heating * (air - beans)
            probe += (beans - probe) / probe_lag_s
        times.append(round(second + preheat_s + 0.4 + noise.uniform(-0.03, 0.03), 9))
        airs.append(round(air + noise.uniform(-0.4, 0.4), 4))
        probes.append(round(probe + noise.uniform(-0.15, 0.15), 4))
    return times, airs, probes


def reaches(probes, start, temperature):
    """The first reading at which the climbing bean temperature passes `temperature`."""
    lowest = min(range(start, len(probes)), key=lambda i: probes[i])
    return next(i for i in range(lowest, len(probes)) if probes[i] >= temperature)


def artisan_file(
    *,
    uuid,
    title,
    beans,
    roaster,
    iso_date,
    mode,
    weight,
    ambient,
    notes,
    controls,
    units,
    preheat_s,
    seconds,
    readings,
    dry_at=150.0,
    first_crack_at=196.0,
):
    times, air, bean = readings
    drop = preheat_s + seconds
    dry = reaches(bean, preheat_s, dry_at) if dry_at else 0
    crack = reaches(bean, preheat_s, first_crack_at) if first_crack_at else 0
    if mode == "F":
        air = [round(fahrenheit(value), 4) for value in air]
        bean = [round(fahrenheit(value), 4) for value in bean]
    # Artisan stores a setting of 0 to 100 as 1.0 to 11.0.
    events = sorted(
        (preheat_s + second, CONTROLS.index(name), value / 10 + 1)
        for name, steps in controls.items()
        for second, value in steps
    )
    return {
        "version": "5.0.0",
        "mode": mode,
        "viewerMode": False,
        "timeindex": [preheat_s, dry, crack, 0, 0, 0, drop, 0],
        "title": title.encode("unicode_escape").decode("ascii"),
        "beans": beans.encode("unicode_escape").decode("ascii"),
        "weight": weight,
        "roastertype": roaster,
        "roastisodate": iso_date,
        "roastUUID": uuid,
        "ambientTemp": ambient,
        "specialevents": [event[0] for event in events],
        "specialeventstype": [event[1] for event in events],
        "specialeventsvalue": [event[2] for event in events],
        "specialeventsStrings": ["" for _event in events],
        "etypes": [*CONTROLS, "--"],
        "eventsliderunits": units,
        "roastingnotes": notes.encode("unicode_escape").decode("ascii"),
        "cuppingnotes": "",
        "timex": times,
        "temp1": air,
        "temp2": bean,
        "computed": {"totaltime": float(seconds)},
    }


def kaleido():
    controls = {
        "Air": [(-20, 30), (240, 40), (430, 55), (520, 70)],
        "Drum": [(-20, 70)],
        "Burner": [(-20, 80), (60, 90), (330, 80), (450, 70), (530, 60)],
    }
    readings = simulate(
        seed=1,
        seconds=608,
        preheat_s=45,
        controls=controls,
        full_scale=100,
        air_start=212,
        air_max=268,
        fan_cooling=14,
        heating=0.0033,
    )
    return artisan_file(
        uuid="5a3b0c0e6f0d4b7f9a10000000000001",
        title="Sample: Café Aurora, natural",
        beans="Ethiopia Guji, natural process, 2026 crop",
        roaster="Kaleido Serial",
        iso_date="2026-12-06",
        mode="C",
        weight=[800.0, 681.0, "g"],
        ambient=14.5,
        notes="Made-up sample roast.\nEased the burner off before first crack.",
        controls=controls,
        units=["%", "%", "", "%"],
        preheat_s=45,
        seconds=608,
        readings=readings,
    )


def bullet():
    controls = {
        "Air": [(-15, 2), (300, 3), (560, 4)],
        "Drum": [(-15, 9)],
        "Burner": [(-15, 9), (260, 8), (480, 7), (610, 6)],
    }
    times, air, bean = simulate(
        seed=2,
        seconds=694,
        preheat_s=30,
        controls=controls,
        full_scale=9,
        air_start=225,
        air_max=262,
        fan_cooling=12,
        heating=0.0030,
    )
    readings = times, air, bean
    roast = artisan_file(
        uuid="5a3b0c0e6f0d4b7f9a10000000000002",
        title="Sample: Colombia Huila, washed",
        beans="",
        roaster="Aillio Bullet R2",
        iso_date="2026-12-13",
        mode="F",
        weight=[500.0, 0.0, "g"],
        ambient=0.0,
        notes="",
        controls=controls,
        units=["", "", "", ""],
        preheat_s=30,
        seconds=694,
        readings=readings,
        first_crack_at=None,
    )
    for dropout in (*range(200, 212), 400):
        roast["temp2"][dropout] = -1  # what Artisan stores for a missed reading
    return roast


def sr900():
    controls = {
        "Air": [(0, 9), (120, 8), (240, 7), (330, 6)],
        "Burner": [(0, 3), (60, 5), (180, 7), (300, 9)],
    }
    readings = simulate(
        seed=3,
        seconds=452,
        preheat_s=3,
        controls=controls,
        full_scale=9,
        air_start=24,
        air_max=272,
        fan_cooling=22,
        heating=0.0105,
        probe_lag_s=6,
        probe_start=22,
    )
    return artisan_file(
        uuid="5a3b0c0e6f0d4b7f9a10000000000003",
        title="Roaster Scope",
        beans="Sample: Brazil Sul de Minas, pulped natural",
        roaster="Fresh Roast SR900",
        iso_date="2026-12-20",
        mode="F",
        weight=[8.0, 6.8, "oz"],
        ambient=66.0,
        notes="",
        controls=controls,
        units=["", "", "", ""],
        preheat_s=3,
        seconds=452,
        readings=readings,
        first_crack_at=211.0,
    )


def no_drop_mark():
    roast = kaleido()
    roast["title"] = "Sample: DROP never marked"
    roast["roastUUID"] = "5a3b0c0e6f0d4b7f9a10000000000004"
    roast["timeindex"][6] = 0
    return roast


SAMPLES = {
    "kaleido-complete.alog": kaleido,
    "bullet-gaps.alog": bullet,
    "sr900-cold-start.alog": sr900,
    "no-drop-mark.alog": no_drop_mark,
}


def main():
    for name, make in SAMPLES.items():
        (FOLDER / name).write_text(repr(make()), encoding="utf-8")


if __name__ == "__main__":
    main()
