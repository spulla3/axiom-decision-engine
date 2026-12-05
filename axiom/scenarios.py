"""Demo portfolio.  Six historical cases teach the engine; a seventh fresh case
demonstrates the effect of that learning."""

from __future__ import annotations

OBS = "2026-11-18T09:00:00Z"


def ev(eid, claim, value, source, extraction=0.95, observed_at=OBS,
       raw_ref=None, method=None, notes=None):
    return {
        "id": eid,
        "claim": claim,
        "value": value,
        "source": source,
        "extraction_confidence": extraction,
        "observed_at": observed_at,
        "raw_ref": raw_ref or "source://{}/{}".format(source, eid),
        "method": method or "direct",
        "notes": notes or "",
    }


def _limits(current, requested, age, source="core_banking", obs=OBS):
    return [
        ev("ev_current_limit", "current_limit", current, source, 0.99, obs,
           "core://accounts/limit", "system query"),
        ev("ev_requested_limit", "requested_limit", requested, source, 0.99, obs,
           "core://applications/requested_limit", "system query"),
        ev("ev_account_age", "account_age_months", age, source, 0.99, obs,
           "core://accounts/opened_at", "system query"),
    ]


def _screening(identity=True, sanctions=False, bankruptcy=False, kyc="valid"):
    return [
        ev("ev_identity", "identity_verified", identity, "kyc_provider", 0.99, OBS,
           "kyc://verification/result", "document + biometric"),
        ev("ev_sanctions", "sanctions_hit", sanctions, "sanctions_feed", 0.995, OBS,
           "watchlist://screening/result", "consolidated list"),
        ev("ev_bankruptcy", "bankruptcy_active", bankruptcy, "public_records", 0.98, OBS,
           "registry://bankruptcy/search", "registry lookup"),
        ev("ev_kyc_doc", "kyc_document", kyc, "kyc_provider", 0.98, OBS,
           "kyc://documents/status", "document check"),
    ]


