from __future__ import annotations

import csv
from html import escape
from pathlib import Path

from modules.m7_dvp.evidence import read_plan, solve_and_record
from modules.m9_results.assess import assess_run, balance_text, peak_text, plasticity_text
from modules.m8_cae_prep.deck_builder import PUBLISHED_LABEL
from modules.m9_results.thickness import finer_text, refresh
from schemas.pipeline import M9WorstValue
from .common import folder, read, save_report


def generate(run, settings, solve=False):
    plan, _ = read_plan(run)
    if solve:
        for activity in plan['cae_load_cases']:
            print('Solving ' + activity['dvp_id'], flush=True)
            solve_and_record(run, activity['dvp_id'], allow_exploratory=True, timeout_s=3600, fast=True)
    assessment = assess_run(run)
    worst = refresh(run)
    target = folder(run, 'M9')
    target.mkdir(parents=True, exist_ok=True)
    cases = [case.model_dump(mode='json') for case in assessment.cases]
    by_id = {case['dvp_id']: case for case in cases}
    rows = []
    for req, activities in plan.get('rtm_links', {}).items():
        linked = [by_id.get(activity) for activity in activities]
        relevant = [case for case in linked if case]
        failure = any(case['model_currency'] == 'CURRENT' and case['acceptance_outcome'] == 'FAIL' for case in relevant)
        closed = bool(linked) and all(case and case['model_currency'] == 'CURRENT' and
                    case['acceptance_outcome'] == 'PASS' and not case['screening_only'] and
                    case['engineering_validity'] == 'RELEASE_VALIDATED' for case in linked)
        rows.append({'requirement': req, 'activities': ', '.join(activities),
                     'status': 'FAIL' if failure else 'CAE_PASS_REVIEW_REQUIRED' if closed else 'OPEN',
                     'note': 'CAE evidence does not replace physical, system or engineer verification.'})
    with (target / 'rtm_m9.csv').open('w', newline='', encoding='utf-8-sig') as stream:
        writer = csv.DictWriter(stream, fieldnames=['requirement', 'activities', 'status', 'note'])
        writer.writeheader()
        writer.writerows(rows)
    hotspots = []
    raw_inputs = []
    # Only locate hotspots when the actual solver output and its element connectivity exist.
    for case in cases:
        record = read(run / 'verification_evidence' / (str(case.get('evidence_id')) + '.json'), {})
        candidates = [(run / str(p)).resolve() for p in record.get('output_files', [])
                      if str(p).endswith('.dat') and (run / str(p)).is_file()
                      and (run / str(p)).resolve().is_relative_to(run.resolve())]
        if not candidates:
            hotspots.append({'activity': case['dvp_id'], 'status': 'NOT_AVAILABLE',
                             'reason': 'Raw element stress output is not included in this saved run.'})
        else:
            raw_inputs.append(candidates[0])
            hotspot=stress_hotspot(candidates[0], case['dvp_id'])
            if hotspot.get('peak'):
                hotspot.update(locate_element(run,hotspot['peak']['element']))
            hotspots.append(hotspot)
    table = ''.join('<tr>' + ''.join('<td>' + escape(str(case[key])) + '</td>' for key in
                    ('dvp_id', 'solver_status', 'model_currency', 'acceptance_outcome', 'engineering_validity')) + '</tr>'
                    for case in cases)
    (target / 'cae_report.html').write_text('<!doctype html><meta charset="utf-8"><title>M9 CAE report</title>'
        '<style>body{font:15px system-ui;margin:40px}td,th{padding:10px;border:1px solid #ccc}table{border-collapse:collapse}</style>'
        '<h1>M9 CAE assessment — ' + escape(run.name) + '</h1><p>Numerical acceptance and engineering validity are separate. '
        'Screening and missing evidence cannot close a requirement.</p><table><tr><th>Case</th><th>Solver</th><th>Currency</th>'
        '<th>Acceptance</th><th>Validity</th></tr>' + table + '</table>' + _extra_html(assessment, worst) + '<h2>Hotspots</h2><pre>' +
        escape('\n'.join(str(item) for item in hotspots)) + '</pre>', encoding='utf-8')
    open_items = [case['dvp_id'] + ': ' + case['acceptance_outcome'] + ', ' + case['engineering_validity']
                  for case in cases if case['acceptance_outcome'] != 'PASS' or case['model_currency'] != 'CURRENT'
                  or case['screening_only'] or case['engineering_validity'] != 'RELEASE_VALIDATED']
    open_items += [case.dvp_id + ': force balance not checked. ' + case.force_balance.reason
                   for case in assessment.cases if case.force_balance and case.force_balance.status == 'NOT_CHECKED']
    open_items += ['Worst thickness, ' + item['dvp_id'] + ' ' + item['metric'] + ': ' + item['status']
                   for item in worst.get('criteria', []) if item['status'] != 'PASS']
    complete = bool(cases) and all(c['solver_status']=='COMPLETED' and c['model_currency']=='CURRENT' for c in cases)
    return save_report(run, 'M9', settings, {'status': 'REVIEW_REQUIRED', 'review_ready': complete,
        'release_ready': not open_items and bool(cases),
        'review_scope': 'Approval records review of the assessment, including failed or screening cases. It does not approve the design or close physical/system verification.',
        'open_items': open_items, 'cases': cases, 'summary': assessment.summary, 'rtm': rows, 'hotspots': hotspots,
        'mesh_check': assessment.mesh_check.model_dump(mode='json') if assessment.mesh_check else None,
        'worst_thickness': worst},
        [target / 'cae_report.html', target / 'rtm_m9.csv', run / 'm9_results/m9_report.json'],raw_inputs)


