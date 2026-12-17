"""One place decides what each JustData site is (shared/core/environment.py), and the
deploy workflow gives each site the settings that go with it (Jay, 2026-12-17)."""
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from justdata.shared.core import environment as env

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/deploy-cloudrun.yml"
APPS = ("/lendsight/", "/bizsight/", "/branchsight/", "/dataexplorer/")


def _site(monkeypatch, name, switch=None):
    monkeypatch.setenv("JUSTDATA_ENV", name)
    if switch is None:
        monkeypatch.delenv("EARLY_ACCESS_SITE", raising=False)
    else:
        monkeypatch.setenv("EARLY_ACCESS_SITE", switch)


def test_every_site_has_its_own_dataset(monkeypatch):
    assert len(set(env.CACHE_DATASETS.values())) == len(env.CACHE_DATASETS) == 3
    for name, dataset in {"testing": "cache_testing", "staging": "cache_staging", "production": "cache"}.items():
        _site(monkeypatch, name)
        assert env.cache_dataset() == dataset
        from justdata.apps.analytics import monitor
        from justdata.main.auth.services import tester_access
        assert monitor.dataset() == dataset and f".{dataset}." in tester_access._refusal_table()
    monkeypatch.delenv("JUSTDATA_ENV")
    assert env.cache_dataset() == "cache"


def test_account_deletion_covers_every_site():
    from justdata.main.auth.services import account_deletion
    assert set(account_deletion.CACHE_DATASETS) == set(env.CACHE_DATASETS.values())


@pytest.mark.parametrize("name,switch,expected", [
    ("testing", None, True), ("testing", "false", True), ("staging", None, False), ("staging", "false", False),
    ("staging", "true", True), ("production", None, False), ("production", "true", False), ("", "true", False)])
def test_early_access_site(monkeypatch, name, switch, expected):
    _site(monkeypatch, name, switch)
    assert env.is_early_access_site() is expected


def test_no_module_compares_the_site_name_for_itself():
    allowed = {"justdata/shared/core/environment.py",
               # these mean the testing site itself: its email outbox and test recipients
               "justdata/main/access_request/config.py"}
    found = {p.relative_to(ROOT).as_posix() for p in (ROOT / "justdata").rglob("*.py")
             if re.search(r"""JUSTDATA_ENV["']\)\s*==\s*["']testing""", p.read_text(encoding="utf-8", errors="ignore"))}
    assert found <= allowed


@pytest.fixture
def platform_app():
    from justdata.main.app import create_app
    app = create_app()
    app.config["TESTING"] = True
    return app


def _open(app, path, role, stamped=True):
    client = app.test_client()
    with client.session_transaction() as s:
        s["user_type"] = role
        s["firebase_user"] = {"uid": "t", "email": "t@example.org", "email_verified": True,
                              **({"tester_checked_at": int(time.time())} if stamped else {})}
    r = client.get(path)
    return r.status_code == 200 and 'alt="NCRC - National Community Reinvestment Coalition"' not in r.get_data(as_text=True)


def test_staging_lets_early_access_users_in_only_with_the_switch(platform_app, monkeypatch):
    _site(monkeypatch, "staging", "true")
    assert all(_open(platform_app, p, "tester") for p in APPS)
    assert not any(_open(platform_app, p, "tester") for p in ("/mergermeter/", "/branchmapper/", "/admin/users"))
    assert not _open(platform_app, "/lendsight/", "tester", stamped=False)   # never checked against the list
    assert not _open(platform_app, "/lendsight/", "public_registered")
    _site(monkeypatch, "staging")
    assert not any(_open(platform_app, p, "tester") for p in APPS)
    _site(monkeypatch, "production", "true")
    assert not any(_open(platform_app, p, "tester") for p in APPS)


# ------------------------------------------------------------------ the deploy workflow

