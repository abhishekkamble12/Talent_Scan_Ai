"""
Pydantic Schemas for TalentScan AI
==================================
Strict data contracts for Jobs, Requirement Chips, Candidate Scoring,
Evidence Citations, and Comparison Matrix.
"""

from typing import List, Literal, Optional, Any, Dict
from pydantic import BaseModel, Field


class RequirementChip(BaseModel):
    id: Optional[str] = None
    text: str = Field(..., description="Requirement description, e.g. '5+ years Python backend'")
    category: str = Field("must_have", description="'must_have' or 'nice_to_have'")
    weight: Optional[float] = None
    sort_order: int = 0


class JobCreate(BaseModel):
    title: Optional[str] = Field(None, description="Optional job title (auto-extracted from JD if omitted)")
    description: str = Field(..., description="Full text of the job description")
    workspace_type: str = Field("recruiter", description="'recruiter' or 'candidate'")
    requirements: Optional[List[RequirementChip]] = None


class JobUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None


class RequirementsUpdate(BaseModel):
    requirements: List[RequirementChip]


class JobResponse(BaseModel):
    id: str
    org_id: Optional[str] = None
    owner_id: Optional[str] = None
    workspace_type: str = "recruiter"
    title: str
    description: str
    requirements: List[RequirementChip] = []
    candidates_count: int = 0
    created_at: str
    updated_at: str


class RequirementScore(BaseModel):
    requirement_id: str
    requirement_text: str
    category: str  # "must_have" | "nice_to_have"
    requirement_category: Optional[str] = None
    verdict: str  # "met" | "partial" | "missing"
    evidence_quote: Optional[str] = ""
    page_number: Optional[int] = 1
    confidence: str = "high"  # "high" | "medium" | "low"
    reasoning: Optional[str] = ""


class RiskFlag(BaseModel):
    type: str  # "employment_gap" | "low_evidence" | "tenure" | "missing_critical"
    description: str
    severity: str = "medium"  # "low" | "medium" | "high"


class CandidateListItem(BaseModel):
    id: str
    job_id: str
    org_id: Optional[str] = None
    owner_id: Optional[str] = None
    filename: str
    file_url: Optional[str] = None
    name: str
    email: Optional[str] = ""
    skills: Optional[str] = ""
    education: Optional[str] = ""
    years_exp: float = 0.0
    status: str = "new"  # "new" | "shortlisted" | "maybe" | "rejected"
    notes: Optional[str] = ""
    fit_score: int = 0
    summary: Optional[str] = ""
    gaps: Optional[str] = ""
    must_haves_met: int = 0
    must_haves_total: int = 0
    nice_to_haves_met: int = 0
    nice_to_haves_total: int = 0
    source: Optional[str] = "direct_upload"
    share_token: Optional[str] = None
    share_enabled: Optional[bool] = False
    score_breakdown: Optional[List[Dict[str, Any]]] = []
    risk_flags: Optional[List[RiskFlag]] = []
    created_at: str
    updated_at: str


class CandidateDetail(BaseModel):
    id: str
    job_id: str
    org_id: Optional[str] = None
    owner_id: Optional[str] = None
    filename: str
    file_url: Optional[str] = None
    parsed_text: Optional[str] = None
    github_url: Optional[str] = None
    is_master_profile: bool = False
    name: str
    email: Optional[str] = ""
    phone: Optional[str] = ""
    skills: Optional[str] = ""
    education: Optional[str] = ""
    years_exp: float = 0.0
    status: str = "new"
    notes: Optional[str] = ""
    fit_score: int = 0
    summary: Optional[str] = ""
    gaps: Optional[str] = ""
    must_haves_met: int = 0
    must_haves_total: int = 0
    nice_to_haves_met: int = 0
    nice_to_haves_total: int = 0
    source: Optional[str] = "direct_upload"
    share_token: Optional[str] = None
    share_enabled: Optional[bool] = False
    requirements: List[RequirementScore] = []
    interview_questions: List[str] = []
    risk_flags: List[RiskFlag] = []
    created_at: str
    updated_at: str


class CandidateStatusUpdate(BaseModel):
    status: Optional[Literal["new", "shortlisted", "maybe", "rejected"]] = None
    notes: Optional[str] = None


class CompareRequest(BaseModel):
    candidate_ids: List[str]


class AuthMeResponse(BaseModel):
    user_id: str
    db_user_id: Optional[str] = None
    org_id: Optional[str] = None
    email: str = ""
    full_name: str = ""
    role: str = "member"
    plan_tier: str = "free"


class PacketCreate(BaseModel):
    job_id: str
    candidate_ids: List[str]
    expires_in_days: int = 14


class BulletRewriteRequest(BaseModel):
    criterion_text: str


class BulletRewriteResponse(BaseModel):
    evaluation_id: str
    rewrites: List[dict]


class JobAlertCreate(BaseModel):
    resume_id: str
    keywords: List[str] = Field(default_factory=list)
    locations: List[str] = Field(default_factory=list)
    min_score_threshold: int = 68
    is_active: bool = True


class JobFeedIngestRequest(BaseModel):
    keywords: str = "software engineer"
    location: str = "India"
    num_pages: int = 1
