"""Unique-account views for the collections briefing."""
from collections import Counter, defaultdict

from .contact import effective_contact
from .imports import normalize
from .metrics import account_ids, cohort_accounts, normalized_metrics
from .report import ratio


def match_snapshot_records(assigned, records, day, cut):
    tranches = defaultdict(set)
    for row in assigned:
        if row.get("account_id") and row.get("dpd"):
            tranches[row["account_id"]].add(row["dpd"])
    linked = []
    seen = 0
    for kind, row in records:
        if row.get("cut") and row["cut"] != cut:
            continue
        seen += kind == "calls"
        choices = tranches.get(row.get("account_id"), ())
        if len(choices) == 1:
            linked.append((kind, {**row, "cut": cut, "dpd": next(iter(choices))}))
    return linked, {"date": day, "linked": sum(kind == "calls" for kind, _ in linked), "available": seen}


def bucket_name(label):
    key = normalize(label).replace("_", "")
    return {"preventiva": "Preventiva", "1pv": "1PV", "2pv": "2PV", "3pv": "3PV",
            "wo": "WO", "writeoff": "WO"}.get(key, label)


def operational_briefing(data):
    buckets = defaultdict(lambda: defaultdict(list))
    for kind, rows in data.items():
        for row in rows:
            name = bucket_name(row.get("dpd") or "Sin tramo informado")
            buckets[name][kind].append(row)

    def summarize(groups):
        result = normalized_metrics(groups)
        calls = groups["calls"]
        result["connected"] = result["contacted"]
        effective_calls = [row for row in calls if effective_contact(row) is True]
        payments = [row for row in groups["payments"] if "recovered_amount" in row]
        paid = [row for row in payments if float(row["recovered_amount"]) > 0]
        result["paid"] = (len(account_ids(paid))
                          if payments and len(payments) == len(groups["payments"])
                          and all(row.get("account_id") for row in payments) else None)
        promises = [row for row in groups["promises"] if row.get("valid") is True]
        assigned = cohort_accounts(groups["assignments"])
        stage_rows = {"connected": [row for row in calls if row.get("contacted") is True],
                      "effective": effective_calls,
                      "valid_ptp": promises + [row for row in calls if row.get("export_valid_ptp") is True], "paid": paid}
        result["stage_rates"] = {key: ratio(result[key], result["assigned"]) for key, rows in stage_rows.items()
                                 if assigned and all(row.get("account_id") for row in rows)
                                 and cohort_accounts(rows) <= assigned
                                 and (key != "effective" or result.get("effective_coverage") == 1)}
        result["stage_rates"]["regularized"] = result["regularization_rate"]
        result["promise_effectiveness"] = (ratio(sum(row["status"] == "fulfilled" for row in promises), len(promises))
            if promises and all("valid" in row for row in groups["promises"]) and all(row.get("status") for row in promises) else None)
        if result["promise_effectiveness"] is not None:
            result["promises_with_result"] = len(promises)

        if calls and all(row.get("account_id") and row.get("date") for row in calls):
            daily = Counter((row["account_id"], row["date"]) for row in calls)
            # Divide by actual customer-days with a call, rather than calendar days.
            result["daily_intensity"] = ratio(len(calls), len(daily))
            result["daily_max"] = max(daily.values())
            result["managed_days"] = ratio(len(daily), result["worked"])
        if result["worked"]:
            called = cohort_accounts(calls)
            messages = Counter(normalize(row["channel"]) for row in groups["messages"]
                               if (row["account_id"], row.get("cut")) in called)
            for channel, total in messages.items():
                result[f"{channel}_intensity"] = total / result["worked"]
        attempts_by_hour, hits_by_hour = Counter(), Counter()
        for row in calls:
            hour = row.get("call_hour")
            qualification = effective_contact(row)
            if type(hour) is int and qualification is not None:
                attempts_by_hour[hour] += 1
                if qualification:
                    hits_by_hour[hour] += 1
        if hits_by_hour:
            hour = max(sorted(hits_by_hour), key=lambda key: (hits_by_hour[key] / attempts_by_hour[key], attempts_by_hour[key]))
            result["best_hour"] = {"hour": hour, "attempts": attempts_by_hour[hour],
                                   "rate": hits_by_hour[hour] / attempts_by_hour[hour],
                                   "eligible": sum(attempts_by_hour.values()), "total": len(calls)}
        reasons = defaultdict(set)
        for row in effective_calls:
            if row.get("account_id") and row.get("nonpayment_reason"):
                reasons[row["nonpayment_reason"]].add(row["account_id"])
        effective = result["effective"]
        result["reasons"] = [{"label": label, "count": len(ids), "rate": ratio(len(ids), effective)}
                             for label, ids in sorted(reasons.items(), key=lambda item: (-len(item[1]), item[0]))]
        return result

    summary = summarize(data)
    blocks = {}
    for key, names in (("early", ("Preventiva", "1PV")), ("advanced", ("2PV", "3PV", "WO"))):
        combined = defaultdict(list)
        for name in names:
            for kind, rows in buckets.get(name, {}).items():
                combined[kind].extend(rows)
        if combined:
            blocks[key] = summarize(combined)
    dates = [row["date"] for rows in data.values() for row in rows if row.get("date")]
    return {"summary": summary, "blocks": blocks,
            "groups": [{"label": name, **summarize(groups)} for name, groups in buckets.items()],
            "first_date": min(dates, default=None), "last_date": max(dates, default=None)}


def historical_briefing(data):
    def summarize(row):
        fields = {"historical_contact": row.get("contacted"), "valid_ptp": row.get("valid_ptp"),
                  "regularized": row.get("regularized")}
        return {**row, **fields, "reasons": [], "stage_rates": {
            key: ratio(value, row.get("assigned")) for key, value in fields.items()
        }}
    return {"summary": summarize(data["metrics"]), "groups": [
        {**summarize(row), "label": bucket_name(row["label"])} for row in data["by_dpd"]
    ]}