def _deploy(branch, tmp_path):
    """Run the workflow's own shell for a branch with a stand-in gcloud; return its flags."""
    yaml = pytest.importorskip("yaml")
    bash = shutil.which("bash")
    if not bash or "system32" in bash.lower():
        pytest.skip("needs bash")
    steps = [s for s in yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["deploy"]["steps"] if "run" in s]
    pick = [s["run"] for s in steps if "DEPLOY_SERVICE_NAME=justdata" in s["run"] or "OPTIONAL_SECRETS=" in s["run"]
            or "gcloud run deploy" in s["run"]]
    assert len(pick) == 3
    values = {}
    out = ""
    env_file = tmp_path / "github_env"
    for script in pick:
        script = script.replace("${{ github.ref }}", f"refs/heads/{branch}")
        script = re.sub(r"\$\{\{ env\.(\w+) \}\}", lambda m: values.get(m.group(1), ""), script)
        script = re.sub(r"\$\{\{[^}]*\}\}", "x", script)
        exports = "".join(f"export {k}='{v}'\n" for k, v in values.items())
        stub = ('gcloud() { if [ "$2" = deploy ]; then for a in "$@"; do printf "ARG:%s\\n" "$a"; done; fi; return 0; }\n'
                f"GITHUB_ENV='{env_file.as_posix()}'\nGITHUB_STEP_SUMMARY=/dev/null\n")
        r = subprocess.run([bash, "-c", "set -e\n" + exports + stub + script], capture_output=True, text=True,
                           encoding="utf-8")
        if r.returncode:
            raise RuntimeError(r.stdout + r.stderr)
        out = r.stdout
        if env_file.exists():
            values.update(re.findall(r"^([A-Z_]+)=(.*)$", env_file.read_text(encoding="utf-8"), re.M))
    args = re.findall(r"^ARG:(.*)$", out, re.M)
    plain, secrets = {}, {}
    for flag, value in zip(args, args[1:]):
        if flag in ("--set-env-vars", "--update-secrets"):
            pairs = [value[3:]] if value.startswith("^;^") else value.split(",")
            for k, v in (p.split("=", 1) for p in pairs):
                target = plain if flag == "--set-env-vars" else secrets
                assert k not in target, f"{k} is set twice, which gcloud refuses"
                target[k] = v
    return args, plain, secrets


def _last(args, flag):
    return args[len(args) - 1 - args[::-1].index(flag) + 1]


def test_staging_deploy_gets_the_early_access_settings(tmp_path):
    args, plain, secrets = _deploy("staging", tmp_path)
    assert args[2] == "justdata-test" and plain["JUSTDATA_ENV"] == "staging"
    assert plain["EARLY_ACCESS_SITE"] == "true" and plain["GUNICORN_THREADS"] == "16"
    assert (_last(args, "--memory"), _last(args, "--concurrency"), _last(args, "--timeout")) == ("4Gi", "8", "1920")
    assert "--no-cpu-throttling" in args and "--session-affinity" in args
    assert {"HUBSPOT_ACCESS_TOKEN", "GRAPH_PRIVATE_KEY", "SUPPORT_CHANNEL_EMAIL"} <= set(secrets)
    assert secrets["SECRET_KEY"] == "flask-secret-key-staging:latest"
    assert {"SLACK_BOT_TOKEN", "SLACK_SIGNING_SECRET"} <= set(secrets) and "--remove-secrets" not in args


def test_the_request_form_is_fully_set_up_on_staging_with_real_keys(tmp_path, monkeypatch):
    """Cloudflare's practice keys would let only the test addresses get the confirmation email."""
    from justdata.main.access_request import config
    _, plain, secrets = _deploy("staging", tmp_path)
    assert secrets["TURNSTILE_SECRET_KEY"] == "turnstile-secret-key:latest"
    assert "ACCESS_REQUEST_TEST_RECIPIENTS" not in plain
    assert plain["ACCESS_REQUEST_BASE_URL"] + "/" == env.SITE_URLS["staging"]
    for key in ("JUSTDATA_ENV", "ACCESS_REQUEST_ENABLED", "ACCESS_REQUEST_BASE_URL", "TURNSTILE_SITE_KEY"):
        monkeypatch.setenv(key, plain[key])
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "0x4-not-the-real-one")
    assert config.switched_on() and not config.deployed_test_mode() and env.access_grants_admit()
    assert not any("TURNSTILE" in m or "BASE_URL" in m or "JUSTDATA_ENV" in m for m in config._missing())