def _rows(titles, rows):
    def line(tag, values):
        return '<tr>' + ''.join(f'<{tag}>{escape(str(value))}</{tag}>' for value in values) + '</tr>'
    return '<table>' + line('th', titles) + ''.join(line('td', row) for row in rows) + '</table>'


def _extra_html(assessment, worst):
    """Force balance, highest stress, worst thickness and mesh check for the saved page."""
    solved = [case for case in assessment.cases if case.force_balance]
    html = '<h2>Force balance</h2>'
    html += _rows(('Case', 'Result'), [(case.dvp_id, balance_text(case.force_balance)) for case in solved]) if solved \
        else '<p>No completed case to check.</p>'
    peaks = [case for case in solved if case.peak_stress]
    if peaks:
        html += '<h2>Highest stress</h2><p>For information. No limit judges these two values.</p>' + _rows(
            ('Case', 'Highest stress', 'Note'),
            [(case.dvp_id, peak_text(case.peak_stress), case.peak_stress.reason) for case in peaks])
    if published := [case for case in assessment.cases if case.material_status]:
        html += '<h2>Steel yielding</h2><p>' + escape(PUBLISHED_LABEL) + '. Indicative only, never a pass.</p>'
        html += _rows(('Case', 'Share of the load reached', 'Plastic strain', 'Notes'), [
            (case.dvp_id, '' if case.load_fraction_reached is None else f'{100 * case.load_fraction_reached:.4g}%',
             plasticity_text(case), ' '.join(case.notes)) for case in published])
    html += '<h2>Worst thickness</h2>'
    if worst['status'] == 'COMPARED':
        names = [f"{part['run_id']} ({part['thickness_mm']:g} mm)" for part in worst['runs']]
        html += '<p>From ' + escape(' and '.join(names)) + '</p>'
        html += _rows(('Case', 'Value', 'Worst', 'Sheet, mm', 'Limit', 'Result', 'Finer mesh, for information', 'Note'), [
            (item['dvp_id'], item['metric'], 'no value' if item['value'] is None else f"{item['value']:.4g} {item['unit']}",
             item['thickness_mm'] or '', f"{item['operator']} {item['limit']:g} {item['unit']}",
             item['status'] + (' (screening only)' if item['screening_only'] else ''),
             finer_text(M9WorstValue.model_validate(item)) or 'not run', item['reason'])
            for item in worst['criteria']])
    else:
        html += '<p>' + escape(worst['reason']) + '</p>'
    if assessment.mesh_check:
        html += '<h2>Mesh check</h2><p>' + escape(assessment.mesh_check.message) + '</p>'
        rows = [(f'{size.size_mm:g} mm' if size.size_mm else size.file, item.dvp_id, item.metric, f'{item.normal_mesh:.4g}',
                 f'{item.other_mesh:.4g} {item.unit}', f'{item.change_percent:+.2f}%',
                  '' if item.limit is None else f"{item.operator} {item.limit:g}, {'met' if item.meets_limit else 'OUTSIDE ITS LIMIT'}")
                for size in assessment.mesh_check.sizes for item in size.changes]
        if rows:
            html += _rows(('Mesh', 'Case', 'Value', 'Normal mesh', 'This mesh', 'Change', 'Limit'), rows)
        checked = [(f'{size.size_mm:g} mm', item.dvp_id, balance_text(item.force_balance), peak_text(item.peak_stress))
                   for size in assessment.mesh_check.sizes for item in size.cases if item.force_balance.status != 'NOT_APPLICABLE']
        if checked:
            html += _rows(('Mesh', 'Case', 'Force balance', 'Highest stress'), checked)
    return html


