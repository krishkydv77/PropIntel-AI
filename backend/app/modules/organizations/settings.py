DEFAULTS = {
    "require_approval_high_conflicts": True,   # high/critical conflict resolutions need a second person
    "require_approval_merges": False,
    "require_approval_deletions": True,
    "sla_hours": {"critical": 8, "high": 24, "medium": 72, "low": 168},
    "freshness_days": 90,
    "match_auto_threshold": 0.95,
    "match_review_threshold": 0.85,
    "log_retention_days": 30,
}


def org_setting(org, key):
    return (org.settings or {}).get(key, DEFAULTS[key])


def all_settings(org) -> dict:
    return {k: org_setting(org, k) for k in DEFAULTS}
