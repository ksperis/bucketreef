import copy
import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gitlab_api import evidence_job_names, expected_names, successful_jobs, latest_baseline
from plan import ROOT, PUBLIC, select
from render_gitlab import ceph_matrix_releases, render
from secret_report import AWS_FIXTURES, FIXTURE_LOCATIONS, finding_metadata, summarize
from ceph_result import verify


def test_public_workflow_covers_all_jobs_and_no_privileged_event():
    config = yaml.safe_load((ROOT / '.github/workflows/pr.yml').read_text())
    events = config.get('on', config.get(True))
    assert set(events) == {'pull_request', 'merge_group'}
    assert 'paths' not in events['pull_request']
    assert set(PUBLIC) <= set(config['jobs'])
    assert config['jobs']['required']['if'] == '${{ always() }}'
    assert set(config['jobs']['required']['needs']) == {'plan', *PUBLIC}
    assert config['permissions'] == {'contents': 'read'}


def test_public_validation_uses_full_history_and_runtimes_only_when_needed():
    config = yaml.safe_load((ROOT / '.github/workflows/validate-task.yml').read_text())
    steps = config['jobs']['validate']['steps']
    checkout = next(step for step in steps if str(step.get('uses', '')).startswith('actions/checkout@'))
    setup_python = next(step for step in steps if str(step.get('uses', '')).startswith('actions/setup-python@'))
    setup_node = next(step for step in steps if str(step.get('uses', '')).startswith('actions/setup-node@'))
    assert checkout['with']['fetch-depth'] == '${{ contains(fromJSON(\'["ci-contract","secret-scan","docs-build"]\'), inputs.task) && \'0\' || \'1\' }}'
    assert 'backend-tests' in setup_python['if']
    assert 'frontend-quality' in setup_node['if']
    assert 'frontend-audit' in setup_node['if']
    events = config.get('on', config.get(True))
    assert events['workflow_call']['inputs']['shard']['default'] == ''
    assert events['workflow_call']['inputs']['artifact_suffix']['default'] == ''
    secret_resolver = next(step for step in steps if step.get('name') == 'Resolve secret-scan revision')
    revision_check = next(step for step in steps if step.get('name') == 'Verify tested revision')
    assert secret_resolver['if'] == "${{ inputs.task == 'secret-scan' }}"
    assert revision_check['if'] == "${{ inputs.task != 'secret-scan' }}"


@pytest.mark.parametrize('paths', [['README.md'], ['ops/cron/run-internal-job.sh'], ['backend/app/main.py'], ['ops/release/prepare.py'], None])
def test_selected_graph_has_no_dangling_or_optional_needs(paths):
    plan = {**select('integration', paths), 'sha': 'a'*40, 'parent_id': 10}
    config = render(plan)
    assert set(plan['jobs']) <= set(config)
    for name, job in config.items():
        if name.startswith('.') or not isinstance(job, dict) or 'stage' not in job:
            continue
        for need in job.get('needs', []):
            assert need['job'] in config
            assert not need.get('optional')
            assert isinstance(need.get('artifacts'), bool)
        assert job.get('allow_failure', False) is False
    assert config['ceph-functional-tests']['allow_failure'] is False if 'ceph-functional-tests' in config else True


def test_ceph_functional_job_is_a_self_sufficed_dind_matrix_over_postgresql():
    config = render({**select('qualify', None), 'sha': 'a' * 40, 'parent_id': 10})
    job = config['ceph-functional-tests']

    # Self-contained DinD orchestration: the job boots its own Ceph zones from
    # the pinned image and only PostgreSQL is an external service.
    assert job['image'].startswith('python:3.12-slim@sha256:')
    services = job['services']
    assert any(isinstance(item, str) and item.startswith('docker:27-dind@sha256:') for item in services)
    postgres = next(item for item in services if isinstance(item, dict))
    assert postgres['name'].startswith('postgres:16-alpine@sha256:')
    assert postgres['alias'] == 'postgres'
    assert job['variables']['POSTGRES_DB'] == 'bucketreef_ceph_functional'
    assert job['variables']['DATABASE_URL'].startswith('postgresql://')
    assert '@postgres:5432/' in job['variables']['DATABASE_URL']
    # One matrix member per qualified Ceph release, injected from the
    # compatibility file (single source of truth for the matrix).
    assert job['parallel']['matrix'] == [{'CEPH_RELEASE': ceph_matrix_releases()}]
    assert job['timeout'] == '90m'


