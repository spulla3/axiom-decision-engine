"""Static configuration for AXIOM: sources, claims, policy and scoring components.

Everything the decision engine treats as *prior* knowledge lives here.  Learned
state (source reliability, rule weights, calibration) lives in SQLite so that
every decision can be replayed against the exact state version that produced
it.
"""

ENGINE_VERSION = "1.0.0"
SCHEMA_VERSION = "decision-trace/v1"
POLICY_ID = "responsible-lending"
POLICY_VERSION = 3
POLICY_NAME = "Responsible Lending - Credit Limit Increase"

# ---------------------------------------------------------------------------
# Source registry
# ---------------------------------------------------------------------------
# base_reliability is the prior mean of a Beta distribution.  Extraction
# confidence is supplied per evidence item; the two are combined in
# evidence.py to get an *effective* reliability.
SOURCES = {
    "bureau_alpha": {
        "name": "Bureau Alpha",
        "type": "credit_bureau",
        "base_reliability": 0.93,
        "description": "Primary credit bureau feed (tri-merge anchor)",
    },
    "bureau_beta": {
        "name": "Bureau Beta",
        "type": "credit_bureau",
        "base_reliability": 0.78,
        "description": "Secondary credit bureau feed (thin coverage)",
    },
    "payslip_ocr": {
        "name": "Payslip OCR",
        "type": "document",
        "base_reliability": 0.84,
        "description": "OCR + regex extraction from uploaded payslips",
    },
    "bank_aggregator": {
        "name": "Open Banking",
        "type": "financial_data",
        "base_reliability": 0.91,
        "description": "Consented transaction feed, 12 month lookback",
    },
    "employer_hr": {
        "name": "Employer Verification",
        "type": "verification",
        "base_reliability": 0.95,
        "description": "Direct HR / payroll confirmation",
    },
    "kyc_provider": {
        "name": "KYC Provider",
        "type": "identity",
        "base_reliability": 0.97,
        "description": "Document + biometric identity verification",
    },
    "sanctions_feed": {
        "name": "Sanctions Screening",
        "type": "watchlist",
        "base_reliability": 0.985,
        "description": "OFAC / EU / UN consolidated screening list",
    },
    "public_records": {
        "name": "Public Records",
        "type": "registry",
        "base_reliability": 0.955,
        "description": "Bankruptcy and lien registry",
    },
    "core_banking": {
        "name": "Core Banking",
        "type": "system_of_record",
        "base_reliability": 0.99,
        "description": "Account, limit and tenure system of record",
    },
    "underwriting_calc": {
        "name": "Underwriting Engine",
        "type": "derived",
        "base_reliability": 0.995,
        "description": "Deterministic derivation from verified inputs",
    },
    "applicant_form": {
        "name": "Applicant Form",
        "type": "self_reported",
        "base_reliability": 0.55,
        "description": "Self-reported application data (unverified)",
    },
}

SOURCE_PRIOR_STRENGTH = 24.0

