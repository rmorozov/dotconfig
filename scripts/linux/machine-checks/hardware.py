# --- Hardware ---------------------------------------------------------------------------------------------------
# Loaded into machine-status.py's namespace (see CHECK_FILES there): helpers and state come from it.


def check_hardware(machine):
    section("Hardware")
    printed = False
    for battery in sorted(glob.glob(str(machine.path("sys/class/power_supply/BAT*")))):
        values = {}
        for name in ("energy_full", "energy_full_design", "charge_full", "charge_full_design", "capacity",
                     "status", "cycle_count"):
            try:
                values[name] = Path(battery, name).read_text().strip()
            except OSError:
                pass
        full = values.get("energy_full") or values.get("charge_full")
        design = values.get("energy_full_design") or values.get("charge_full_design")
        text = f"{Path(battery).name}: {values.get('capacity', '?')}% {values.get('status', '').lower()}".rstrip()
        level = "info"
        if full and design and full.isdigit() and design.isdigit() and int(design):
            health = int(full) * 100 // int(design)
            text += f", holds {health}% of its design capacity"
            level = "warning" if health < 60 else "info"
        if values.get("cycle_count", "0") not in ("", "0"):
            text += f", {values['cycle_count']} cycles"
        say(level, text, next_step=f"upower -i $(upower -e | grep {Path(battery).name})")
        printed = True
    hot = []
    for zone in sorted(glob.glob(str(machine.path("sys/class/thermal/thermal_zone*")))):
        try:
            temperature = int(Path(zone, "temp").read_text().strip()) / 1000
            kind = Path(zone, "type").read_text().strip()
        except (OSError, ValueError):
            continue
        if temperature >= 90:
            hot.append(f"{kind} {temperature:.0f} °C")
    if hot:
        say("warning", "running hot: " + ", ".join(hot), next_step="sensors")
    elif glob.glob(str(machine.path("sys/class/thermal/thermal_zone*"))):
        say("ok", "all thermal zones below 90 °C")
        printed = True
    if not printed and not hot:
        say("info", "no battery or thermal sensors found")
