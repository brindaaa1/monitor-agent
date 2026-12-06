"""Replay dashboard observations and produce evidence for alerts."""
import argparse
import json
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from integrations import due_day, dune_rows, interpret, notify
from decimal import Decimal
from pathlib import Path


def target_in_scope(target, scope):
    match = re.fullmatch(r"(\d+)m(\d+)", target.rsplit("/", 1)[-1], re.IGNORECASE)
    if scope == "all":
        return True
    if not match:
        return False
    months, days = map(int, match.groups())
    return months == 1 if scope == "short" else (months, days) >= (3, 15)


def risk(rows, target_scope="all"):
    current = rows[-1]
    if not current["ready"]:
        return [{"rule": "late", "period": current["id"]}]

    alerts = []

    def alert(rule, **evidence):
        alerts.append(dict(rule=rule, period=current["id"], **evidence))

    for index, count in enumerate(current["bins"], 1):
        share = Decimal(count) / sum(current["bins"])
        if not Decimal("0.07") <= share <= Decimal("0.13"):
            alert("bin_share", bin=index, count=count, share=str(share))

    previous = rows[-2] if len(rows) > 1 else {}
    drops = []
    for target, raw in current["auc"].items():
        if not target_in_scope(target, target_scope):
            continue
        value = Decimal(raw)
        if value < Decimal("0.60"):
            alert("auc_floor", target=target, current=raw)
        if target in previous.get("auc", {}):
            baseline = previous["auc"][target]
            drop = Decimal(baseline) - value
            if drop >= Decimal("0.0005"):
                drops.append((drop, target, raw, baseline))
    for drop, target, value, baseline in sorted(drops, reverse=True):
        alert("auc_drop", target=target, current=value, baseline=baseline,
              baseline_period=previous["id"], drop=str(drop))

    history = [row for row in rows[:-1] if row.get("psi") is not None]
    if history:
        for rule, reference, limit in (
            ("psi_daily", history[-1], Decimal("0.005")),
            ("psi_history", history[0], Decimal("0.04")),
        ):
            difference = abs(Decimal(current["psi"]) - Decimal(reference["psi"]))
            if difference > limit:
                alert(rule, current=current["psi"], baseline=reference["psi"],
                      baseline_period=reference["id"], difference=str(difference))
    return alerts


def volume(rows, threshold):
    complete = [row for row in rows if row["complete"]]
    if len(complete) < 2:
        return []
    prior, current = complete[-2:]
    if not Decimal(prior["usd"]):
        return []
    change = (Decimal(current["usd"]) - Decimal(prior["usd"])) * 100 / Decimal(prior["usd"])
    if abs(change) < Decimal(str(threshold)):
        return []
    return [{"rule": "weekly_volume_change", "period": current["id"],
             "baseline_period": prior["id"], "baseline_usd": prior["usd"],
             "current_usd": current["usd"], "change_pct": float(change)}]


def check(config, rows):
    if config["profile"] == "risk":
        return risk(rows, config.get("target_scope", "all"))
    return volume(rows, config["threshold_pct"])


def replay(config, rows):
    results = []
    for end in range(1, len(rows) + 1):
        for alert in check(config, rows[:end]):
            if alert["period"] == rows[end - 1]["id"]:
                results.append(dict(alert, source=config["source"]))
    return results


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["preview", "confirm", "run", "configure", "tick"])
    parser.add_argument("config", type=Path)
    parser.add_argument("data", type=Path, nargs="?")
    parser.add_argument("--instruction")
    parser.add_argument("--send", action="store_true")
    args = parser.parse_args()
    config = read_json(args.config)
    if args.action in {"run", "tick"} and not config.get("confirmed"):
        parser.error("Confirm the configuration before running.")
    if args.action == "configure":
        if not args.instruction:
            parser.error("Provide --instruction.")
        background_file = ("risk-model-background.md" if config["profile"] == "risk"
                           else "polymarket-test-background.md")
        background = Path(__file__).with_name(background_file).read_text(encoding="utf-8")
        config = interpret(config, args.instruction, background)

    now = datetime.now(timezone.utc)
    state_path = args.config.with_suffix(".state.json")
    if args.action == "tick":
        day = due_day(config, now)
        state = read_json(state_path) if state_path.exists() else {}
        if not day or state.get("day") == day:
            return

    stale = False
    if args.data:
        rows = read_json(args.data)
    elif "dune_query_id" in config:
        local = now.astimezone(ZoneInfo(config.get("timezone", "Asia/Shanghai")))
        rows = dune_rows(config["dune_query_id"], local.date())
        this_week = local.date() - timedelta(days=local.weekday())
        expected = this_week - timedelta(days=7)
        if args.action in {"run", "tick"}:
            complete = {row["id"]: row for row in rows if row["complete"]}
            stale = expected.isoformat() not in complete
            rows = [complete[key] for key in (
                (expected - timedelta(days=7)).isoformat(), expected.isoformat()
            ) if key in complete]
    else:
        parser.error("Provide a data file or configure dune_query_id.")

    if args.action in {"run", "tick"}:
        if stale:
            result = [{"rule": "data_not_updated", "period": expected.isoformat()}]
        else:
            result = check(config, rows)
        alerts = [dict(alert, source=config["source"]) for alert in result]
    else:
        alerts = replay(config, rows)
    if args.action == "configure":
        write_json(args.config.with_suffix(".draft.json"), config)
    elif args.action == "confirm":
        config["confirmed"] = True
        write_json(args.config, config)
    elif args.action == "tick" and args.send:
        seen = state.get("sent", [])
        fresh = [alert for alert in alerts if alert not in seen]
        if fresh:
            notify(config, fresh)
        write_json(state_path, {"day": day, "sent": seen + fresh})
    print(json.dumps({"config": config, "alerts": alerts}, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
