#!/usr/bin/env python3
"""
Research Opportunity Agent
Matches students with research opportunities based on their profile.

Author: Tim Smith
Note: All Code owned by Tim
"""

import logging
import calendar
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import List, Optional

from dedupe import DuplicateFilter

log = logging.getLogger(__name__)


def _link_statuses():
    try:
        data = json.loads(Path(__file__).with_name("research_link_status.json").read_text())
        checked = date.fromisoformat(data["checked_on"])
        if not 0 <= (date.today() - checked).days <= 60:
            return {}, None
        return data.get("links", {}), data.get("checked_on")
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        log.warning("Research link status file unavailable")
        return {}, None


def _normalize_major(value: str) -> str:
    text = re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()
    text = re.sub(r"^(?:bachelor of (?:science|arts) in|bs in|ba in) ", "", text)
    aliases = {
        "computer sci": "computer science", "cs": "computer science",
        "comp sci": "computer science", "comp engineering": "computer engineering",
        "mech engineering": "mechanical engineering", "ee": "electrical engineering",
        "math": "mathematics", "applied math": "applied mathematics",
        "bio": "biology", "pre med": "pre med",
    }
    return aliases.get(text, text)


def _major_matches(student_major: str, eligible_major: str) -> bool:
    student = _normalize_major(student_major)
    eligible = _normalize_major(eligible_major)
    if not student or not eligible:
        return False
    if eligible == "all majors" or student == eligible:
        return True
    # A broad engineering listing can include a specific engineering degree,
    # but a general engineering student is not automatically a match for a specialty.
    return eligible == "engineering" and student.endswith(" engineering")


@dataclass
class ResearchOpportunity:
    """Research opportunity data class"""
    name: str
    organization: str
    research_area: str
    location: str  # University, Lab, or "Nationwide"
    compensation_type: str  # "Paid", "Credit", "Stipend", "Volunteer"
    stipend_amount: int  # 0 for unpaid
    duration: str  # "Summer 10 weeks", "Academic year", "Flexible"
    deadline: str
    gpa_min: float
    gpa_preferred: float
    eligible_years: List[str]  # ["Freshman", "Sophomore", "Junior", "Senior"]
    majors: List[str]  # ["Computer Science", "Biology", etc.]
    description: str
    application_url: str
    application_tips: str
    housing_provided: bool
    travel_covered: bool
    category: str  # "Federal REU", "University", "Corporate", "Lab"
    competitiveness: str  # "Low", "Medium", "High", "Very High"
    # Optional identity / skill targeting (used for boosting and filtering)
    target_identities: List[str] = field(default_factory=list)
    # values like: "First-Gen", "URM", "Black", "Hispanic", "Native American",
    # "Pacific Islander", "Women", "LGBTQ+", "Disability", "Veteran", "International"
    skills_match: List[str] = field(default_factory=list)
    # values like: "Programming", "Research", "Leadership", "Writing"
    citizenship_required: bool = False
    # A review confirms the official program page and stated cycle, not admission.
    verified_on: Optional[str] = None
    institution_required: Optional[str] = None
    excluded_institutions: List[str] = field(default_factory=list)
    eligibility_notes: str = ""
    link_status: str = "unchecked"
    link_checked_on: Optional[str] = None
    priority_score: float = 0.0
    days_until_deadline: int = 999

    def has_recent_review(self, today=None) -> bool:
        """Require a dated editorial review before displaying a catalog entry."""
        if not self.verified_on:
            return False
        try:
            reviewed = date.fromisoformat(self.verified_on)
        except ValueError:
            return False
        return 0 <= ((today or date.today()) - reviewed).days <= 180

    @staticmethod
    def _tokens(value) -> List[str]:
        if not value:
            return []
        if isinstance(value, list):
            return [str(v).strip().lower() for v in value if str(v).strip()]
        return [t.strip().lower() for t in str(value).split(",") if t.strip()]

    def matches_profile(self, profile: dict) -> bool:
        """Hard filters — return False to exclude this opportunity."""
        try:
            student_gpa = float(profile.get("gpa", 0))
        except (TypeError, ValueError):
            student_gpa = 0.0
        if student_gpa < self.gpa_min:
            return False

        student_year = (profile.get("year") or "").strip()
        if self.eligible_years and "All" not in self.eligible_years:
            if student_year and student_year not in self.eligible_years:
                return False

        if not any(_major_matches(profile.get("major", ""), m) for m in self.majors):
            return False

        if self.citizenship_required:
            residency = (profile.get("residency") or "").lower()
            if "international" in residency:
                return False

        return True

    def identity_hits(self, profile: dict) -> int:
        """How many of target_identities the student's profile matches."""
        identity_hits = 0
        if self.target_identities:
            heritage_tokens = self._tokens(profile.get("heritage"))
            disability_tokens = self._tokens(profile.get("disability"))
            gender = (profile.get("gender") or "").lower()
            urm_terms = {
                "black", "african american", "hispanic", "latino", "latina",
                "native american", "indigenous", "pacific islander", "alaska native",
            }
            is_urm = any(t in urm_terms or any(u in t for u in urm_terms) for t in heritage_tokens)

            for tag in self.target_identities:
                tag_l = tag.lower()
                if tag_l == "first-gen" and profile.get("first_gen"):
                    identity_hits += 1
                elif tag_l == "urm" and is_urm:
                    identity_hits += 1
                elif tag_l in {"black", "hispanic", "native american", "pacific islander", "asian american"}:
                    if any(tag_l in t or t in tag_l for t in heritage_tokens):
                        identity_hits += 1
                elif tag_l in {"women", "female"} and gender in {"female", "non-binary"}:
                    identity_hits += 1
                elif tag_l == "lgbtq+" and gender in {"lgbtq+", "non-binary"}:
                    identity_hits += 1
                elif tag_l == "disability" and disability_tokens:
                    identity_hits += 1
                elif tag_l == "veteran" and profile.get("military"):
                    identity_hits += 1
        return identity_hits

    def calculate_priority(self, profile: dict):
        """Priority score 0-100. Higher = better match."""
        score = 0.0
        try:
            student_gpa = float(profile.get("gpa", 0))
        except (TypeError, ValueError):
            student_gpa = 0.0

        # Stipend weight (up to 35)
        if self.stipend_amount > 0:
            score += min((self.stipend_amount / 10000) * 35, 35)

        # GPA match (up to 25)
        if student_gpa >= self.gpa_preferred:
            score += 25
        elif student_gpa >= self.gpa_min:
            score += 12

        # Housing/Travel (up to 15)
        if self.housing_provided:
            score += 8
        if self.travel_covered:
            score += 7

        # Competition (up to 10) — inverse
        comp_scores = {"Low": 10, "Medium": 7, "High": 4, "Very High": 2}
        score += comp_scores.get(self.competitiveness, 5)

        # Identity boost (up to 15)
        if self.target_identities:
            score += min(self.identity_hits(profile) * 8, 15)

        # Skill boost (up to 5)
        if self.skills_match:
            skill_tokens = self._tokens(profile.get("skills"))
            if any(any(s.lower() in t or t in s.lower() for t in skill_tokens) for s in self.skills_match):
                score += 5

        self.priority_score = round(min(score, 100), 2)