def test_ceph_matrix_members_are_serialized_by_a_shared_resource_group():
    config = render({**select('qualify', None), 'sha': 'a' * 40, 'parent_id': 10})
    # The heavy multisite labs run one at a time: every matrix member and any
    # concurrent pipeline queues on a single project-wide resource group
    # instead of contending for the shared protected runner.
    assert config['ceph-functional-tests']['resource_group'] == 'ceph-functional-lab'


def test_ceph_evidence_names_follow_the_rendered_matrix():
    # The rendered pipeline and the evidence expansion must consume the very
    # same recorded read: render() stores the resolved manifest versions in the
    # plan, and expected_names() expands exactly those releases.
    plan = {**select('qualify', None), 'sha': 'a' * 40, 'parent_id': 10}
    config = render(plan)
    releases = ceph_matrix_releases()
    assert plan['ceph_releases'] == releases
    assert config['ceph-functional-tests']['parallel']['matrix'] == [{'CEPH_RELEASE': releases}]
    assert [name for name in expected_names(plan['jobs'], plan['ceph_releases'])
            if name.startswith('ceph-functional-tests: [')] == [f'ceph-functional-tests: [{release}]' for release in releases]


def test_manifest_version_change_moves_matrix_and_expected_evidence_together(tmp_path):
    # A version bumped in the manifest alone must move the required job names
    # and the expected evidence together; no second copy can lag behind.
    manifest = tmp_path / 'ops/ci'
    manifest.mkdir(parents=True)
    compat = yaml.safe_load((ROOT / 'ops/ci/ceph-compat.yml').read_text())
    compat['releases'][0]['version'] = 'v99.1.0'
    (manifest / 'ceph-compat.yml').write_text(yaml.safe_dump(compat))
    releases = ceph_matrix_releases(tmp_path)
    assert releases[0] == 'v99.1.0'
    names = expected_names(['ceph-functional-tests'], releases)
    assert names == [f'ceph-functional-tests: [{release}]' for release in releases]
    with pytest.raises(ValueError):
        expected_names(['ceph-functional-tests'])


def test_ceph_matrix_requires_every_release():
    releases = ceph_matrix_releases()
    names = expected_names(['ceph-functional-tests'], releases)
    jobs = [{'id': i, 'name': name, 'status': 'success', 'allow_failure': False,
             'commit': {'id': 'a' * 40}} for i, name in enumerate(names)]
    assert len(successful_jobs(jobs, names, 'a' * 40)) == len(releases)
    with pytest.raises(ValueError):
        successful_jobs(jobs[:-1], names, 'a' * 40)
    for status in ('failed', 'canceled'):
        jobs[-1]['status'] = status
        with pytest.raises(ValueError):
            successful_jobs(jobs, names, 'a' * 40)
        jobs[-1]['status'] = 'success'


def test_pipeline_plan_bootstrap_round_trips_large_plan_without_argv_payload(tmp_path):
    plan = {**select('integration', ['README.md']), 'sha': 'a' * 40, 'parent_id': 10}
    plan['reasons']['large-plan-regression'] = ['x' * 1024 for _ in range(300)]
    script = render(plan)['pipeline-plan']['script'][0]

    assert "python3 - <<'BUCKETREEF_CI_PLAN_PY'" in script
    assert 'python3 -c' not in script
    script_path = tmp_path / 'pipeline-plan.sh'
    script_path.write_text(script)
    subprocess.run(['bash', '-eu', script_path.name], cwd=tmp_path, check=True)
    assert json.loads((tmp_path / 'ci-plan.json').read_text()) == plan


def test_public_frontend_tests_are_two_fixed_shards_with_distinct_artifacts():
    config = yaml.safe_load((ROOT / '.github/workflows/pr.yml').read_text())
    job = config['jobs']['frontend-tests']
    assert job['strategy']['fail-fast'] is False
    assert job['strategy']['matrix']['include'] == [
        {'shard': '1/2', 'artifact_suffix': '-1-of-2'},
        {'shard': '2/2', 'artifact_suffix': '-2-of-2'},
    ]
    assert job['with']['shard'] == '${{ matrix.shard }}'
    assert job['with']['artifact_suffix'] == '${{ matrix.artifact_suffix }}'