@pytest.mark.parametrize("bq, code", [
    ("return 0", 0),
    ('case "$*" in *usage_log*) echo "Not found: Table"; return 1;; esac', 1),
    ('echo "Access Denied"; return 1', 1),
])
def test_staging_storage_check_needs_every_table(bq, code):
    yaml = pytest.importorskip("yaml")
    bash = shutil.which("bash")
    if not bash or "system32" in bash.lower():
        pytest.skip("needs bash")
    steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["deploy"]["steps"]
    script = next(s["run"] for s in steps if s.get("name") == "Check staging's storage exists")
    script = script.replace("${{ env.PROJECT_ID }}", "p")
    r = subprocess.run([bash, "-c", f"set -e\nbq() {{ {bq}; }}\n{script}"], capture_output=True, text=True)
    assert r.returncode == code, r.stdout + r.stderr


def test_the_storage_check_covers_every_table_the_setup_script_creates():
    made = re.findall(r"CREATE TABLE IF NOT EXISTS `justdata-ncrc\.cache_staging\.(\w+)`",
                      (ROOT / "scripts/migration/36_create_cache_staging.sql").read_text(encoding="utf-8"))
    assert len(made) == 5 and f"for TABLE in {' '.join(made)}; do" in WORKFLOW.read_text(encoding="utf-8")


def test_lender_analytics_reads_its_own_site(monkeypatch):
    """Only justdata.org's pages read justdata.org's usage rows."""
    for path in ("justdata/apps/analytics/bq/queries/lenders.py",
                 "justdata/apps/analytics/sql_templates/lender_reports.sql",
                 "justdata/shared/analysis/ai_provider.py"):
        assert "justdata-ncrc.cache.usage_log" not in (ROOT / path).read_text(encoding="utf-8"), path


def test_staging_deploy_stops_without_its_storage():
    yaml = pytest.importorskip("yaml")
    steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["deploy"]["steps"]
    names = [s.get("name") for s in steps]
    check = steps[names.index("Check staging's storage exists")]
    assert check["if"] == "github.ref == 'refs/heads/staging'" and "cache_staging" in check["run"]
    assert names.index("Check staging's storage exists") < names.index("Deploy to Cloud Run")


def test_no_other_branch_can_deploy(tmp_path):
    with pytest.raises(RuntimeError, match="Only main, staging and testing deploy"):
        _deploy("feature/anything", tmp_path)


def test_only_justdata_org_writes_the_daily_summary(platform_app, monkeypatch):
    from justdata.shared.services import analytics_aggregator
    runs = []
    monkeypatch.setattr(analytics_aggregator, "check_and_trigger_aggregation", lambda: runs.append(1))
    for name in ("testing", "staging", "stagging", ""):
        _site(monkeypatch, name, "true")
        platform_app.test_client().get("/about")
    assert runs == []
    _site(monkeypatch, "production")
    platform_app.test_client().get("/about")
    assert runs == [1]


def test_testing_deploy_keeps_its_settings(tmp_path):
    args, plain, secrets = _deploy("testing", tmp_path)
    assert args[2] == "justdata-testing" and plain["ACCESS_REQUEST_ENABLED"] == "true"
    assert (_last(args, "--memory"), _last(args, "--concurrency")) == ("4Gi", "8")
    assert {"HUBSPOT_ACCESS_TOKEN", "SLACK_BOT_TOKEN", "SLACK_SIGNING_SECRET", "GRAPH_TENANT_ID", "GRAPH_CLIENT_ID",
            "GRAPH_CERT_THUMBPRINT", "GRAPH_PRIVATE_KEY", "SUPPORT_CHANNEL_EMAIL", "SUPPORT_FALLBACK_EMAIL"} <= set(secrets)


def test_production_deploy_is_unchanged(tmp_path):
    args, plain, secrets = _deploy("main", tmp_path)
    assert args[2] == "justdata" and (_last(args, "--memory"), _last(args, "--timeout")) == ("2Gi", "3600")
    assert "EARLY_ACCESS_SITE" not in plain and "--no-cpu-throttling" not in args
    assert not {"HUBSPOT_ACCESS_TOKEN", "SLACK_BOT_TOKEN", "GRAPH_PRIVATE_KEY"} & set(secrets)
