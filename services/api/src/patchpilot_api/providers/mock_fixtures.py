ANALYST_OUTPUT = {
    "summary": "Mock pipeline completed without producing a diagnosis.",
    "root_cause_hypothesis": "Not assessed by the deterministic mock provider.",
    "assumptions": [],
    "unknowns": ["Root cause and code behavior require a real analysis."],
    "confidence": "low",
}

INSPECTOR_OUTPUT = {
    "bug_category": "unassessed",
    "severity": "unassessed",
}

PLANNER_OUTPUT = {
    "unified_diff": "",
    "test_plan": ["No patch or executable test plan is produced by mock mode."],
}

REVIEWER_OUTPUT = {
    "risk_flags": [
        {
            "category": "mock_unassessed",
            "severity": "blocking",
            "detail": "A real provider must review the patch; mock output is not approvable.",
        }
    ],
    "review_ready": False,
}

STRATEGIST_OUTPUT = {
    "targeted_command": None,
    "regression_command": None,
}