def test_private_vitest_and_artifact_graph_is_explicit_and_parallel():
    integration = render({**select('integration', ['frontend/src/main.tsx']), 'sha': 'a'*40, 'parent_id': 10})
    assert integration['frontend-tests']['parallel']['matrix'] == [{'VITEST_SHARD': ['1/2', '2/2']}]
    expected_build_needs = {'pipeline-plan', 'project-naming', 'ci-contract', 'secret-scan'}
    for name in ('build-backend', 'build-frontend'):
        needs = {item['job']: item['artifacts'] for item in integration[name]['needs']}
        assert set(needs) == expected_build_needs
        assert needs['pipeline-plan'] is True
        assert all(needs[gate] is False for gate in expected_build_needs - {'pipeline-plan'})
    ready = {item['job']: item['artifacts'] for item in integration['integration-ready']['needs']}
    assert ready['build-backend'] is True and ready['build-frontend'] is True
    assert ready['frontend-tests'] is False
    assert ready['frontend-browser-e2e'] is False
    assert ready['frontend-image-vuln-scan'] is False

    qualification = render({**select('qualify', None), 'sha': 'a'*40, 'parent_id': 11})
    qualified_ready = {item['job']: item['artifacts'] for item in qualification['integration-ready']['needs']}
    assert qualified_ready['backend-image-vuln-scan'] is True
    assert qualified_ready['frontend-image-vuln-scan'] is True
    assert qualified_ready['scheduler-image-vuln-scan'] is True
    assert qualified_ready['frontend-tests'] is False

    docs = render({**select('docs', None), 'sha': 'a'*40, 'parent_id': 12})
    deploy = {item['job']: item['artifacts'] for item in docs['docs-deploy']['needs']}
    assert deploy['docs-build'] is True
    assert deploy['docs-screenshots'] is False

    release = render({**select('prepare-release', None), 'sha': 'a'*40, 'parent_id': 13})
    release_deploy = {item['job']: item['artifacts'] for item in release['docs-deploy']['needs']}
    assert release['docs-deploy']['stage'] == 'publish-demo'
    assert release_deploy['docs-build'] is True
    assert release_deploy['docs-screenshots'] is False
    assert release_deploy['finalize-release'] is False

    resume = render({**select('resume-release', None), 'sha': 'a'*40, 'parent_id': 14,
                     'recovery_version': '1.2.3', 'recovery_pipeline_id': 123})
    resume_deploy = {item['job']: item['artifacts'] for item in resume['docs-deploy']['needs']}
    assert resume['docs-deploy']['stage'] == 'publish-demo'
    assert resume_deploy['docs-build'] is True
    assert resume_deploy['docs-screenshots'] is False
    assert resume_deploy['resume-finalize-release'] is False


def test_release_branch_qualifies_and_prepares_without_public_site_deploys():
    qualify = render({**select('qualify', [], ref='release/0.4'), 'sha': 'a'*40, 'parent_id': 15})
    assert 'release-preflight' in qualify
    prepare = render({**select('prepare-release', [], ref='release/0.4'), 'sha': 'a'*40, 'parent_id': 16})
    assert 'release-ready' in prepare and 'finalize-release' in prepare
    assert 'docs-deploy' not in prepare and 'demo-deploy' not in prepare
    assert 'promote-main' not in prepare
    resume = render({**select('resume-release', [], ref='release/0.4'), 'sha': 'a'*40, 'parent_id': 17,
                     'recovery_version': '0.4.3', 'recovery_pipeline_id': 123})
    assert 'resume-finalize-release' in resume
    assert 'docs-deploy' not in resume and 'resume-demo-deploy' not in resume
    main_prepare = render({**select('prepare-release', [], ref='main'), 'sha': 'a'*40, 'parent_id': 18})
    assert 'docs-deploy' in main_prepare and 'demo-deploy' in main_prepare


def test_expected_names_expands_both_vitest_and_image_matrices():
    assert expected_names(['frontend-tests', 'backend-image-vuln-scan']) == [
        'frontend-tests: [1/2]', 'frontend-tests: [2/2]',
        'backend-image-vuln-scan: [amd64]', 'backend-image-vuln-scan: [arm64]',
    ]


def test_only_integration_validation_is_interruptible_by_default():
    integration = render({**select('integration', ['backend/app/main.py']), 'sha': 'a'*40, 'parent_id': 10})
    qualification = render({**select('qualify', None), 'sha': 'a'*40, 'parent_id': 11})
    assert integration['default']['interruptible'] is True
    assert qualification['default']['interruptible'] is False


