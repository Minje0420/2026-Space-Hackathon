"""Report integrity: scope, undefined ratios, fixed references and partial status."""
from pathlib import Path
from contextlib import contextmanager
from unittest.mock import patch
import csv
import hashlib
import json
import sys
import unittest
import shutil
import uuid

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import proposal_report as report


@contextmanager
def temporary_report_dir():
    # Normal inherited permissions: tempfile's mode0700 is unusable in the
    # managed Windows workspace. Resolve before recursive cleanup.
    parent=(ROOT/'tests'/'report_test_runs').resolve();parent.mkdir(exist_ok=True)
    folder=(parent/uuid.uuid4().hex).resolve();folder.mkdir()
    try:yield folder
    finally:
        if not folder.is_relative_to(parent):raise RuntimeError('Unsafe test cleanup')
        shutil.rmtree(folder)


def analysis(count,days=10):
    fraction={'count':0,'denominator':int(days),'percent':0.,'fraction':0.}
    return {'period':{'normalization_days':days},
            'aggregate':{'p_count_total':count,'p_mean_per_day':count/days,
                         'site_count':1,'p_days_at_least_one':fraction,'p_days_at_least_two':fraction},
            'per_site':[{'facility_id':'N8_daejeon','p_count':count,'p_per_day':count/days,
                         'p_days_at_least_one':fraction,'p_days_at_least_two':fraction}]}