def stress_hotspot(path: Path, activity):
    import math
    import re
    peak = None
    active = False
    for line in path.read_text(encoding='utf-8', errors='ignore').splitlines():
        if 'stresses (' in line.lower() and 'for set' in line.lower():
            active = True
            continue
        if active and line.strip():
            cols = line.split()
            if len(cols) < 8 or not re.fullmatch(r'\d+', cols[0]) or not re.fullmatch(r'\d+', cols[1]):
                active = False
                continue
            try:
                x, y, z, xy, xz, yz = [float(c.replace('D', 'E')) for c in cols[2:8]]
                vm = math.sqrt(((x-y)**2 + (y-z)**2 + (z-x)**2)/2 + 3*(xy*xy+xz*xz+yz*yz))
                if math.isfinite(vm) and (peak is None or vm > peak['von_mises_MPa']):
                    peak = {'element': int(cols[0]), 'integration_point': int(cols[1]), 'von_mises_MPa': vm}
            except ValueError:
                continue
    return {'activity': activity, 'status': 'LOCATED' if peak else 'NOT_AVAILABLE', 'peak': peak,
            'interpretation': 'Inspect the element near clamps, holes and bends. Peak stress alone does not establish a cause.'}


def locate_element(run,element_id):
    """Locate a reported integration-point hotspot from the matching mesh connectivity."""
    from .common import source
    import math
    for mesh in (run/'m8_cae').glob('*_mesh.inp'):
        section='';nodes=None
        with mesh.open(encoding='utf-8',errors='ignore') as stream:
            for line in stream:
                if line.startswith('*'):
                    section=line.upper().split(',')[0].strip()
                    continue
                if section=='*ELEMENT':
                    fields=[p.strip() for p in line.split(',') if p.strip()]
                    if fields and fields[0]==str(element_id):
                        nodes=set(map(int,fields[1:]));break
        if not nodes:continue
        positions=[];section=''
        with mesh.open(encoding='utf-8',errors='ignore') as stream:
            for line in stream:
                if line.startswith('*'):
                    section=line.upper().split(',')[0].strip();continue
                if section=='*NODE':
                    fields=[p.strip() for p in line.split(',') if p.strip()]
                    if fields and int(fields[0]) in nodes:
                        positions.append(tuple(map(float,fields[1:4])))
        if len(positions)!=len(nodes):return {'location_status':'MESH_NODE_DATA_INCOMPLETE'}
        point=tuple(sum(p[i] for p in positions)/len(positions) for i in range(3))
        _,artifact=source(run)
        nearest=min(artifact.tagged_regions,key=lambda r:math.dist(point,r.centroid_mm),default=None)
        return {'centroid_mm':point,'mesh':mesh.relative_to(run).as_posix(),
                'nearest_tag':nearest.tag if nearest else None,
                'hypothesis':'Possible hole/bend concentration or idealised clamp effect. Check the local geometry, load path and mesh refinement; this nearest-tag association is not a failure diagnosis.'}
    return {'location_status':'MATCHING_ELEMENT_NOT_FOUND'}