@pytest.mark.parametrize('status', ['failed', 'canceled', 'skipped', 'manual', 'running'])
def test_private_gate_rejects_non_successful_matrix_member(status):
    names = expected_names(['backend-image-vuln-scan'])
    jobs = [{'id':i,'name':name,'status':'success','allow_failure':False,'commit':{'id':'a'*40}} for i,name in enumerate(names)]
    assert len(successful_jobs(jobs, names, 'a'*40)) == 2
    jobs[1]['status'] = status
    with pytest.raises(ValueError): successful_jobs(jobs, names, 'a'*40)
    with pytest.raises(ValueError): successful_jobs(jobs[:1], names, 'a'*40)


def test_vitest_matrix_requires_every_shard():
    names = expected_names(['frontend-tests'])
    jobs = [{'id': i, 'name': name, 'status': 'success', 'allow_failure': False,
             'commit': {'id': 'a' * 40}} for i, name in enumerate(names)]
    assert len(successful_jobs(jobs, names, 'a' * 40)) == 2
    with pytest.raises(ValueError):
        successful_jobs(jobs[:1], names, 'a' * 40)
    jobs[1]['status'] = 'failed'
    with pytest.raises(ValueError):
        successful_jobs(jobs, names, 'a' * 40)


def test_secret_findings_are_redacted_and_invalid_report_fails():
    report = {'scan':{'status':'success'},'vulnerabilities':[{'description':'SENSITIVE','raw_source_code_extract':'SECRET','location':{'file':'a.py','start_line':1},'identifiers':[{'type':'gitleaks','value':'SECRET'}]}]}
    assert 'SECRET' not in json.dumps(summarize(report))
    with pytest.raises(ValueError): summarize({})


def test_secret_finding_metadata_never_exposes_extract():
    finding = {
        'raw_source_code_extract': 'SENSITIVE-VALUE',
        'location': {'file': 'a.py', 'start_line': 4, 'commit': {'sha': '0' * 40}},
        'identifiers': [{'type': 'gitleaks_rule_id', 'value': 'Password in URL'}],
    }
    metadata = finding_metadata(finding)
    assert 'SENSITIVE-VALUE' not in json.dumps(metadata)
    assert metadata['file'] == 'a.py'
    assert metadata['line'] == 4
    assert metadata['commit_sha'] == '0' * 40
    assert metadata['extract_length'] == len('SENSITIVE-VALUE')


@pytest.mark.parametrize('path,extract', [(path, url) for path, urls in FIXTURE_LOCATIONS.items() for url in urls])
def test_only_exact_disposable_postgresql_findings_are_exempt(path, extract):
    finding = {'location': {'file': path, 'start_line': 27},
               'raw_source_code_extract': extract,
               'identifiers': [{'type': 'gitleaks_rule_id', 'value': 'Password in URL'}]}
    report = {'scan': {'status': 'success'}, 'vulnerabilities': [finding]}
    assert summarize(report) == []
    for field, replacement in (
        ('location', {'file': 'backend/app/config.py'}),
        ('raw_source_code_extract', extract + '.example.com'),
        ('raw_source_code_extract', extract.replace('bucketreef-test-password', 'unexpected-password')),
        ('raw_source_code_extract', extract + '\nadditional sensitive content'),
        ('identifiers', [{'type': 'gitleaks_rule_id', 'value': 'another-rule'}]),
        ('identifiers', []),
    ):
        modified = copy.deepcopy(report)
        modified['vulnerabilities'][0][field] = replacement
        assert len(summarize(modified)) == 1
    report['scan']['status'] = 'failure'
    with pytest.raises(ValueError): summarize(report)


@pytest.mark.parametrize('path,extract', [(path, value) for path, values in AWS_FIXTURES.items() for value in values])
def test_synthetic_aws_identifiers_require_exact_value_rule_and_file(path, extract):
    finding = {'location': {'file': path}, 'raw_source_code_extract': extract,
               'identifiers': [{'type': 'gitleaks_rule_id', 'value': 'AWS'}]}
    report = {'scan': {'status': 'success'}, 'vulnerabilities': [finding]}
    assert summarize(report) == []
    for field, value in (
        ('location', {'file': 'backend/app/config.py'}),
        ('raw_source_code_extract', extract[:-1] + 'X'),
        ('raw_source_code_extract', extract + '\nextra'),
        ('raw_source_code_extract', None),
        ('identifiers', [{'type': 'gitleaks_rule_id', 'value': 'Password in URL'}]),
        ('identifiers', [{'type': 'other', 'value': 'AWS'}]),
    ):
        changed = copy.deepcopy(report)
        changed['vulnerabilities'][0][field] = value
        assert len(summarize(changed)) == 1