# ---------------------------------------------------------------------------
# Claim schema
# ---------------------------------------------------------------------------
# `critical` claims are required for a complete file.  Tolerance is relative
# for numbers (0.05 == 5%) and exact for scores / booleans.
CLAIMS = {
    "credit_score": {
        "label": "Credit score", "type": "number", "critical": True,
        "tolerance": 0.02, "format": "score", "higher_is_better": True,
        "why": "Primary predictor of repayment behaviour",
    },
    "annual_income": {
        "label": "Annual income", "type": "number", "critical": True,
        "tolerance": 0.05, "format": "money", "higher_is_better": True,
        "why": "Affordability and debt-to-income calculation",
    },
    "monthly_obligations": {
        "label": "Monthly obligations", "type": "number", "critical": True,
        "tolerance": 0.05, "format": "money", "higher_is_better": False,
        "why": "Debt service burden",
    },
    "employment_status": {
        "label": "Employment status", "type": "category", "critical": True,
        "options": ["employed", "self_employed", "retired", "unemployed"],
        "format": "text", "why": "Income continuity",
    },
    "employment_tenure_months": {
        "label": "Employment tenure", "type": "number", "critical": False,
        "tolerance": 0.05, "format": "months", "higher_is_better": True,
        "why": "Income stability",
    },
    "delinquencies_24m": {
        "label": "Delinquencies (24m)", "type": "number", "critical": True,
        "tolerance": 0.01, "format": "count", "higher_is_better": False,
        "why": "Observed repayment discipline",
    },
    "utilization_pct": {
        "label": "Credit utilization", "type": "number", "critical": False,
        "tolerance": 0.02, "format": "percent", "higher_is_better": False,
        "why": "Current leverage stress",
    },
    "identity_verified": {
        "label": "Identity verified", "type": "bool", "critical": True,
        "format": "bool", "why": "Fraud prevention and KYC obligation",
    },
    "sanctions_hit": {
        "label": "Sanctions match", "type": "bool", "critical": True,
        "format": "bool", "why": "Legal prohibition on servicing",
    },
    "bankruptcy_active": {
        "label": "Active bankruptcy", "type": "bool", "critical": True,
        "format": "bool", "why": "Legal / policy eligibility",
    },
    "kyc_document": {
        "label": "KYC document", "type": "category", "critical": False,
        "options": ["valid", "expired", "missing"], "format": "text",
        "why": "Evidence quality for identity claim",
    },
    "current_limit": {
        "label": "Current limit", "type": "number", "critical": True,
        "tolerance": 0.0, "format": "money", "why": "Baseline for exposure",
    },
    "requested_limit": {
        "label": "Requested limit", "type": "number", "critical": True,
        "tolerance": 0.0, "format": "money", "why": "Requested exposure",
    },
    "account_age_months": {
        "label": "Account age", "type": "number", "critical": False,
        "tolerance": 0.01, "format": "months", "higher_is_better": True,
        "why": "Relationship depth",
    },
    "dti_ratio": {
        "label": "Debt-to-income", "type": "number", "critical": False,
        "tolerance": 0.02, "format": "ratio", "higher_is_better": False,
        "why": "Derived affordability constraint",
    },
}

# ---------------------------------------------------------------------------
# Policy pack
# ---------------------------------------------------------------------------
POLICY = {
    "id": POLICY_ID,
    "version": POLICY_VERSION,
    "name": POLICY_NAME,
    "thresholds": {
        "approve": 0.78,
        "conditions": 0.64,
        "escalate": 0.50,
        "min_confidence": 0.60,
    },
    "max_increase_ratio": 1.50,
    "review_unresolved_severities": ["high", "critical"],
    "required_claims": [
        "credit_score", "annual_income", "monthly_obligations",
        "employment_status", "delinquencies_24m", "identity_verified",
        "sanctions_hit", "bankruptcy_active", "current_limit",
        "requested_limit",
    ],
    "optional_claims": [
        "employment_tenure_months", "utilization_pct", "account_age_months",
        "kyc_document",
    ],
    "rules": [
        {
            "id": "P-SANC", "title": "Sanctions prohibition",
            "text": "A confirmed sanctions match prohibits servicing.",
            "effect": "DECLINE", "severity": "critical",
        },
        {
            "id": "P-BANK", "title": "Active bankruptcy",
            "text": "Active bankruptcy is ineligible for new unsecured exposure.",
            "effect": "DECLINE", "severity": "critical",
        },
        {
            "id": "P-KYC", "title": "Identity must be verified",
            "text": "No decision without verified identity.",
            "effect": "REQUEST_MORE_INFO", "severity": "critical",
        },
        {
            "id": "P-DOC", "title": "Complete application file",
            "text": "All critical evidence must be present before a final decision.",
            "effect": "REQUEST_MORE_INFO", "severity": "high",
        },
        {
            "id": "P-CONF", "title": "Resolve material conflicts",
            "text": "Unresolved high/critical conflicts route to human review.",
            "effect": "ESCALATE", "severity": "high",
        },
        {
            "id": "P-EXPO", "title": "Exposure growth cap",
            "text": "Requested increases above 1.5x current limit require review.",
            "effect": "ESCALATE", "severity": "medium",
        },
        {
            "id": "P-CONFIDENCE", "title": "Minimum decision confidence",
            "text": "Decisions below 60% confidence require human review.",
            "effect": "ESCALATE", "severity": "medium",
        },
    ],
}

