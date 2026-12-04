"""Account and event metrics for normalized imports."""
from collections import Counter, defaultdict
from decimal import Decimal
from heapq import nlargest

from .communication import EVENT_FIELDS
from .contact import effective_contact
from .imports import DIMENSIONS
from .report import ratio


def account_ids(rows):
    return {row["account_id"] for row in rows if row.get("account_id")}


def cohort_accounts(rows):
    return {(row["account_id"], row.get("cut")) for row in rows if row.get("account_id")}


def currency_sum(rows, field):
    if not rows or any(field not in row or "currency" not in row for row in rows):
        return None, None
    currencies = {row["currency"] for row in rows}
    if len(currencies) != 1:
        return None, None
    total = sum(Decimal(row[field]) for row in rows)
    return float(total), currencies.pop()


def known_count(rows, field):
    if rows and all(field in row and (not row[field] or row.get("account_id")) for row in rows):
        return len(account_ids([row for row in rows if row[field]]))
    return None


def normalized_metrics(records):
    assigned = records["assignments"]
    calls = records["calls"]
    promises = records["promises"]
    valid = [row for row in promises if row.get("valid") is True]
    payments = records["payments"]
    regularizations = records["regularizations"]

    assigned_ids, worked_ids = account_ids(assigned), account_ids(calls)
    contacted_ids = account_ids([row for row in calls if row.get("contacted") is True])
    regularized_ids = account_ids(regularizations)
    declared_valid_ids = account_ids(valid)
    captured_ptp_ids = set()
    contacted = known_count(calls, "contacted")
    coded = effective_attempts = 0
    effective_accounts = set()
    for row in calls:
        if row.get("export_valid_ptp") is True and row.get("account_id"):
            captured_ptp_ids.add(row["account_id"])
        classification = effective_contact(row)
        if classification is not None:
            coded += 1
        if classification is True:
            effective_attempts += 1
            if row.get("account_id"):
                effective_accounts.add(row["account_id"])
    declared_valid = known_count(promises, "valid")
    valid_ids = declared_valid_ids | captured_ptp_ids
    valid_accounts = len(valid_ids) if declared_valid is not None or captured_ptp_ids else None
    calls_identified = bool(calls) and all(row.get("account_id") for row in calls)
    one_assignment_cohort = len({row.get("cut") for row in assigned}) <= 1
    assigned_balance, assigned_currency = currency_sum(assigned, "assigned_balance") if one_assignment_cohort else (None, None)
    snapshot_assigned = [row for row in assigned if row.get("snapshot")]
    snapshot_balance = (float(sum(Decimal(row["snapshot_balance"]) for row in snapshot_assigned))
                        if snapshot_assigned and one_assignment_cohort
                        and all("snapshot_balance" in row for row in snapshot_assigned) else None)
    promised, promised_currency = currency_sum(valid, "promised_amount") if declared_valid is not None else (None, None)
    recovered, recovered_currency = currency_sum(payments, "recovered_amount")
    regularized_balance, regularized_currency = currency_sum(regularizations, "regularized_balance")
    outcomes_committed = bool(valid) and all("status" in row for row in valid) and declared_valid is not None
    outcomes = Counter(row.get("status") for row in valid)
    welcome = [row for row in calls if row.get("is_welcome") is True]
    classifications_complete = bool(calls) and all("is_welcome" in row for row in calls)

    return {
        "assigned": len(assigned_ids) if assigned else None,
        "worked": len(worked_ids) if calls_identified else None,
        "coverage": ratio(len(cohort_accounts(assigned) & cohort_accounts(calls)), len(assigned_ids))
                    if calls_identified and one_assignment_cohort and {row.get("cut") for row in calls} == {row.get("cut") for row in assigned}
                    else None,
        "attempts": len(calls) if calls else None,
        "calling_tasks": len({row["task"] for row in calls if row.get("task")}) or None,
        "calling_campaigns": len({row["campaign"] for row in calls if row.get("campaign")}) or None,
        "intensity": ratio(len(calls), len(worked_ids)) if calls_identified else None,
        "contacted": contacted, "contact_rate": ratio(contacted, len(worked_ids)) if calls_identified else None,
        "rpc": known_count(calls, "rpc"),
        "effective": len(effective_accounts) if coded and (effective_accounts or not effective_attempts) else None,
        "effective_attempts": effective_attempts if coded else None,
        "effective_coded": coded if calls else None,
        "effective_coverage": ratio(coded, len(calls)),
        "valid_ptp": valid_accounts,
        "ptp_rate": ratio(len(valid_ids & contacted_ids), contacted) if valid_accounts is not None else None,
        "assigned_balance": assigned_balance, "promised": promised, "recovered": recovered,
        "snapshot_balance": snapshot_balance,
        "payments_count": len(payments) if payments else None,
        "regularized": len(regularized_ids) if regularizations else None,
        "regularized_balance": regularized_balance,
        "regularization_rate": ratio(len(cohort_accounts(assigned) & cohort_accounts(regularizations)), len(assigned_ids))
                               if regularizations and one_assignment_cohort
                               and {row.get("cut") for row in regularizations} == {row.get("cut") for row in assigned} else None,
        "recovery_rate": ratio(recovered, assigned_balance) if recovered_currency and recovered_currency == assigned_currency
                         and cohort_accounts(payments) <= cohort_accounts(assigned) else None,
        "fulfilled": outcomes["fulfilled"] if outcomes_committed else None,
        "broken": outcomes["broken"] if outcomes_committed else None,
        "fulfillment_rate": ratio(outcomes["fulfilled"], outcomes["fulfilled"] + outcomes["broken"]) if outcomes_committed else None,
        "ticket": ratio(recovered, len(payments)),
        "welcome_attempted": len(account_ids(welcome)) if classifications_complete and all(row.get("account_id") for row in welcome) else None,
        "welcome_contacted": known_count(welcome, "contacted") if classifications_complete else None,
        "welcome_completed": known_count(welcome, "welcome_completed") if classifications_complete else None,
        "currencies": {"assigned_balance": assigned_currency, "promised": promised_currency,
                       "recovered": recovered_currency, "regularized_balance": regularized_currency, "ticket": recovered_currency},
    }