@pytest.mark.parametrize('body', ['', '<skipped/>', '<failure/>', '<error/>'])
def test_ceph_core_is_required(tmp_path, body):
    path=tmp_path/'junit.xml'
    path.write_text(f'<testsuite><testcase name="test_account_bucket_object_flow">{body}</testcase></testsuite>')
    if body:
        with pytest.raises(ValueError): verify(path)
    else: verify(path)


class BaselineAPI:
    def __init__(self):
        self.parents = [
            {'id':30,'sha':'c'*40,'ref':'main','source':'push','status':'success'},
            {'id':20,'sha':'b'*40,'ref':'main','source':'web','status':'success'},
            {'id':10,'sha':'a'*40,'ref':'main','source':'push','status':'success'},
        ]

    def pages(self, path):
        if path.startswith('pipelines?'): return iter(self.parents)
        parent_id=int(path.split('/')[1])
        return iter([{'name':'run-selected','status':'success','downstream_pipeline':{'id':parent_id+1}}])

    def get(self, path):
        parent=next(item for item in self.parents if item['id']==int(path.split('/')[1])-1)
        return {**parent,'id':parent['id']+1,'source':'parent_pipeline','status':'success'}

    def jobs(self, child_id):
        sha=next(item['sha'] for item in self.parents if item['id']==child_id-1)
        # 30 is a docs-only deployment; it must never become an integration baseline.
        if child_id==31: return []
        return [{'id':child_id*10,'name':'integration-ready','status':'success','commit':{'id':sha}},
                {'id':child_id*10+1,'name':'backend-tests','status':'success','commit':{'id':sha}}]

    def artifact(self, job_id, path):
        child_id=job_id//10
        parent=next(item for item in self.parents if item['id']==child_id-1)
        return json.dumps({'schema':1,'sha':parent['sha'],'ref':'main','pipeline_id':child_id,'parent_id':parent['id'],
                           'plan':{'jobs':['backend-tests'],'profile':'integration'},'jobs':{'backend-tests':job_id+1}}).encode()


def test_baseline_uses_completed_integration_not_documentation():
    assert latest_baseline(BaselineAPI(), 'main') == 'b'*40


def test_baseline_accepts_child_jobs_without_commit_payload():
    api = BaselineAPI()
    original = api.jobs
    api.jobs = lambda child_id: [
        {**job, 'commit': None, 'pipeline': {'sha': job['commit']['id']}}
        for job in original(child_id)
    ]

    assert latest_baseline(api, 'main') == 'b' * 40


def test_historical_matrix_names_do_not_depend_on_current_expansion_rules():
    jobs = [
        {'name': 'backend-tests'},
        {'name': 'release-bundle-smoke: [amd64]'},
        {'name': 'release-bundle-smoke: [arm64]'},
        {'name': 'unrelated-job'},
    ]
    assert evidence_job_names(jobs, ['backend-tests', 'release-bundle-smoke']) == [
        'backend-tests',
        'release-bundle-smoke: [amd64]',
        'release-bundle-smoke: [arm64]',
    ]


def test_modified_or_missing_evidence_is_not_accepted():
    api=BaselineAPI()
    original=api.artifact
    api.artifact=lambda job,path: original(job,path).replace(b'"schema": 1', b'"schema": 9')
    with pytest.raises(ValueError): latest_baseline(api,'main')


def test_job_api_read_never_accepts_allow_failure_or_wrong_sha():
    job={'id':1,'name':'ceph','status':'success','allow_failure':True,'commit':{'id':'a'*40}}
    with pytest.raises(ValueError): successful_jobs([job],['ceph'],'a'*40)
    job['allow_failure']=False
    with pytest.raises(ValueError): successful_jobs([job],['ceph'],'b'*40)
    job['commit']=None
    job['pipeline']={'sha':'a'*40}
    assert successful_jobs([job],['ceph'],'a'*40) == {'ceph':1}
    with pytest.raises(ValueError): successful_jobs([job],['ceph'],'b'*40)
    job.pop('pipeline')
    with pytest.raises(ValueError): successful_jobs([job],['ceph'],'a'*40)