class ProposalReportTests(unittest.TestCase):
    def test_best_denominator_differs_from_fixed_annual_reference(self):
        stats={}
        counts={'inc40':(30,6),'sso_three_1030':(10,8),'sso_one_1030':(20,2),
                'sso_one_1200':(15,4),'sso_one_1330':(12,3)}
        for arch,(annual,monthly) in counts.items():
            stats['baseline__'+arch]={report.BASE+'__year':analysis(annual),
                                      report.BASE+'__m_01':analysis(monthly)}
        rows=report.comparison_matrix(stats,['year','m_01'],[],[report.BASE])
        row=next(x for x in rows if x['site_set']==report.BASE and x['period']=='m_01')
        self.assertEqual('sso_three_1030',row['best_sso_id'])
        self.assertEqual('sso_one_1030',row['annual_winning_fixed_sso_id'])
        self.assertEqual(.75,row['ratio_40_over_best_sso'])
        self.assertEqual(3.,row['ratio_40_over_annual_fixed_sso'])
        self.assertEqual(8,row['sso_three_1030_count'])

    def test_zero_denominator_is_null_and_tie_is_lexicographic(self):
        stats={'baseline__'+arch:{report.BASE+'__year':analysis(0)} for arch in ['inc40',*report.SSO]}
        row=report.comparison_matrix(stats,['year'],[],[report.BASE])[0]
        self.assertIsNone(row['ratio_40_over_best_sso'])
        self.assertEqual(min(report.SSO),row['best_sso_id'])
        self.assertEqual('completed',row['status'])

    def test_quality_keeps_only_ids_in_requested_sets(self):
        with temporary_report_dir() as folder:
            path=Path(folder)/'quality.csv'
            with path.open('w',newline='',encoding='utf-8') as stream:
                writer=csv.DictWriter(stream,fieldnames=['window_id','satellite_id','facility_id','dwell_s'])
                writer.writeheader()
                writer.writerows({'window_id':str(i),'satellite_id':'s','facility_id':fid,'dwell_s':50+i}
                                 for i,fid in enumerate(['base-1','N8_daejeon','shift-1']))
            result=report.quality_summary(path,{report.BASE:{'base-1'},report.N8:{'N8_daejeon'}})
            self.assertEqual(1,result['site_sets'][report.BASE]['satellite_access_count'])
            self.assertEqual(1,result['site_sets'][report.N8]['satellite_access_count'])

    def test_force_adapter_uses_only_primary_full_force_cases(self):
        reference={'season':'2025-06-21','statistics':{'K20':analysis(30)}}
        primary={'case_id':'2025-06-21_full_A0.25_F150','season':'2025-06-21',
                 'kind':'full','area_m2':.25,'flux_sfu':150,'statistics':{'K20':analysis(32)}}
        other=dict(primary,case_id='other_area',area_m2=.5)
        nodrag=dict(primary,case_id='nodrag',kind='nodrag')
        rows=report._force_rows({'cases':[other,nodrag,primary],'paired_J2_references':[reference]})
        self.assertEqual(1,len(rows))
        self.assertEqual(primary['case_id'],rows[0]['run_id'])
        self.assertEqual('J2_reference_2025-06-21',rows[0]['reference_run_id'])
        self.assertEqual(30,rows[0]['j2_count'])
        self.assertEqual(32,rows[0]['full_count'])

    def test_independent_adapter_does_not_hide_mismatches(self):
        comparison={'reference_count':3,'independent_count':2,'maximum_boundary_difference_s':.2,
                    'matched_pairs':2,'status':'failed','tolerance_s':1.,
                    'mismatches':[{'reason':'count_mismatch'}]}
        rows=report._independent_rows({'seasons':[{'comparison':comparison}]})
        self.assertEqual(1,len(rows))
        self.assertEqual('failed',rows[0]['status'])
        self.assertEqual(1,len(rows[0]['mismatches']))

    def test_cloud_traceability_keeps_year_and_ninety_day_scopes_distinct(self):
        def result(start,days):
            return {'metadata':{'start_s':start,'end_s':start+days*86400.,'normalization_days':days},
                    'aggregate_summaries':[{'model':'independent_opportunity','clear_probability_assumption':.3}]}
        summary={'architectures':{'baseline__inc40':{
            report.BASE+'__year':result(0.,365),
            report.BASE+'__q_2025-06-21':result(171*86400.,90)}}}
        rows=report._cloud_rows(summary)
        self.assertEqual(2,len(rows))
        quarter=next(r for r in rows if r['source_context']['period'].startswith('q_'))
        self.assertEqual(90,quarter['source_context']['normalization_days'])
        self.assertTrue(quarter['source_context']['start_utc'].startswith('2025-06-21'))
        self.assertEqual('baseline__inc40',quarter['source_context']['run_id'])
        self.assertIn('q_2025-06-21',quarter['source_scope'])

    def test_missing_stages_stay_partial_and_all_comparison_rows_exist(self):
        with temporary_report_dir() as folder:
            root=Path(folder);(root/'control').mkdir();(root/'research_sites').mkdir()
            definitions={'seasonal_start_utc':['2025-03-21T00:00:00Z','2025-06-21T00:00:00Z',
                                              '2025-09-21T00:00:00Z','2025-12-21T00:00:00Z']}
            dp=root/'control/DEFINITIONS.json';dp.write_text(json.dumps(definitions),encoding='utf-8')
            plan={'definitions_sha256':hashlib.sha256(dp.read_bytes()).hexdigest(),
                  'cases':[],'site_sets':{report.BASE:['base-1'],report.N8:['N8_daejeon']}}
            (root/'control/RUN_PLAN.json').write_text(json.dumps(plan),encoding='utf-8')
            (root/'research_sites/N8_sites.json').write_text(json.dumps({'sites':[{'facility_id':'N8_daejeon'}]}),encoding='utf-8')
            with patch.object(report,'_figures',return_value=([],[],None)):
                result=report.build_report(root)
            self.assertEqual('partial',result['status'])
            matrix=json.loads((root/'COMPARISONS.json').read_text(encoding='utf-8'))
            self.assertEqual(51,len(matrix['rows']))
            self.assertTrue(all(row['status']=='not_run' for row in matrix['rows']))
            text=(root/'REPORT_KO.md').read_text(encoding='utf-8')
            self.assertIn('부분 결과',text)
            self.assertFalse(any(x.lstrip().startswith('|') for x in text.splitlines()))


if __name__=='__main__':unittest.main()