def record_inventory(rows):
    dimensions = {key: set() for key in (*DIMENSIONS, "task")}
    task_names = {}
    dates = set()
    snapshots = {}
    for row in rows:
        for key in dimensions:
            if row.get(key):
                dimensions[key].add(row[key])
        day = row.get("date")
        last_day = row.get("date_max")
        if day:
            dates.add(day)
        if last_day:
            dates.update((row["date_min"], last_day))
        if row.get("snapshot") and (day or last_day):
            snapshots[row["cut"]] = day or last_day
        if row.get("task"):
            task_names[row["task"]] = row.get("task_name") or row["task"]
    return ({**{key: sorted(values) for key, values in dimensions.items()}, "task_names": task_names,
             "date_min": min(dates, default=None), "date_max": max(dates, default=None)}, snapshots)


def filter_records(data, filters, summarize=None, inventory=None, task_limit=None):
    options, snapshot_dates = inventory or record_inventory(row for _, row in data)
    task_names = options["task_names"]
    snapshots = {cut for cut, day in snapshot_dates.items()
                 if filters.get("start", "0001-01-01") <= day <= filters.get("end", "9999-12-31")}
    date_filter = filters.get("start") or filters.get("end")
    active_dimensions = [(key, filters[key]) for key in (*DIMENSIONS, "task") if filters.get(key)]
    latest_snapshot = max(snapshots, key=lambda value: (value[:10], int(value.partition("Shot ")[2] or 0)), default=None)
    effective_snapshot = filters.get("cut") or latest_snapshot

    def matches(row, except_dimension=None):
        if row.get("snapshot") and except_dimension != "cut" and row["cut"] != effective_snapshot:
            return False
        if date_filter and not filters.get("start", "0001-01-01") <= row.get("date", "") <= filters.get("end", "9999-12-31"):
            return False
        if date_filter and not row.get("date"):
            return False
        return all(key == except_dimension or row.get(key) == value for key, value in active_dimensions)

    groups = defaultdict(list)
    breakdowns = {key: defaultdict(lambda: defaultdict(list)) for key in ("cut", "dpd", "campaign", "date", "task")}
    for kind, row in data:
        if kind == "channel_events":
            if matches(row, "cut"):
                groups[kind].append(row)
            continue
        if row.get("cut") and matches(row, "cut"):
            breakdowns["cut"][row["cut"]][kind].append(row)
        if not matches(row):
            continue
        groups[kind].append(row)
        for key in ("dpd", "campaign", "date", "task"):
            if row.get(key) and not (key == "task" and task_limit == 0):
                breakdowns[key][row[key]][kind].append(row)
    reasons = Counter(row["nonpayment_reason"] for row in groups["calls"] if row.get("nonpayment_reason"))
    channels = defaultdict(list)
    for row in groups["payments"]:
        channels[row.get("channel") or "Sin canal informado"].append(row)
    attribution = []
    for name, rows in sorted(channels.items()):
        amount, currency = currency_sum(rows, "recovered_amount")
        attribution.append({"channel": name, "transactions": len(rows), "recovered": amount, "currency": currency})
    channel_days = defaultdict(list)
    channel_totals = defaultdict(list)
    for row in groups["channel_events"]:
        channel_days[row["date"], row["channel"]].append(row)
        channel_totals[row["channel"]].append(row)

    def outcomes(rows):
        return {"messages": len(rows), **{field: sum(row.get(field) is True for row in rows)
                if any(field in row for row in rows) else None for field in EVENT_FIELDS}}

    if task_limit is not None:
        breakdowns["task"] = dict(nlargest(task_limit, breakdowns["task"].items(),
                                           key=lambda item: len(item[1].get("calls", ()))))
    results = {key: [{"label": name, **normalized_metrics(rows)} for name, rows in sorted(breakdown.items())]
               for key, breakdown in breakdowns.items()}
    response = {
        "mode": "records", "metrics": normalized_metrics(groups),
        "options": options,
        "by_cut": results["cut"], "by_dpd": results["dpd"], "by_campaign": results["campaign"],
        "by_task": [dict(row, task_id=row["label"], label=task_names[row["label"]]) for row in results["task"]],
        "daily": results["date"], "reasons": [{"label": label, "count": count} for label, count in reasons.most_common()],
        "attribution": attribution,
        "activity": [{"date": day, "channel": channel, **outcomes(rows)}
                     for (day, channel), rows in sorted(channel_days.items(), reverse=True)],
        "activity_totals": [{"channel": channel, **outcomes(rows)} for channel, rows in sorted(channel_totals.items())],
        "effective_snapshot": effective_snapshot if effective_snapshot in snapshots else None,
    }
    if summarize:
        response["briefing"] = summarize(groups)
    return response