@pytest.mark.parametrize('status', ['canceled','failed','running'])
def test_unsuccessful_parent_never_advances_baseline(status):
    api = BaselineAPI()
    api.parents[1]['status'] = status
    assert latest_baseline(api, 'main') == 'a'*40


def test_child_pipeline_must_be_finished_before_evidence_is_used():
    api = BaselineAPI()
    original = api.get
    api.get = lambda path: {**original(path), 'status':'running'}
    assert latest_baseline(api, 'main') is None


def test_every_selected_job_explains_its_reason():
    for profile in ('pr','qualify','docs','regression','security'):
        plan = select(profile, ['ops/cron/run.sh'])
        assert set(plan['reasons']) == set(plan['jobs'])
        assert all(plan['reasons'].values())


def test_node_browser_and_all_images_are_locked():
    from toolchain import TOOLS
    lock = json.loads((ROOT/'frontend/package-lock.json').read_text())
    assert lock['packages']['node_modules/@playwright/test']['version'] == TOOLS['playwright']
    assert (ROOT/'frontend/.node-version').read_text().strip() == TOOLS['node']
    config = render({**select('qualify', []), 'sha':'a'*40, 'parent_id':1})
    for name, job in config.items():
        if not isinstance(job, dict) or 'image' not in job: continue
        value = job['image']
        image = value if isinstance(value,str) else value['name']
        if image.startswith('$'): image = config['variables'][image[1:]]
        assert '@sha256:' in image, (name,image)
    assert 'script_failure' not in json.dumps(config['default']['retry'])
    assert config['frontend-browser-e2e']['cache'][1]['key']['prefix'].startswith('trusted-npm-24.')


def test_assembled_graphs_are_acyclic_and_dependencies_never_point_to_later_stages():
    from render_gitlab import templates
    for profile in ('integration','build-images','qualify','prepare-release','resume-release','release','docs','security','regression','recover-release','secrets-history','bootstrap-release-bundles'):
        for ref in ('main', 'release/0.4') if profile in ('integration', 'qualify', 'prepare-release') else ('main',):
            plan = {**select(profile,None,ref=ref),'sha':'a'*40,'parent_id':1}
            if profile == 'resume-release':
                plan['recovery_version'] = '1.2.3'
                plan['recovery_pipeline_id'] = 123
            if profile == 'bootstrap-release-bundles':
                plan['bootstrap_version'] = '1.2.3'
            config = render(plan)
            stages = config['stages']
            def resolve(name):
                job = config[name]
                parent = resolve(job['extends']) if 'extends' in job else {}
                return {**parent, **job}
            jobs = {name:resolve(name) for name in config if name not in {'stages','variables','default','workflow'} and not name.startswith('.')}
            visited, active = set(), set()
            def visit(name):
                assert name not in active, ('cycle',name)
                if name in visited: return
                active.add(name)
                for need in jobs[name].get('needs',[]):
                    assert stages.index(jobs[need['job']]['stage']) <= stages.index(jobs[name]['stage'])
                    visit(need['job'])
                active.remove(name)
                visited.add(name)
            for name in jobs: visit(name)


def test_build_images_graph_promotes_exact_builds_without_validation_suites():
    plan = {**select('build-images', None), 'sha': 'a' * 40, 'parent_id': 21}
    config = render(plan)

    expected = {'pipeline-plan', 'build-backend', 'build-frontend', 'build-scheduler', 'promote-main'}
    rendered_jobs = {
        name for name, job in config.items()
        if isinstance(job, dict) and not name.startswith('.')
        and name not in {'workflow', 'default', 'variables'}
    }
    assert rendered_jobs == expected
    promote = config['promote-main']
    assert promote['stage'] == 'promote'
    assert promote['resource_group'] == 'internal-main-images'
    assert promote['interruptible'] is False
    assert {item['job'] for item in promote['needs']} == {
        'pipeline-plan', 'build-backend', 'build-frontend', 'build-scheduler'
    }
    assert 'integration-ready' not in {item['job'] for item in promote['needs']}
    for name in ('build-backend', 'build-frontend', 'build-scheduler'):
        assert config[name]['needs'] == [{'job': 'pipeline-plan', 'artifacts': True}]