def _parse_deadline_rolling(deadline_str: str, now=None):
    """Parse the stated date only; never infer a new application cycle."""
    today = (now or datetime.now()).date()
    if not deadline_str or any(deadline_str.lower().startswith(w) for w in ('rolling', 'varies', 'flexible', 'tbd')):
        return deadline_str, 999

    # Take the final explicit date in a range, preserving qualifiers for display.
    months = "|".join(calendar.month_name[1:]) + "|" + "|".join(calendar.month_abbr[1:])
    dates = list(re.finditer(rf"\b(?:{months})\s+\d{{1,2}},?\s+\d{{4}}\b", deadline_str, re.I))
    candidates = [(dates[-1].group(), fmt) for fmt in ("%B %d, %Y", "%b %d, %Y", "%B %d %Y", "%b %d %Y")] if dates else []
    numeric = re.search(r"\b(?:\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})\b", deadline_str)
    if numeric:
        candidates.extend((numeric.group(), fmt) for fmt in ("%m/%d/%Y", "%Y-%m-%d"))
    for value, fmt in candidates:
        try:
            parsed = datetime.strptime(value, fmt).date()
            return parsed.strftime("%B %d, %Y"), (parsed - today).days
        except ValueError:
            pass
    month = re.search(rf"\b({months})\s+(\d{{4}})\b", deadline_str, re.I)
    if month:
        for fmt in ("%B %Y", "%b %Y"):
            try:
                parsed = datetime.strptime(month.group(), fmt).date()
                end = parsed.replace(day=calendar.monthrange(parsed.year, parsed.month)[1])
                return deadline_str, (end - today).days
            except ValueError:
                pass
    return deadline_str, 999