# ---------------------------------------------------------------------------
# Scoring components (banded rules)
# ---------------------------------------------------------------------------
# Each component contributes at most one band.  `weight_key` gives learned
# weights a stable identity across restarts.  Negative weights are evidence
# against a good outcome.
COMPONENTS = [
    {
        "id": "credit", "claim": "credit_score", "label": "Credit score",
        "bands": [
            {"label": "740+", "lo": 740, "hi": 1000, "weight": 2.10},
            {"label": "700-739", "lo": 700, "hi": 740, "weight": 1.35},
            {"label": "660-699", "lo": 660, "hi": 700, "weight": 0.45},
            {"label": "620-659", "lo": 620, "hi": 660, "weight": -0.70},
            {"label": "<620", "lo": 0, "hi": 620, "weight": -1.90},
        ],
    },
    {
        "id": "dti", "claim": "dti_ratio", "label": "Debt-to-income",
        "bands": [
            {"label": "<0.30", "lo": 0.0, "hi": 0.30, "weight": 1.15},
            {"label": "0.30-0.40", "lo": 0.30, "hi": 0.40, "weight": 0.50},
            {"label": "0.40-0.50", "lo": 0.40, "hi": 0.50, "weight": -0.75},
            {"label": ">=0.50", "lo": 0.50, "hi": 9.0, "weight": -1.55},
        ],
    },
    {
        "id": "delinq", "claim": "delinquencies_24m", "label": "Delinquencies",
        "bands": [
            {"label": "0", "lo": 0, "hi": 1, "weight": 0.70},
            {"label": "1", "lo": 1, "hi": 2, "weight": -0.45},
            {"label": "2+", "lo": 2, "hi": 99, "weight": -1.40},
        ],
    },
    {
        "id": "util", "claim": "utilization_pct", "label": "Utilization",
        "bands": [
            {"label": "<30%", "lo": 0, "hi": 30, "weight": 0.45},
            {"label": "30-60%", "lo": 30, "hi": 60, "weight": -0.15},
            {"label": ">=60%", "lo": 60, "hi": 200, "weight": -0.80},
        ],
    },
    {
        "id": "tenure", "claim": "employment_tenure_months",
        "label": "Employment tenure",
        "bands": [
            {"label": "24m+", "lo": 24, "hi": 1000, "weight": 0.50},
            {"label": "12-23m", "lo": 12, "hi": 24, "weight": 0.15},
            {"label": "<12m", "lo": 0, "hi": 12, "weight": -0.45},
        ],
    },
    {
        "id": "age", "claim": "account_age_months", "label": "Account age",
        "bands": [
            {"label": "36m+", "lo": 36, "hi": 1000, "weight": 0.40},
            {"label": "12-35m", "lo": 12, "hi": 36, "weight": 0.05},
            {"label": "<12m", "lo": 0, "hi": 12, "weight": -0.35},
        ],
    },
    {
        "id": "employment", "claim": "employment_status",
        "label": "Employment status", "type": "category",
        "weights": {
            "employed": 0.35, "self_employed": 0.10,
            "retired": 0.05, "unemployed": -1.20,
        },
    },
    {
        "id": "request", "claim": "request_ratio",
        "label": "Exposure increase", "type": "ratio",
        "inputs": ["requested_limit", "current_limit"],
        "bands": [
            {"label": "<35%", "lo": 0, "hi": 0.35, "weight": 0.35},
            {"label": "35-75%", "lo": 0.35, "hi": 0.75, "weight": 0.05},
            {"label": ">=75%", "lo": 0.75, "hi": 99.0, "weight": -0.45},
        ],
    },
]

SEVERITY_PENALTY = {"low": 0.02, "medium": 0.06, "high": 0.15, "critical": 0.28}

# Outome taxonomy -> binary "good" label.  DOCUMENTATION_ERROR is treated as
# unlabelled for calibration but still drives process/source learning.
OUTCOME_LABELS = {
    "GOOD": 1,
    "PAID_AS_AGREED": 1,
    "DELINQUENT": 0,
    "DEFAULT": 0,
    "FRAUD": 0,
    "DOCUMENTATION_ERROR": None,
}

DECISION_ACTIONS = [
    "APPROVE", "APPROVE_WITH_CONDITIONS", "ESCALATE",
    "REQUEST_MORE_INFO", "DECLINE",
]