SCENARIOS = [
    {
        "id": "case_001",
        "name": "Anika Rao - clean file",
        "subtitle": "Corroborated bureau + payroll data",
        "tags": ["baseline", "approve"],
        "case": {
            "id": "case_001", "name": "Anika Rao - clean file",
            "applicant": "Anika Rao", "region": "US-CA",
            "description": "Long-tenured applicant, low utilization, two bureaus agree.",
        },
        "evidence": _limits(12000, 18000, 48) + _screening() + [
            ev("ev_credit_alpha", "credit_score", 768, "bureau_alpha", 0.96, OBS,
               "bureau://alpha/report#score", "structured feed"),
            ev("ev_credit_beta", "credit_score", 771, "bureau_beta", 0.90, OBS,
               "bureau://beta/report#score", "structured feed"),
            ev("ev_income_payslip", "annual_income", 142000, "payslip_ocr", 0.93, OBS,
               "doc://payslips/2026-10.pdf#p1", "OCR + regex"),
            ev("ev_income_bank", "annual_income", 139500, "bank_aggregator", 0.97, OBS,
               "bank://transactions/12m#income", "categorised deposits"),
            ev("ev_obligations", "monthly_obligations", 2100, "core_banking", 0.99, OBS,
               "core://accounts/obligations", "system query"),
            ev("ev_employment", "employment_status", "employed", "employer_hr", 0.97, OBS,
               "hr://verification/status", "employer confirmation"),
            ev("ev_tenure", "employment_tenure_months", 64, "employer_hr", 0.96, OBS,
               "hr://verification/tenure", "employer confirmation"),
            ev("ev_delinq", "delinquencies_24m", 0, "bureau_alpha", 0.98, OBS,
               "bureau://alpha/report#delinq", "structured feed"),
            ev("ev_util", "utilization_pct", 22, "bureau_alpha", 0.95, OBS,
               "bureau://alpha/report#util", "structured feed"),
        ],
        "outcome": {
            "actual_outcome": "GOOD",
            "ground_truth": {
                "credit_score": 765, "annual_income": 141000,
                "monthly_obligations": 2100, "delinquencies_24m": 0,
                "utilization_pct": 22, "employment_tenure_months": 64,
                "account_age_months": 48, "identity_verified": True,
                "sanctions_hit": False, "bankruptcy_active": False,
            },
            "notes": "Paid as agreed for 12 months; no delinquency.",
        },
    },
    {
        "id": "case_002",
        "name": "Marcus Bell - bureau split",
        "subtitle": "Bureaus disagree by 126 points",
        "tags": ["conflict", "bureau"],
        "case": {
            "id": "case_002", "name": "Marcus Bell - bureau split",
            "applicant": "Marcus Bell", "region": "US-TX",
            "description": "Primary bureau reports a strong score; secondary reports subprime.",
        },
        "evidence": _limits(15000, 21000, 30) + _screening() + [
            ev("ev_credit_alpha", "credit_score", 778, "bureau_alpha", 0.96, OBS,
               "bureau://alpha/report#score", "structured feed"),
            ev("ev_credit_beta", "credit_score", 652, "bureau_beta", 0.88, OBS,
               "bureau://beta/report#score", "structured feed"),
            ev("ev_income_payslip", "annual_income", 118000, "payslip_ocr", 0.90, OBS,
               "doc://payslips/2026-09.pdf#p2", "OCR + regex"),
            ev("ev_income_bank", "annual_income", 115500, "bank_aggregator", 0.95, OBS,
               "bank://transactions/12m#income", "categorised deposits"),
            ev("ev_obligations", "monthly_obligations", 2450, "core_banking", 0.99, OBS,
               "core://accounts/obligations", "system query"),
            ev("ev_employment", "employment_status", "employed", "employer_hr", 0.95, OBS,
               "hr://verification/status", "employer confirmation"),
            ev("ev_tenure", "employment_tenure_months", 32, "employer_hr", 0.94, OBS,
               "hr://verification/tenure", "employer confirmation"),
            ev("ev_delinq", "delinquencies_24m", 0, "bureau_alpha", 0.98, OBS,
               "bureau://alpha/report#delinq", "structured feed"),
            ev("ev_util", "utilization_pct", 31, "bureau_alpha", 0.95, OBS,
               "bureau://alpha/report#util", "structured feed"),
        ],
        "outcome": {
            "actual_outcome": "DEFAULT",
            "ground_truth": {
                "credit_score": 650, "annual_income": 111000,
                "delinquencies_24m": 0, "utilization_pct": 33,
            },
            "notes": "Defaulted at month 7. Secondary bureau score was accurate.",
        },
    },
    {
        "id": "case_003",
        "name": "Priya Shah - incomplete file",
        "subtitle": "Missing income + employment evidence",
        "tags": ["missing-info", "request"],
        "case": {
            "id": "case_003", "name": "Priya Shah - incomplete file",
            "applicant": "Priya Shah", "region": "US-WA",
            "description": "Application arrived without payslips or employer verification.",
        },
        "evidence": _limits(9000, 14000, 20) + _screening(kyc="expired") + [
            ev("ev_credit_alpha", "credit_score", 742, "bureau_alpha", 0.95, OBS,
               "bureau://alpha/report#score", "structured feed"),
            ev("ev_obligations", "monthly_obligations", 1800, "core_banking", 0.99, OBS,
               "core://accounts/obligations", "system query"),
            ev("ev_delinq", "delinquencies_24m", 0, "bureau_alpha", 0.97, OBS,
               "bureau://alpha/report#delinq", "structured feed"),
            ev("ev_util", "utilization_pct", 38, "bureau_alpha", 0.94, OBS,
               "bureau://alpha/report#util", "structured feed"),
        ],
        "outcome": {
            "actual_outcome": "GOOD",
            "ground_truth": {
                "credit_score": 742, "annual_income": 96000,
                "employment_status": "employed", "delinquencies_24m": 0,
            },
            "notes": "Documents supplied two days later; applicant repaid as agreed.",
        },
    },
    {
        "id": "case_004",
        "name": "Orion Logistics LLC - sanctions",
        "subtitle": "Confirmed watchlist match",
        "tags": ["policy", "decline"],
        "case": {
            "id": "case_004", "name": "Orion Logistics LLC - sanctions",
            "applicant": "Orion Logistics LLC", "region": "US-NY",
            "description": "Strong financials, but a confirmed sanctions match.",
        },
        "evidence": _limits(20000, 25000, 72) + _screening(sanctions=True) + [
            ev("ev_credit_alpha", "credit_score", 795, "bureau_alpha", 0.96, OBS,
               "bureau://alpha/report#score", "structured feed"),
            ev("ev_credit_beta", "credit_score", 790, "bureau_beta", 0.92, OBS,
               "bureau://beta/report#score", "structured feed"),
            ev("ev_income_payslip", "annual_income", 205000, "payslip_ocr", 0.94, OBS,
               "doc://financials/2026.pdf#p1", "OCR + regex"),
            ev("ev_income_bank", "annual_income", 202000, "bank_aggregator", 0.97, OBS,
               "bank://transactions/12m#income", "categorised deposits"),
            ev("ev_obligations", "monthly_obligations", 3100, "core_banking", 0.99, OBS,
               "core://accounts/obligations", "system query"),
            ev("ev_employment", "employment_status", "employed", "employer_hr", 0.96, OBS,
               "hr://verification/status", "employer confirmation"),
            ev("ev_tenure", "employment_tenure_months", 90, "employer_hr", 0.95, OBS,
               "hr://verification/tenure", "employer confirmation"),
            ev("ev_delinq", "delinquencies_24m", 0, "bureau_alpha", 0.98, OBS,
               "bureau://alpha/report#delinq", "structured feed"),
            ev("ev_util", "utilization_pct", 12, "bureau_alpha", 0.95, OBS,
               "bureau://alpha/report#util", "structured feed"),
        ],
        "outcome": {
            "actual_outcome": "FRAUD",
            "ground_truth": {
                "credit_score": 790, "annual_income": 205000,
                "monthly_obligations": 3100, "sanctions_hit": True,
                "identity_verified": True,
            },
            "notes": "Confirmed sanctions link; account frozen during investigation.",
        },
    },
    {
        "id": "case_005",
        "name": "Diego Santos - thin file",
        "subtitle": "High DTI, recent delinquencies",
        "tags": ["baseline", "decline"],
        "case": {
            "id": "case_005", "name": "Diego Santos - thin file",
            "applicant": "Diego Santos", "region": "US-FL",
            "description": "Short account history, high leverage and two delinquencies.",
        },
        "evidence": _limits(4000, 7000, 9) + _screening() + [
            ev("ev_credit_alpha", "credit_score", 606, "bureau_alpha", 0.95, OBS,
               "bureau://alpha/report#score", "structured feed"),
            ev("ev_credit_beta", "credit_score", 612, "bureau_beta", 0.90, OBS,
               "bureau://beta/report#score", "structured feed"),
            ev("ev_income_payslip", "annual_income", 62000, "payslip_ocr", 0.90, OBS,
               "doc://payslips/2026-08.pdf#p1", "OCR + regex"),
            ev("ev_income_bank", "annual_income", 59800, "bank_aggregator", 0.96, OBS,
               "bank://transactions/12m#income", "categorised deposits"),
            ev("ev_obligations", "monthly_obligations", 2750, "core_banking", 0.99, OBS,
               "core://accounts/obligations", "system query"),
            ev("ev_employment", "employment_status", "self_employed", "employer_hr", 0.90, OBS,
               "hr://verification/status", "employer confirmation"),
            ev("ev_tenure", "employment_tenure_months", 5, "employer_hr", 0.92, OBS,
               "hr://verification/tenure", "employer confirmation"),
            ev("ev_delinq", "delinquencies_24m", 2, "bureau_alpha", 0.97, OBS,
               "bureau://alpha/report#delinq", "structured feed"),
            ev("ev_util", "utilization_pct", 82, "bureau_alpha", 0.94, OBS,
               "bureau://alpha/report#util", "structured feed"),
        ],
        "outcome": {
            "actual_outcome": "DEFAULT",
            "ground_truth": {
                "credit_score": 604, "annual_income": 62000,
                "monthly_obligations": 2800, "delinquencies_24m": 2,
            },
            "notes": "Missed two payments within six months.",
        },
    },
    {
        "id": "case_006",
        "name": "Leila Haddad - income split",
        "subtitle": "Payslip and bank income diverge 43%",
        "tags": ["conflict", "income"],
        "case": {
            "id": "case_006", "name": "Leila Haddad - income split",
            "applicant": "Leila Haddad", "region": "US-IL",
            "description": "Payslip OCR shows inflated income versus open-banking deposits.",
        },
        "evidence": _limits(16000, 22000, 40) + _screening() + [
            ev("ev_credit_alpha", "credit_score", 748, "bureau_alpha", 0.95, OBS,
               "bureau://alpha/report#score", "structured feed"),
            ev("ev_credit_beta", "credit_score", 751, "bureau_beta", 0.91, OBS,
               "bureau://beta/report#score", "structured feed"),
            ev("ev_income_payslip", "annual_income", 148000, "payslip_ocr", 0.90, OBS,
               "doc://payslips/2026-10.pdf#p1", "OCR + regex"),
            ev("ev_income_bank", "annual_income", 84000, "bank_aggregator", 0.97, OBS,
               "bank://transactions/12m#income", "categorised deposits"),
            ev("ev_obligations", "monthly_obligations", 2600, "core_banking", 0.99, OBS,
               "core://accounts/obligations", "system query"),
            ev("ev_employment", "employment_status", "employed", "employer_hr", 0.95, OBS,
               "hr://verification/status", "employer confirmation"),
            ev("ev_tenure", "employment_tenure_months", 55, "employer_hr", 0.94, OBS,
               "hr://verification/tenure", "employer confirmation"),
            ev("ev_delinq", "delinquencies_24m", 0, "bureau_alpha", 0.97, OBS,
               "bureau://alpha/report#delinq", "structured feed"),
            ev("ev_util", "utilization_pct", 44, "bureau_alpha", 0.94, OBS,
               "bureau://alpha/report#util", "structured feed"),
        ],
        "outcome": {
            "actual_outcome": "DEFAULT",
            "ground_truth": {
                "annual_income": 84000, "credit_score": 750,
                "monthly_obligations": 2600, "delinquencies_24m": 0,
            },
            "notes": "Bank feed was accurate; payslip OCR had misread a bonus line.",
        },
    },
    {
        "id": "case_007",
        "name": "Nadia Okafor - fresh conflict",
        "subtitle": "Same bureau split, after learning",
        "tags": ["fresh", "conflict"],
        "case": {
            "id": "case_007", "name": "Nadia Okafor - fresh conflict",
            "applicant": "Nadia Okafor", "region": "US-GA",
            "description": "New applicant with the same bureau pattern that burned the model before.",
        },
        "evidence": _limits(15000, 21000, 33) + _screening() + [
            ev("ev_credit_alpha", "credit_score", 770, "bureau_alpha", 0.96, OBS,
               "bureau://alpha/report#score", "structured feed"),
            ev("ev_credit_beta", "credit_score", 656, "bureau_beta", 0.88, OBS,
               "bureau://beta/report#score", "structured feed"),
            ev("ev_income_payslip", "annual_income", 106000, "payslip_ocr", 0.92, OBS,
               "doc://payslips/2026-11.pdf#p1", "OCR + regex"),
            ev("ev_income_bank", "annual_income", 108500, "bank_aggregator", 0.96, OBS,
               "bank://transactions/12m#income", "categorised deposits"),
            ev("ev_obligations", "monthly_obligations", 2400, "core_banking", 0.99, OBS,
               "core://accounts/obligations", "system query"),
            ev("ev_employment", "employment_status", "employed", "employer_hr", 0.95, OBS,
               "hr://verification/status", "employer confirmation"),
            ev("ev_tenure", "employment_tenure_months", 30, "employer_hr", 0.94, OBS,
               "hr://verification/tenure", "employer confirmation"),
            ev("ev_delinq", "delinquencies_24m", 0, "bureau_alpha", 0.97, OBS,
               "bureau://alpha/report#delinq", "structured feed"),
            ev("ev_util", "utilization_pct", 28, "bureau_alpha", 0.94, OBS,
               "bureau://alpha/report#util", "structured feed"),
        ],
        "outcome": None,
    },
]

HISTORICAL = [s for s in SCENARIOS if s.get("outcome")]
FRESH = [s for s in SCENARIOS if not s.get("outcome")]


def get_scenario(scenario_id):
    for scenario in SCENARIOS:
        if scenario["id"] == scenario_id:
            return scenario
    return None