class ResearchOpportunityAgent:
    """Agent to find and match research opportunities"""

    def __init__(self, student_profile: dict):
        self.student_profile = student_profile
        self.opportunities: List[ResearchOpportunity] = []

    def research_opportunities(self) -> List[ResearchOpportunity]:
        self.opportunities = []
        self.add_reviewed_programs()
        self._drop_duplicates()

        # Identity/need-restricted programs (e.g. McNair, LSAMP, NIH UGSP) are
        # gated on first-gen / low-income / URM status. target_identities is set
        # precisely on those programs and empty on every merit-open one. They're
        # excluded unless the student reports financial need, and even then only
        # shown when the profile matches at least one of the targeted identities.
        include_restricted = bool(self.student_profile.get("financial_need"))
        candidates = [
            o for o in self.opportunities
            if o.has_recent_review()
            and o.link_status in {"reachable", "restricted"}
            and (not o.institution_required or
                 _normalize_major(self.student_profile.get("university", "")) ==
                 _normalize_major(o.institution_required))
            and _normalize_major(self.student_profile.get("university", "")) not in
                {_normalize_major(name) for name in o.excluded_institutions}
            and (not o.target_identities or
                 (include_restricted and o.identity_hits(self.student_profile) > 0))
        ]
        matched = [o for o in candidates if o.matches_profile(self.student_profile)]
        for opp in matched:
            opp.calculate_priority(self.student_profile)
        matched.sort(key=lambda x: x.priority_score, reverse=True)
        for opp in matched:
            opp.deadline, opp.days_until_deadline = _parse_deadline_rolling(opp.deadline)
        return [opp for opp in matched if opp.days_until_deadline >= 0]

    def _drop_duplicates(self):
        """Keep the first entry for each program; catalog methods can overlap."""
        seen = DuplicateFilter()
        unique = []
        for opp in self.opportunities:
            if seen.is_duplicate(opp.name):
                log.debug("Skipping duplicate research opportunity %r", opp.name)
                continue
            seen.add(opp.name)
            unique.append(opp)
        self.opportunities = unique

    def add_reviewed_programs(self):
        """Official pages reviewed for the stated cycle; see eligibility notes."""
        common = dict(
            compensation_type="Stipend", duration="Summer",
            gpa_min=0, gpa_preferred=0,
            housing_provided=False, travel_covered=False,
            category="University", competitiveness="High",
            application_tips="Confirm eligibility and submission instructions on the official page.",
            verified_on="2026-12-26",
        )
        self.opportunities.extend([
            ResearchOpportunity(
                **common, stipend_amount=0, name="DOE Science Undergraduate Laboratory Internships (SULI)",
                organization="U.S. Department of Energy", research_area="STEM and science policy",
                location="DOE national laboratories", deadline="January 6, 2027",
                majors=["Physics", "Chemistry", "Engineering", "Computer Science",
                        "Mathematics", "Biology", "Environmental Science"],
                eligible_years=["Freshman", "Sophomore", "Junior", "Senior"],
                description="Mentored research at participating DOE laboratories.",
                application_url="https://science.osti.gov/wdts/suli/key-Dates",
                eligibility_notes="Summer 2027 deadline: 5 p.m. ET. Check citizenship, enrollment and STEM coursework requirements.",
            ),
            ResearchOpportunity(
                **common, stipend_amount=8000, name="Columbia IICD Summer Research Program",
                organization="Columbia University", research_area="Cancer and mathematical sciences",
                location="New York, NY", deadline="February 1, 2027",
                majors=["Mathematics", "Computer Science", "Statistics", "Biology",
                        "Data Science", "Engineering", "Biochemistry"],
                eligible_years=["Freshman", "Sophomore", "Junior", "Senior"],
                description="Ten-week mentored research program; $8,000 stipend.",
                application_url="https://cancerdynamics.columbia.edu/summer-research-internship",
                excluded_institutions=["Columbia University", "Columbia", "Barnard College", "Barnard"],
                eligibility_notes="Deadline 11:59 p.m. ET. Not open to Columbia/Barnard students or students graduating before fall 2027. Work authorization required.",
            ),
            ResearchOpportunity(
                **{**common, "housing_provided": True, "travel_covered": True},
                stipend_amount=0, name="Colorado College MCURE",
                organization="Colorado College", research_area="Mathematics and computational biology",
                location="Colorado Springs, CO", deadline="February 15, 2027",
                majors=["Mathematics", "Applied Mathematics", "Computer Science", "Statistics"],
                eligible_years=["Freshman", "Sophomore", "Junior", "Senior"],
                description="Summer research in mathematical and computational modeling.",
                application_url="https://www.coloradocollege.edu/academics/dept/mathcs/mcure/mcure2027.html",
                eligibility_notes="Full consideration by February 15. US college enrollment and specified math coursework or Python experience required.",
            ),
            ResearchOpportunity(
                **common, stipend_amount=0, name="Harvard Summer Humanities and Arts Research Program",
                organization="Harvard University", research_area="Humanities and arts",
                location="Cambridge, MA", deadline="February 1, 2027",
                majors=["History", "Art History", "English", "Art", "Literature", "Philosophy"],
                eligible_years=["Freshman", "Sophomore", "Junior", "Senior"],
                description="Faculty-mentored humanities and arts research.",
                application_url="https://uraf.harvard.edu/sharp",
                institution_required="Harvard University",
                eligibility_notes="Continuing Harvard College undergraduates only. Deadline noon ET.",
            ),
            ResearchOpportunity(
                **common, stipend_amount=5000, name="UChicago Business Research - Chicago",
                organization="University of Chicago", research_area="Business research and analysis",
                location="Chicago, IL", deadline="February 15, 2027",
                majors=["Business", "Business Administration", "Economics", "Finance", "Management"],
                eligible_years=["Freshman", "Sophomore"],
                description="Research internships with professors in the Chicago area; $5,000 stipend.",
                application_url="https://careeradvancement.uchicago.edu/student-opportunities/internships/internship-programs/business-specialized-internship-programs/",
                institution_required="University of Chicago",
                eligibility_notes="First- and second-year students; deadline applies to cycle 2.",
            ),
            ResearchOpportunity(
                **common, stipend_amount=0, name="Columbia Business School Summer Research Internship",
                organization="Columbia Business School", research_area="Business and economics",
                location="New York, NY", deadline="December 31, 2026",
                majors=["Business", "Business Administration", "Economics", "Finance",
                        "Management", "Accounting", "Marketing", "Statistics", "Mathematics",
                        "Computer Science", "Psychology"],
                eligible_years=["Sophomore", "Junior"],
                description="Paid research with business faculty. Pay is hourly; housing is not provided.",
                application_url="https://business.columbia.edu/research-resources/research-opportunities/summer-research-internship",
                eligibility_notes="Designed for rising juniors and seniors at US institutions. Rolling review; statistics or econometrics and software experience expected.",
            ),
            ResearchOpportunity(
                **common, stipend_amount=6000, name="Carnegie Mellon Summer Program for Undergraduate Researchers",
                organization="Carnegie Mellon University", research_area="Developmental psychology",
                location="Pittsburgh, PA", deadline="January 30, 2027",
                majors=["Psychology", "Cognitive Science", "Developmental Psychology"],
                eligible_years=["Sophomore", "Junior"],
                description="Eight weeks of mentored developmental psychology research.",
                application_url="https://www.cmu.edu/dietrich/psychology/spur/",
                eligibility_notes="Pittsburgh residents or local students staying in Pittsburgh; US citizens, nationals or permanent residents only.",
            ),
            ResearchOpportunity(
                **{**common, "gpa_min": 3.0, "gpa_preferred": 3.0,
                   "housing_provided": True, "travel_covered": True},
                stipend_amount=0, name="Harvard Biological Sciences in Public Health Summer Internship",
                organization="Harvard T.H. Chan School of Public Health", research_area="Biological sciences and public health",
                location="Boston, MA", deadline="February 5, 2027",
                majors=["Biology", "Biochemistry", "Public Health", "Neuroscience"],
                eligible_years=["Sophomore", "Junior"],
                description="Eight weeks of faculty-mentored biological research with housing and travel support.",
                application_url="https://hsph.harvard.edu/fellowship-special-program/biological-sciences-undergraduate-summer-internship/",
                eligibility_notes="GPA 3.0+, biology coursework, US citizenship or permanent residency, and first-generation or economically disadvantaged background required.",
            ),
        ])
        statuses, checked_on = _link_statuses()
        for opportunity in self.opportunities:
            opportunity.link_status = statuses.get(opportunity.application_url, "unchecked")
            opportunity.link_checked_on = checked_on if opportunity.application_url in statuses else None

    def add_federal_reu_programs(self):
        self.opportunities.extend([
            ResearchOpportunity(
                name="NSF REU in Computer Science",
                organization="National Science Foundation",
                research_area="Computer Science, AI, Cybersecurity, HCI",
                location="Nationwide (100+ sites)",
                compensation_type="Stipend", stipend_amount=6000,
                duration="Summer 10 weeks",
                deadline="February 1 - March 1, 2026",
                gpa_min=3.0, gpa_preferred=3.3,
                eligible_years=["Sophomore", "Junior", "Senior"],
                majors=["Computer Science", "Computer Engineering", "Information Technology"],
                description="Intensive summer research at top universities across the US",
                application_url="https://www.nsf.gov/crssprgm/reu/list_result.jsp?unitid=5049",
                application_tips="Apply to 5-10 programs, personalize each statement, reach out to PIs",
                housing_provided=True, travel_covered=True,
                category="Federal REU", competitiveness="High",
                skills_match=["Programming", "Research"], citizenship_required=True,
            ),
            ResearchOpportunity(
                name="NSF REU in Engineering",
                organization="National Science Foundation",
                research_area="Mechanical, Electrical, Chemical, Civil Engineering",
                location="Nationwide (150+ sites)",
                compensation_type="Stipend", stipend_amount=6000,
                duration="Summer 10 weeks",
                deadline="February 1 - March 1, 2026",
                gpa_min=3.0, gpa_preferred=3.5,
                eligible_years=["Sophomore", "Junior", "Senior"],
                majors=["Engineering", "Mechanical Engineering", "Electrical Engineering", "Chemical Engineering"],
                description="Hands-on research in engineering labs nationwide",
                application_url="https://www.nsf.gov/crssprgm/reu/list_result.jsp?unitid=5050",
                application_tips="Strong preference for US citizens, highlight relevant coursework",
                housing_provided=True, travel_covered=True,
                category="Federal REU", competitiveness="High",
                skills_match=["Research", "Design"], citizenship_required=True,
            ),
            ResearchOpportunity(
                name="NSF REU in Biological Sciences",
                organization="National Science Foundation",
                research_area="Biology, Biochemistry, Ecology, Neuroscience",
                location="Nationwide (80+ sites)",
                compensation_type="Stipend", stipend_amount=5500,
                duration="Summer 8-10 weeks",
                deadline="February 1 - March 1, 2026",
                gpa_min=3.0, gpa_preferred=3.4,
                eligible_years=["Sophomore", "Junior", "Senior"],
                majors=["Biology", "Biochemistry", "Neuroscience", "Pre-Med"],
                description="Research in molecular biology, ecology, genetics, and more",
                application_url="https://www.nsf.gov/crssprgm/reu/list_result.jsp?unitid=5047",
                application_tips="Lab experience helpful but not required, emphasize scientific curiosity",
                housing_provided=True, travel_covered=True,
                category="Federal REU", competitiveness="Medium",
                skills_match=["Research"], citizenship_required=True,
            ),
            ResearchOpportunity(
                name="NSF REU in Physics and Astronomy",
                organization="National Science Foundation",
                research_area="Physics, Astrophysics, Particle Physics, Cosmology",
                location="Nationwide (50+ sites)",
                compensation_type="Stipend", stipend_amount=6500,
                duration="Summer 10 weeks",
                deadline="January 15 - February 15, 2026",
                gpa_min=3.2, gpa_preferred=3.6,
                eligible_years=["Sophomore", "Junior", "Senior"],
                majors=["Physics", "Astronomy", "Astrophysics", "Applied Physics"],
                description="Cutting-edge research at observatories, national labs, and universities",
                application_url="https://www.nsf.gov/crssprgm/reu/list_result.jsp?unitid=5054",
                application_tips="Strong math/physics background required, research experience valued",
                housing_provided=True, travel_covered=True,
                category="Federal REU", competitiveness="Very High",
                skills_match=["Research"], citizenship_required=True,
            ),
            ResearchOpportunity(
                name="NSF REU in Chemistry",
                organization="National Science Foundation",
                research_area="Organic, Inorganic, Physical, Analytical Chemistry",
                location="Nationwide (70+ sites)",
                compensation_type="Stipend", stipend_amount=5800,
                duration="Summer 10 weeks",
                deadline="February 1 - March 1, 2026",
                gpa_min=3.0, gpa_preferred=3.4,
                eligible_years=["Sophomore", "Junior", "Senior"],
                majors=["Chemistry", "Chemical Engineering", "Biochemistry"],
                description="Laboratory research in various chemistry disciplines",
                application_url="https://www.nsf.gov/crssprgm/reu/list_result.jsp?unitid=5048",
                application_tips="Lab safety training and coursework in chemistry required",
                housing_provided=True, travel_covered=True,
                category="Federal REU", competitiveness="Medium",
                skills_match=["Research"], citizenship_required=True,
            ),
            ResearchOpportunity(
                name="NSF REU in Mathematics",
                organization="National Science Foundation",
                research_area="Pure Math, Applied Math, Statistics, Data Science",
                location="Nationwide (60+ sites)",
                compensation_type="Stipend", stipend_amount=5500,
                duration="Summer 8-10 weeks",
                deadline="February 1 - March 1, 2026",
                gpa_min=3.2, gpa_preferred=3.6,
                eligible_years=["Sophomore", "Junior", "Senior"],
                majors=["Mathematics", "Statistics", "Applied Mathematics", "Data Science"],
                description="Independent and group research projects in mathematics",
                application_url="https://www.nsf.gov/crssprgm/reu/list_result.jsp?unitid=5044",
                application_tips="Highlight proof-writing experience and advanced coursework",
                housing_provided=True, travel_covered=True,
                category="Federal REU", competitiveness="High",
                skills_match=["Research"], citizenship_required=True,
            ),
        ])

    def add_nih_programs(self):
        self.opportunities.extend([
            ResearchOpportunity(
                name="NIH Summer Internship Program (SIP)",
                organization="National Institutes of Health",
                research_area="Biomedical Research, Public Health, Clinical Research",
                location="NIH Campus, Bethesda MD",
                compensation_type="Stipend", stipend_amount=3000,
                duration="Summer 8-10 weeks",
                deadline="March 1, 2026",
                gpa_min=3.0, gpa_preferred=3.5,
                eligible_years=["Sophomore", "Junior", "Senior"],
                majors=["Biology", "Pre-Med", "Public Health", "Neuroscience", "Chemistry"],
                description="Research at the world's premier biomedical research institution",
                application_url="https://www.training.nih.gov/programs/sip",
                application_tips="Very competitive, highlight relevant coursework and research interest",
                housing_provided=False, travel_covered=True,
                category="Federal Research", competitiveness="Very High",
                skills_match=["Research"], citizenship_required=False,
            ),
            ResearchOpportunity(
                name="NIH Undergraduate Scholarship Program (UGSP)",
                organization="National Institutes of Health",
                research_area="Biomedical, Behavioral, Social Sciences",
                location="NIH Campus + Your University",
                compensation_type="Stipend + Tuition", stipend_amount=20000,
                duration="Summer + Academic Year (up to 4 years)",
                deadline="February 28, 2026",
                gpa_min=3.5, gpa_preferred=3.8,
                eligible_years=["Sophomore", "Junior"],
                majors=["Biology", "Chemistry", "Pre-Med", "Public Health"],
                description="Prestigious scholarship with paid research and service commitment",
                application_url="https://www.training.nih.gov/programs/ugsp",
                application_tips="Service commitment required; priority to disadvantaged backgrounds",
                housing_provided=True, travel_covered=True,
                category="Federal Research", competitiveness="Very High",
                target_identities=["First-Gen", "URM"],
                skills_match=["Research"], citizenship_required=True,
            ),
            ResearchOpportunity(
                name="MARC U-STAR (Maximizing Access to Research Careers)",
                organization="NIH / NIGMS",
                research_area="Biomedical, Behavioral Research",
                location="Participating universities nationwide",
                compensation_type="Stipend + Tuition", stipend_amount=12000,
                duration="2 years (Junior + Senior)",
                deadline="Varies by campus (typically spring of Sophomore year)",
                gpa_min=3.2, gpa_preferred=3.5,
                eligible_years=["Sophomore"],
                majors=["Biology", "Chemistry", "Biochemistry", "Neuroscience", "Public Health"],
                description="Honors program preparing URM students for biomedical PhD programs",
                application_url="https://www.nigms.nih.gov/training/",
                application_tips="Must attend a participating institution; research experience and commitment to PhD valued",
                housing_provided=False, travel_covered=False,
                category="Identity-Focused", competitiveness="High",
                target_identities=["URM", "Black", "Hispanic", "Native American", "Pacific Islander"],
                citizenship_required=True,
            ),
        ])

    def add_nasa_programs(self):
        self.opportunities.extend([
            ResearchOpportunity(
                name="NASA STEM Gateway Internships",
                organization="NASA",
                research_area="Aerospace, Engineering, Computer Science, Physics",
                location="NASA Centers nationwide",
                compensation_type="Stipend", stipend_amount=7000,
                duration="Summer 10 weeks or Academic year",
                deadline="Rolling (apply early - February deadline for summer)",
                gpa_min=3.0, gpa_preferred=3.5,
                eligible_years=["Sophomore", "Junior", "Senior"],
                majors=["Aerospace Engineering", "Mechanical Engineering", "Computer Science", "Physics"],
                description="Internships at NASA centers working on real space missions",
                application_url="https://intern.nasa.gov/",
                application_tips="US citizenship required, apply early (December-January)",
                housing_provided=False, travel_covered=True,
                category="Federal Research", competitiveness="High",
                skills_match=["Programming", "Research", "Design"], citizenship_required=True,
            ),
            ResearchOpportunity(
                name="NASA Pathways Program",
                organization="NASA",
                research_area="Engineering, Science, IT, Business",
                location="Multiple NASA centers",
                compensation_type="Paid", stipend_amount=15000,
                duration="Multi-semester (paid co-op with conversion to full-time)",
                deadline="Rolling - check USAJOBS",
                gpa_min=3.0, gpa_preferred=3.4,
                eligible_years=["Sophomore", "Junior", "Senior"],
                majors=["Engineering", "Computer Science", "Mathematics", "Physics"],
                description="Pathways co-op leading to full-time NASA employment",
                application_url="https://www.usajobs.gov/Search/Results?l=&k=NASA%20Pathways",
                application_tips="Apply through USAJOBS; multi-tour commitment expected",
                housing_provided=False, travel_covered=False,
                category="Federal Research", competitiveness="High",
                citizenship_required=True,
            ),
        ])

    def add_doe_programs(self):
        self.opportunities.extend([
            ResearchOpportunity(
                name="DOE Science Undergraduate Laboratory Internship (SULI)",
                organization="Department of Energy",
                research_area="Physics, Chemistry, Engineering, Computer Science, Environmental Science",
                location="DOE National Labs (17 locations)",
                compensation_type="Stipend", stipend_amount=7200,
                duration="Summer 10 weeks",
                deadline="January 9, 2026",
                gpa_min=3.0, gpa_preferred=3.5,
                eligible_years=["Sophomore", "Junior", "Senior"],
                majors=["Physics", "Engineering", "Computer Science", "Chemistry"],
                description="Research at prestigious national laboratories (SLAC, Fermilab, LANL, etc.)",
                application_url="https://science.osti.gov/wdts/suli",
                application_tips="Competitive, highlight relevant coursework and research interests",
                housing_provided=True, travel_covered=True,
                category="Federal Research", competitiveness="High",
                skills_match=["Research", "Programming"], citizenship_required=True,
            ),
            ResearchOpportunity(
                name="DOE Community College Internships (CCI)",
                organization="Department of Energy",
                research_area="Applied Science, Engineering, Tech",
                location="DOE National Labs",
                compensation_type="Stipend", stipend_amount=6500,
                duration="Summer 10 weeks",
                deadline="January 9, 2026",
                gpa_min=3.0, gpa_preferred=3.3,
                eligible_years=["Freshman", "Sophomore"],
                majors=["Engineering", "Physics", "Chemistry", "Computer Science"],
                description="Technical internships for community college students at national labs",
                application_url="https://science.osti.gov/wdts/cci",
                application_tips="Community college students preferred",
                housing_provided=True, travel_covered=True,
                category="Federal Research", competitiveness="Medium",
                citizenship_required=True,
            ),
        ])

    def add_other_federal_programs(self):
        self.opportunities.extend([
            ResearchOpportunity(
                name="NIST Summer Undergraduate Research Fellowship (SURF)",
                organization="National Institute of Standards and Technology",
                research_area="Materials, Physics, Chemistry, Engineering, Computer Science",
                location="Gaithersburg MD, Boulder CO",
                compensation_type="Stipend", stipend_amount=6500,
                duration="Summer 11 weeks",
                deadline="February 15, 2026",
                gpa_min=3.0, gpa_preferred=3.5,
                eligible_years=["Sophomore", "Junior", "Senior"],
                majors=["Physics", "Chemistry", "Engineering", "Computer Science", "Mathematics"],
                description="Research with NIST scientists on measurement science and standards",
                application_url="https://www.nist.gov/surf",
                application_tips="Strong technical writing in personal statement is key",
                housing_provided=True, travel_covered=True,
                category="Federal Research", competitiveness="High",
                skills_match=["Research"], citizenship_required=True,
            ),
            ResearchOpportunity(
                name="NOAA Ernest F. Hollings Scholarship",
                organization="NOAA",
                research_area="Oceanography, Atmospheric Sciences, Climate, Marine Biology",
                location="NOAA facilities nationwide",
                compensation_type="Stipend + Tuition", stipend_amount=9500,
                duration="Summer 10 weeks + Academic year tuition ($9,500/yr)",
                deadline="January 31, 2026",
                gpa_min=3.0, gpa_preferred=3.5,
                eligible_years=["Sophomore"],
                majors=["Oceanography", "Marine Biology", "Atmospheric Sciences", "Environmental Science", "Biology"],
                description="2-year scholarship with paid NOAA internship",
                application_url="https://www.noaa.gov/office-education/hollings-scholarship",
                application_tips="Sophomores only; demonstrate environmental/ocean interest",
                housing_provided=False, travel_covered=True,
                category="Federal Research", competitiveness="High",
                citizenship_required=True,
            ),
            ResearchOpportunity(
                name="USDA REEU (Research and Extension Experiences for Undergraduates)",
                organization="USDA / NIFA",
                research_area="Agriculture, Food Science, Natural Resources, Environmental Science",
                location="Land-grant universities nationwide",
                compensation_type="Stipend", stipend_amount=5000,
                duration="Summer 8-10 weeks",
                deadline="February - March 2026 (varies by site)",
                gpa_min=2.8, gpa_preferred=3.3,
                eligible_years=["Freshman", "Sophomore", "Junior", "Senior"],
                majors=["Agriculture", "Food Science", "Biology", "Environmental Science", "Animal Science"],
                description="Hands-on research in food, agriculture, and natural resources",
                application_url="https://www.nifa.usda.gov/grants/programs/reeu",
                application_tips="Often less competitive than NSF REU; great gateway for first research experience",
                housing_provided=True, travel_covered=False,
                category="Federal Research", competitiveness="Medium",
                skills_match=["Research"], citizenship_required=False,
            ),
            ResearchOpportunity(
                name="Naval Research Enterprise Internship Program (NREIP)",
                organization="U.S. Navy / ONR",
                research_area="Engineering, Computer Science, Physics, Math, Chemistry",
                location="Navy labs (NRL, NSWC, NUWC, etc.)",
                compensation_type="Stipend", stipend_amount=7500,
                duration="Summer 10 weeks",
                deadline="October 30, 2025 (annual cycle)",
                gpa_min=3.0, gpa_preferred=3.5,
                eligible_years=["Sophomore", "Junior", "Senior"],
                majors=["Engineering", "Computer Science", "Physics", "Chemistry", "Mathematics"],
                description="Defense-oriented research at U.S. Navy laboratories",
                application_url="https://www.onr.navy.mil/education-outreach/sponsored-research/naval-research-enterprise-internship-program",
                application_tips="Apply early; security clearance not required but background check is",
                housing_provided=False, travel_covered=False,
                category="Federal Research", competitiveness="Medium",
                citizenship_required=True,
            ),
            ResearchOpportunity(
                name="Smithsonian Institution Internship Program",
                organization="Smithsonian Institution",
                research_area="Natural History, Anthropology, Art History, Astrophysics",
                location="Washington DC, NYC, Panama, others",
                compensation_type="Stipend", stipend_amount=6000,
                duration="10-12 weeks (Summer, Fall, Spring)",
                deadline="February 1, 2026 for summer",
                gpa_min=3.0, gpa_preferred=3.4,
                eligible_years=["Sophomore", "Junior", "Senior"],
                majors=["Biology", "History", "Anthropology", "Art History", "Physics", "Environmental Science"],
                description="Research at Smithsonian museums and research centers",
                application_url="https://internships.si.edu/",
                application_tips="Many opportunities — match interests to specific museum/center",
                housing_provided=False, travel_covered=False,
                category="Federal Research", competitiveness="Medium",
            ),
        ])

    def add_identity_focused_programs(self):
        self.opportunities.extend([
            ResearchOpportunity(
                name="McNair Scholars Program",
                organization="U.S. Department of Education / Host Universities",
                research_area="All disciplines (PhD preparation)",
                location="200+ host universities",
                compensation_type="Stipend", stipend_amount=3000,
                duration="Summer 8 weeks + Academic year mentoring",
                deadline="Varies by campus (usually spring sophomore/junior year)",
                gpa_min=3.0, gpa_preferred=3.3,
                eligible_years=["Sophomore", "Junior"],
                majors=["All majors"],
                description="Research and grad school prep for first-gen, low-income, and URM students",
                application_url="https://mcnairscholars.com/",
                application_tips="Must be first-gen + low-income OR URM; check if your school has a chapter",
                housing_provided=False, travel_covered=True,
                category="Identity-Focused", competitiveness="Medium",
                target_identities=["First-Gen", "URM"],
                skills_match=["Research"], citizenship_required=True,
            ),
            ResearchOpportunity(
                name="LSAMP (Louis Stokes Alliances for Minority Participation)",
                organization="National Science Foundation",
                research_area="STEM (broadly)",
                location="60+ LSAMP alliance campuses",
                compensation_type="Stipend", stipend_amount=4000,
                duration="Summer + Academic year support",
                deadline="Varies by alliance (typically spring)",
                gpa_min=2.8, gpa_preferred=3.2,
                eligible_years=["Freshman", "Sophomore", "Junior", "Senior"],
                majors=["Engineering", "Computer Science", "Biology", "Chemistry", "Physics", "Mathematics"],
                description="Mentoring, research, and support for URM students in STEM",
                application_url="https://www.lsamp.org/",
                application_tips="Must attend an LSAMP alliance institution",
                housing_provided=False, travel_covered=False,
                category="Identity-Focused", competitiveness="Medium",
                target_identities=["URM", "Black", "Hispanic", "Native American", "Pacific Islander"],
            ),
            ResearchOpportunity(
                name="Big Ten SROP (Summer Research Opportunities Program)",
                organization="Big Ten Academic Alliance",
                research_area="All disciplines",
                location="Big Ten universities (Michigan, Illinois, Purdue, etc.)",
                compensation_type="Stipend", stipend_amount=5000,
                duration="Summer 8-10 weeks",
                deadline="February 1, 2026",
                gpa_min=3.0, gpa_preferred=3.4,
                eligible_years=["Sophomore", "Junior"],
                majors=["All majors"],
                description="Faculty-mentored research at Big Ten universities; PhD prep focus",
                application_url="https://www.btaa.org/resources-for/students/srop/introduction",
                application_tips="Strong emphasis on URM and first-gen students; reach out to faculty mentors",
                housing_provided=True, travel_covered=True,
                category="Identity-Focused", competitiveness="High",
                target_identities=["URM", "First-Gen"],
            ),
            ResearchOpportunity(
                name="MIT Summer Research Program (MSRP)",
                organization="MIT",
                research_area="Science and Engineering",
                location="MIT Campus",
                compensation_type="Stipend", stipend_amount=7000,
                duration="Summer 9 weeks",
                deadline="January 12, 2026",
                gpa_min=3.5, gpa_preferred=3.7,
                eligible_years=["Sophomore", "Junior"],
                majors=["Engineering", "Computer Science", "Biology", "Chemistry", "Physics", "Mathematics"],
                description="MIT research program with strong URM/disadvantaged student focus",
                application_url="https://oge.mit.edu/msrp/",
                application_tips="Highly selective; non-MIT undergrads from underrepresented backgrounds",
                housing_provided=True, travel_covered=True,
                category="Identity-Focused", competitiveness="Very High",
                target_identities=["URM", "First-Gen"],
                skills_match=["Research"],
            ),
            ResearchOpportunity(
                name="SACNAS National Diversity in STEM Conference",
                organization="SACNAS",
                research_area="All STEM",
                location="Annual conference (rotating US city)",
                compensation_type="Travel award (~$1,500)", stipend_amount=1500,
                duration="3-day conference + research presentation",
                deadline="July 2026 for fall conference",
                gpa_min=2.5, gpa_preferred=3.0,
                eligible_years=["Freshman", "Sophomore", "Junior", "Senior"],
                majors=["All majors"],
                description="Present research, network with grad programs targeting Chicano/Hispanic/Native American students",
                application_url="https://www.sacnas.org/conference",
                application_tips="Travel awards competitive; abstract submission strengthens application",
                housing_provided=False, travel_covered=True,
                category="Identity-Focused", competitiveness="Low",
                target_identities=["Hispanic", "Native American", "URM"],
            ),
            ResearchOpportunity(
                name="SWE Collegiate Leadership Institute / Research Awards",
                organization="Society of Women Engineers",
                research_area="All Engineering disciplines",
                location="Varies",
                compensation_type="Travel award + Research support", stipend_amount=2000,
                duration="Summer or Academic year",
                deadline="February 15, 2026",
                gpa_min=3.0, gpa_preferred=3.4,
                eligible_years=["Sophomore", "Junior", "Senior"],
                majors=["Engineering", "Computer Science", "Computer Engineering"],
                description="Research stipends and conference travel for women in engineering",
                application_url="https://swe.org/scholarships/",
                application_tips="SWE membership encouraged; emphasize leadership in WE-affinity orgs",
                housing_provided=False, travel_covered=True,
                category="Identity-Focused", competitiveness="Medium",
                target_identities=["Women"],
            ),
        ])

    def add_university_programs(self):
        university = (self.student_profile.get("university") or "").lower()

        if "mit" in university:
            self.opportunities.append(ResearchOpportunity(
                name="MIT UROP (Undergraduate Research Opportunities Program)",
                organization="MIT",
                research_area="All STEM fields",
                location="MIT Campus",
                compensation_type="Paid or Credit", stipend_amount=4000,
                duration="Semester or Summer", deadline="Rolling",
                gpa_min=3.0, gpa_preferred=3.3,
                eligible_years=["Freshman", "Sophomore", "Junior", "Senior"],
                majors=["All majors"],
                description="Work directly with MIT faculty on cutting-edge research",
                application_url="https://urop.mit.edu/",
                application_tips="MIT students only, apply early for best placements",
                housing_provided=False, travel_covered=False,
                category="University", competitiveness="Medium",
            ))

        if "purdue" in university:
            self.opportunities.append(ResearchOpportunity(
                name="Purdue Summer Undergraduate Research Fellowship (SURF)",
                organization="Purdue University",
                research_area="Engineering, Science, Liberal Arts",
                location="Purdue Campus",
                compensation_type="Stipend", stipend_amount=4500,
                duration="Summer 10 weeks", deadline="February 1, 2026",
                gpa_min=3.0, gpa_preferred=3.3,
                eligible_years=["Sophomore", "Junior", "Senior"],
                majors=["All majors"],
                description="Full-time summer research with Purdue faculty",
                application_url="https://www.purdue.edu/undergrad-research/",
                application_tips="Purdue students preferred, connect with faculty beforehand",
                housing_provided=True, travel_covered=False,
                category="University", competitiveness="Medium",
            ))

        if "caltech" in university:
            self.opportunities.append(ResearchOpportunity(
                name="Caltech SURF (Summer Undergraduate Research Fellowships)",
                organization="Caltech",
                research_area="All sciences and engineering",
                location="Caltech Campus, Pasadena CA",
                compensation_type="Stipend", stipend_amount=7500,
                duration="Summer 10 weeks", deadline="February 22, 2026",
                gpa_min=3.3, gpa_preferred=3.6,
                eligible_years=["Sophomore", "Junior", "Senior"],
                majors=["All majors"],
                description="Independent research project mentored by Caltech faculty",
                application_url="https://sfp.caltech.edu/programs/surf",
                application_tips="Self-proposed projects scored highly; write a detailed proposal",
                housing_provided=True, travel_covered=False,
                category="University", competitiveness="High",
                skills_match=["Research"],
            ))

        if "stanford" in university:
            self.opportunities.append(ResearchOpportunity(
                name="Stanford Summer Research Program (SSRP)",
                organization="Stanford University",
                research_area="Biosciences, Engineering, Humanities",
                location="Stanford Campus",
                compensation_type="Stipend", stipend_amount=7000,
                duration="Summer 9 weeks", deadline="February 9, 2026",
                gpa_min=3.3, gpa_preferred=3.6,
                eligible_years=["Sophomore", "Junior"],
                majors=["All majors"],
                description="Mentored research and grad school preparation",
                application_url="https://undergradresearch.stanford.edu/",
                application_tips="Strong focus on URM students from non-Stanford institutions",
                housing_provided=True, travel_covered=True,
                category="University", competitiveness="Very High",
                target_identities=["URM", "First-Gen"],
            ))

        if "harvard" in university:
            self.opportunities.append(ResearchOpportunity(
                name="Harvard PRISE (Program for Research in Science and Engineering)",
                organization="Harvard University",
                research_area="Science, Engineering, Math",
                location="Harvard Campus",
                compensation_type="Stipend", stipend_amount=4500,
                duration="Summer 10 weeks", deadline="February 7, 2026",
                gpa_min=3.5, gpa_preferred=3.7,
                eligible_years=["Sophomore", "Junior"],
                majors=["All majors"],
                description="Residential research community for Harvard undergrads",
                application_url="https://uraf.harvard.edu/prise",
                application_tips="Harvard students only; identify Harvard faculty mentor first",
                housing_provided=True, travel_covered=False,
                category="University", competitiveness="High",
            ))

        if "berkeley" in university:
            self.opportunities.append(ResearchOpportunity(
                name="UC Berkeley SURF (Summer Undergraduate Research Fellowships)",
                organization="UC Berkeley",
                research_area="All disciplines",
                location="UC Berkeley Campus",
                compensation_type="Stipend", stipend_amount=5000,
                duration="Summer 8-10 weeks", deadline="February 6, 2026",
                gpa_min=3.0, gpa_preferred=3.3,
                eligible_years=["Sophomore", "Junior", "Senior"],
                majors=["All majors"],
                description="Independent research with Berkeley faculty mentor",
                application_url="https://research.berkeley.edu/surf",
                application_tips="Berkeley students; proposal-driven; build relationship with faculty mentor",
                housing_provided=False, travel_covered=False,
                category="University", competitiveness="Medium",
            ))

    def add_corporate_research(self):
        self.opportunities.extend([
            ResearchOpportunity(
                name="IBM Research Internship",
                organization="IBM",
                research_area="AI, Quantum Computing, Cloud, Cybersecurity",
                location="Multiple US locations",
                compensation_type="Paid", stipend_amount=9000,
                duration="Summer 12 weeks", deadline="February 15, 2026",
                gpa_min=3.3, gpa_preferred=3.7,
                eligible_years=["Junior", "Senior"],
                majors=["Computer Science", "Computer Engineering", "Electrical Engineering"],
                description="Work with IBM Research scientists on cutting-edge problems",
                application_url="https://www.ibm.com/employment/",
                application_tips="Extremely competitive, strong CS fundamentals required",
                housing_provided=False, travel_covered=False,
                category="Corporate", competitiveness="Very High",
                skills_match=["Programming", "Research"],
            ),
            ResearchOpportunity(
                name="Amgen Scholars Program",
                organization="Amgen Foundation",
                research_area="Biotechnology, Biomedical, Pharmacology",
                location="Caltech, Harvard, Stanford, Columbia, UCSF, others",
                compensation_type="Stipend", stipend_amount=4500,
                duration="Summer 8-10 weeks", deadline="February 1, 2026",
                gpa_min=3.2, gpa_preferred=3.6,
                eligible_years=["Sophomore", "Junior"],
                majors=["Biology", "Biochemistry", "Chemistry", "Bioengineering", "Pre-Med"],
                description="Biotechnology research at top universities, funded by Amgen",
                application_url="https://amgenscholars.com/",
                application_tips="Highly competitive; strong interest in biotech and bench research",
                housing_provided=True, travel_covered=True,
                category="Corporate", competitiveness="Very High",
                skills_match=["Research"],
            ),
            ResearchOpportunity(
                name="HHMI Janelia Undergraduate Scholars",
                organization="Howard Hughes Medical Institute",
                research_area="Neuroscience, Imaging, Computational Biology",
                location="Janelia Research Campus, Ashburn VA",
                compensation_type="Stipend", stipend_amount=7500,
                duration="Summer 10 weeks", deadline="February 15, 2026",
                gpa_min=3.3, gpa_preferred=3.6,
                eligible_years=["Sophomore", "Junior"],
                majors=["Biology", "Neuroscience", "Physics", "Computer Science", "Engineering"],
                description="Research at HHMI's flagship neuroscience institute",
                application_url="https://www.janelia.org/you-janelia/undergraduate-scholars",
                application_tips="Interdisciplinary projects favored; show quantitative/computational skills",
                housing_provided=True, travel_covered=True,
                category="Corporate", competitiveness="Very High",
                skills_match=["Programming", "Research"],
            ),
        ])

    def add_tech_company_research(self):
        self.opportunities.extend([
            ResearchOpportunity(
                name="Google Research Internship",
                organization="Google",
                research_area="Machine Learning, NLP, Computer Vision, Systems",
                location="Mountain View, NYC, Seattle",
                compensation_type="Paid", stipend_amount=10000,
                duration="Summer 12 weeks", deadline="January 15, 2026",
                gpa_min=3.5, gpa_preferred=3.8,
                eligible_years=["Junior", "Senior"],
                majors=["Computer Science", "Computer Engineering"],
                description="Work alongside Google researchers on publishable research",
                application_url="https://research.google/careers/",
                application_tips="PhD-track students preferred, publications/research experience valued",
                housing_provided=False, travel_covered=False,
                category="Corporate", competitiveness="Very High",
                skills_match=["Programming", "Research"],
            ),
            ResearchOpportunity(
                name="Microsoft Research Internship",
                organization="Microsoft",
                research_area="AI, Programming Languages, HCI, Security, Theory",
                location="Redmond WA, Cambridge MA, NYC",
                compensation_type="Paid", stipend_amount=10000,
                duration="Summer 12 weeks", deadline="January 31, 2026",
                gpa_min=3.5, gpa_preferred=3.8,
                eligible_years=["Junior", "Senior"],
                majors=["Computer Science", "Computer Engineering"],
                description="Research internship at Microsoft Research labs",
                application_url="https://www.microsoft.com/en-us/research/academic-program/",
                application_tips="Top-tier program, research experience and publications highly valued",
                housing_provided=False, travel_covered=False,
                category="Corporate", competitiveness="Very High",
                skills_match=["Programming", "Research"],
            ),
            ResearchOpportunity(
                name="Meta Research Internship",
                organization="Meta",
                research_area="AI, AR/VR, Computer Vision, Systems",
                location="Menlo Park CA, Seattle, NYC",
                compensation_type="Paid", stipend_amount=11000,
                duration="Summer 12-16 weeks", deadline="Rolling (apply by January)",
                gpa_min=3.5, gpa_preferred=3.8,
                eligible_years=["Junior", "Senior"],
                majors=["Computer Science", "Computer Engineering", "Electrical Engineering"],
                description="Research internships across FAIR and Reality Labs",
                application_url="https://www.metacareers.com/careers/research-scientist-internships/",
                application_tips="Tailor application to specific Meta research org",
                housing_provided=False, travel_covered=False,
                category="Corporate", competitiveness="Very High",
                skills_match=["Programming", "Research"],
            ),
            ResearchOpportunity(
                name="NVIDIA Research Internship",
                organization="NVIDIA",
                research_area="GPU Computing, Deep Learning, Graphics, Robotics",
                location="Santa Clara CA, Redmond WA, others",
                compensation_type="Paid", stipend_amount=10500,
                duration="Summer 12 weeks", deadline="February 1, 2026",
                gpa_min=3.4, gpa_preferred=3.7,
                eligible_years=["Junior", "Senior"],
                majors=["Computer Science", "Computer Engineering", "Electrical Engineering"],
                description="Research at NVIDIA on the future of computing and AI",
                application_url="https://www.nvidia.com/en-us/about-nvidia/careers/",
                application_tips="CUDA / parallel programming experience valued; ML coursework expected",
                housing_provided=False, travel_covered=False,
                category="Corporate", competitiveness="Very High",
                skills_match=["Programming", "Research"],
            ),
        ])

    def add_international_programs(self):
        self.opportunities.extend([
            ResearchOpportunity(
                name="DAAD RISE (Research Internships in Science and Engineering)",
                organization="DAAD (German Academic Exchange Service)",
                research_area="STEM",
                location="Germany (host research labs)",
                compensation_type="Stipend", stipend_amount=2800,
                duration="Summer 10-12 weeks", deadline="December 15, 2025",
                gpa_min=3.0, gpa_preferred=3.4,
                eligible_years=["Sophomore", "Junior", "Senior"],
                majors=["Engineering", "Computer Science", "Biology", "Chemistry", "Physics", "Mathematics"],
                description="Research with German universities/labs; living + travel stipend",
                application_url="https://www.daad.de/rise/en/",
                application_tips="Apply early; project-based matching with German faculty",
                housing_provided=False, travel_covered=True,
                category="International", competitiveness="Medium",
                skills_match=["Research"],
            ),
            ResearchOpportunity(
                name="CERN Summer Student Programme",
                organization="CERN",
                research_area="Particle Physics, Computing, Engineering",
                location="Geneva, Switzerland",
                compensation_type="Stipend", stipend_amount=5500,
                duration="Summer 8-13 weeks", deadline="January 26, 2026",
                gpa_min=3.3, gpa_preferred=3.6,
                eligible_years=["Junior", "Senior"],
                majors=["Physics", "Computer Science", "Mathematics", "Engineering"],
                description="Work at the world's largest particle physics lab",
                application_url="https://careers.cern/summer",
                application_tips="Open to US students through US-CERN program; strong physics background",
                housing_provided=True, travel_covered=True,
                category="International", competitiveness="Very High",
                skills_match=["Programming", "Research"],
            ),
            ResearchOpportunity(
                name="Mitacs Globalink Research Internship",
                organization="Mitacs (Canada)",
                research_area="STEM, Social Sciences, Humanities",
                location="Canadian universities",
                compensation_type="Stipend + Travel", stipend_amount=4500,
                duration="Summer 12 weeks", deadline="September 18, 2025 (annual)",
                gpa_min=3.0, gpa_preferred=3.5,
                eligible_years=["Sophomore", "Junior"],
                majors=["All majors"],
                description="Faculty-mentored research at Canadian universities",
                application_url="https://www.mitacs.ca/en/programs/globalink/globalink-research-internship",
                application_tips="Available to US, international students; pick projects matching skills",
                housing_provided=True, travel_covered=True,
                category="International", competitiveness="Medium",
                skills_match=["Research"],
            ),
        ])

    def add_research_opportunity(self, opportunity: ResearchOpportunity):
        self.opportunities.append(opportunity)
