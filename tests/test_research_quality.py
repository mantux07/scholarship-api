import sys
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'api'))

from research_opportunity_agent import ResearchOpportunity, ResearchOpportunityAgent, _parse_deadline_rolling


class TestDate(date):
    @classmethod
    def today(cls):
        return cls(2026, 12, 26)


class TestDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 26)


def opportunity(majors):
    return ResearchOpportunity(
        name='Test', organization='Test', research_area='Test', location='Remote',
        compensation_type='Stipend', stipend_amount=1000, duration='Summer',
        deadline='January 9, 2026', gpa_min=2.5, gpa_preferred=3.0,
        eligible_years=['Junior'], majors=majors, description='Test',
        application_url='https://example.org', application_tips='',
        housing_provided=False, travel_covered=False, category='University',
        competitiveness='Medium',
    )


class ResearchQualityTests(unittest.TestCase):
    def setUp(self):
        for name, replacement in [('date', TestDate), ('datetime', TestDateTime)]:
            patcher = patch('research_opportunity_agent.' + name, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_specialization_cannot_override_major(self):
        profile = {'gpa': 3.5, 'year': 'Junior', 'major': 'Business Administration',
                   'discipline': 'Engineering'}
        self.assertFalse(opportunity(['Engineering']).matches_profile(profile))

    def test_major_matching_is_directional_and_not_substring(self):
        profile = {'gpa': 3.5, 'year': 'Junior', 'major': 'Chemical Engineering'}
        self.assertTrue(opportunity(['Engineering']).matches_profile(profile))
        self.assertFalse(opportunity(['Chemistry']).matches_profile(profile))
        self.assertFalse(opportunity(['Mechanical Engineering']).matches_profile(profile))
        self.assertFalse(opportunity(['Computer Engineering']).matches_profile(
            dict(profile, major='Engineering')))

    def test_alias_and_explicit_all_majors(self):
        profile = {'gpa': 3.5, 'year': 'Junior', 'major': 'Computer Sci'}
        self.assertTrue(opportunity(['Computer Science']).matches_profile(profile))
        self.assertTrue(opportunity(['All majors']).matches_profile(profile))
        self.assertFalse(opportunity([]).matches_profile(profile))

    def test_past_date_is_not_rolled_forward(self):
        display, days = _parse_deadline_rolling('March 1, 2026', now=datetime(2026, 7, 6))
        self.assertEqual(display, 'March 01, 2026')
        self.assertLess(days, 0)

    def test_month_only_does_not_expire_at_start_of_month(self):
        _, days = _parse_deadline_rolling('July 2026', now=datetime(2026, 7, 6))
        self.assertEqual(days, 25)

    def test_unknown_date_is_not_invented(self):
        _, days = _parse_deadline_rolling('Varies by campus', now=datetime(2026, 7, 6))
        self.assertEqual(days, 999)

    def test_agent_excludes_expired_results(self):
        agent = ResearchOpportunityAgent({'gpa': 3.8, 'year': 'Junior', 'major': 'Biology'})
        results = agent.research_opportunities()
        self.assertTrue(all(o.days_until_deadline >= 0 for o in results))
        self.assertNotIn('NSF REU in Biological Sciences', [o.name for o in results])

    def test_review_and_link_status_are_required(self):
        profile = {'gpa': 3.8, 'year': 'Junior', 'major': 'Computer Science',
                   'university': 'Purdue University'}
        with patch('research_opportunity_agent._link_statuses', return_value=({}, None)):
            self.assertEqual(ResearchOpportunityAgent(profile).research_opportunities(), [])
        opp = opportunity(['Computer Science'])
        self.assertFalse(opp.has_recent_review(date(2026, 12, 26)))
        opp.verified_on = '2026-01-01'
        self.assertFalse(opp.has_recent_review(date(2026, 12, 26)))
        opp.verified_on = '2026-12-20'
        self.assertTrue(opp.has_recent_review(date(2026, 12, 26)))

    def test_institution_restrictions(self):
        profile = {'gpa': 3.8, 'year': 'Sophomore', 'major': 'Business',
                   'university': 'Purdue University'}
        results = ResearchOpportunityAgent(profile).research_opportunities()
        self.assertNotIn('UChicago Business Research - Chicago', [o.name for o in results])
        profile['university'] = 'University of Chicago'
        results = ResearchOpportunityAgent(profile).research_opportunities()
        self.assertIn('UChicago Business Research - Chicago', [o.name for o in results])

    def test_repeated_search_uses_current_profile(self):
        agent = ResearchOpportunityAgent({'gpa': 3.8, 'year': 'Junior',
                                          'major': 'Computer Science', 'university': 'Purdue'})
        first = [o.name for o in agent.research_opportunities()]
        agent.student_profile['major'] = 'Business Administration'
        second = [o.name for o in agent.research_opportunities()]
        self.assertNotEqual(first, second)
        self.assertNotIn('Colorado College MCURE', second)


if __name__ == '__main__':
    unittest.main()
