"""Phase 4 regression: redemptions never touch inflows, REVERSED, the Flow Report, KRA R01-R16,
incentives, client data, or the verification rules and assignments."""

import re
from pathlib import Path

import pytest

import apps.clients as clients_pkg
import apps.crm as crm_pkg
import apps.incentives as incentives_pkg
import apps.performance as performance_pkg
from apps.accounts import roles
from apps.clients.models import Client
from apps.crm import flows
from apps.crm.models import BusinessTransaction, TransactionStatus
from apps.redemptions import services
from apps.redemptions.tests.exec_helpers import (
    GOOD_EXCEPTION,
    make_approved,
    rec,
    reject,
    verify,
    void,
)
from apps.verification.models import VerificationRule, VerifierAssignment

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("open_recording")]


def _run_every_action(rm_emp, kyc_client, ops_a, ops_b, ops_c):
    """Create, approve, record, verify, reject, void, close - with and without exceptions."""
    req = make_approved(rm_emp, kyc_client, ops_a)
    first = verify(ops_c, rec(ops_b, req, "30000", "UTR Q1"))
    reject(ops_c, rec(ops_b, req, "10000", "UTR Q2"))
    void(ops_b, verify(ops_c, rec(ops_b, req, "20000", "UTR Q3")))
    own = rec(ops_a, req, "5000", "UTR Q4")
    verify(ops_a, own, **GOOD_EXCEPTION)  # a recorded same-person exception
    services.close(actor=ops_a, request_id=req.pk, version=req.version, reason="Done with it")
    return first


def test_the_flow_report_payload_is_byte_identical_with_and_without_redemptions(
    kyc_client, rm_emp, ops_a, ops_b, ops_c, make_user
):
    admin = make_user(roles.ADMIN, email="admin-reg1@example.com")
    before = flows.report(admin)
    _run_every_action(rm_emp, kyc_client, ops_a, ops_b, ops_c)
    after = flows.report(admin)
    assert after == before
    assert after["outflows"]["status"] == "NOT_RECORDED" and after["outflows"]["total"] is None
    assert after["net_flow"]["status"] == "UNAVAILABLE" and after["net_flow"]["value"] is None


def test_no_business_transaction_is_created_and_reversed_keeps_its_meaning(
    kyc_client, rm_emp, ops_a, ops_b, ops_c
):
    _run_every_action(rm_emp, kyc_client, ops_a, ops_b, ops_c)
    assert BusinessTransaction.objects.count() == 0
    assert not BusinessTransaction.objects.filter(status=TransactionStatus.REVERSED).exists()
    assert TransactionStatus.REVERSED.label == "Reversed after verification"
    assert "REVERSED" not in {s for s in dir(services) if s.isupper()}


def test_the_client_row_is_unchanged_by_every_action(kyc_client, rm_emp, ops_a, ops_b, ops_c):
    fields = (
        "version",
        "kyc_status",
        "kyc_completed_on",
        "assigned_rm_id",
        "is_active",
        "updated_at",
        "pan",
        "name",
    )
    before = {f: getattr(Client.objects.get(pk=kyc_client.pk), f) for f in fields}
    _run_every_action(rm_emp, kyc_client, ops_a, ops_b, ops_c)
    after = {f: getattr(Client.objects.get(pk=kyc_client.pk), f) for f in fields}
    assert after == before


def test_the_verification_rules_and_assignments_are_untouched(
    kyc_client, rm_emp, ops_a, ops_b, ops_c
):
    rules_before = {
        r.category: (r.mode, r.version, r.updated_by_id, r.last_reason)
        for r in VerificationRule.objects.all()
    }
    _run_every_action(rm_emp, kyc_client, ops_a, ops_b, ops_c)
    rules_after = {
        r.category: (r.mode, r.version, r.updated_by_id, r.last_reason)
        for r in VerificationRule.objects.all()
    }
    assert rules_after == rules_before and VerifierAssignment.objects.count() == 0


# --- the guard: nothing in these areas may mention the redemption app, except the three approved
# --- hook imports of Phase 5 step 2, pinned by file location AND exact count.
APPROVED_IMPORT = re.compile(
    r"^from apps\.redemptions import portfolio_updates(?:\s+#(?!.*redemption).*)?$", re.IGNORECASE
)
# Paths are relative to the package root. clients.portfolio (submit_review, decide_review: two
# imports) and clients.services (reassign: one import) are the ONLY approved sites.
APPROVED_HOOKS = {"portfolio.py": 2, "services.py": 1}


# Package 4: the Flow Report (crm/flows.py) reads the redemption outflow ledger through ONE lazy
# import, only while the module switch is on. It is the single, pinned exception in the crm modules.
CRM_NAMES = (
    "flows.py",
    "services.py",
    "models.py",
    "selectors.py",
    "daily.py",
    "dashboards.py",
    "verifiers.py",
)
APPROVED_FLOW_IMPORT = re.compile(
    r"^from apps\.redemptions import outflows as ledger(?:\s+#(?!.*redemption).*)?$", re.IGNORECASE
)
APPROVED_CRM = {"flows.py": 1}


def crm_offenders(crm_dir, names=CRM_NAMES, approved=None):
    """The crm modules that mention the redemption app: all of them, except the exact approved
    import line(s) of `approved` ({file name: exact count}). flows.py states in a docstring that a
    redemption workflow is not part of the inflow sections: those exact phrases are allowed."""
    approved = approved or {}
    offenders = []
    for name in names:
        text = (Path(crm_dir) / name).read_text(encoding="utf-8", errors="replace")
        if name in approved:
            lines = text.splitlines()
            kept = [line for line in lines if not APPROVED_FLOW_IMPORT.match(line.strip())]
            if len(lines) - len(kept) != approved[name]:
                offenders.append(
                    f"{name}: {len(lines) - len(kept)} approved import(s), exactly "
                    f"{approved[name]} expected"
                )
            text = "\n".join(kept)
        text = re.sub(r"redemption / outflow workflow exists", "", text)
        text = re.sub(r"No redemption or outflow workflow exists", "", text)
        text = re.sub(r"not a redemption", "", text, flags=re.IGNORECASE)
        if re.search(r"redemptions?\b.*import|import.*redemptions|apps\.redemptions", text):
            offenders.append(f"{name}: mentions the redemption app")
    return offenders


def find_offenders(root, approved=None):
    """Files under `root` (a package directory; tests and migrations skipped) that mention the
    redemption app. `approved` maps a path relative to `root` to the exact number of approved hook
    imports it must contain: those lines (the exact import, after stripping whitespace, with at
    most a trailing comment that does not itself mention redemptions) are the only mentions
    allowed there; any other mention, a different count, or an approved import in any other file
    is an offender."""
    approved = approved or {}
    offenders = []
    for path in sorted(Path(root).rglob("*.py")):
        relative = path.relative_to(root)
        if "tests" in relative.parts or "migrations" in relative.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        expected = approved.get(relative.as_posix())
        if expected is not None:
            lines = text.splitlines()
            kept = [line for line in lines if not APPROVED_IMPORT.match(line.strip())]
            if len(lines) - len(kept) != expected:
                offenders.append(
                    f"{relative.as_posix()}: {len(lines) - len(kept)} approved "
                    f"import(s), exactly {expected} expected"
                )
            text = "\n".join(kept)
        if re.search(r"redemption", text, re.IGNORECASE):
            offenders.append(f"{relative.as_posix()}: mentions the redemption app")
    return offenders


def test_the_kra_incentive_inflow_and_client_code_never_reference_redemptions():
    """R01-R16 and the incentive statements read BusinessTransaction, activities and clients only.
    This keeps it that way: no module of performance, incentives or clients may import or mention
    the redemption app, except the three pinned hook imports (clients/portfolio.py x2,
    clients/services.py x1) of the portfolio-update hooks; the Flow Report integration of a later
    phase will go through its own selector."""
    offenders = []
    for package, approved in (
        (performance_pkg, None),
        (incentives_pkg, None),
        (clients_pkg, APPROVED_HOOKS),
    ):
        root = Path(package.__file__).parent
        offenders += [f"{root.name}/{item}" for item in find_offenders(root, approved)]
    offenders += crm_offenders(Path(crm_pkg.__file__).parent, CRM_NAMES, APPROVED_CRM)
    assert offenders == []


def test_the_real_hook_sites_are_exactly_the_approved_ones():
    root = Path(clients_pkg.__file__).parent
    counts = {}
    for path in root.rglob("*.py"):
        relative = path.relative_to(root)
        if "tests" in relative.parts or "migrations" in relative.parts:
            continue
        counts[relative.as_posix()] = sum(
            bool(APPROVED_IMPORT.match(line.strip()))
            for line in path.read_text(encoding="utf-8").splitlines()
        )
    assert {name: count for name, count in counts.items() if count} == APPROVED_HOOKS


# --- the guard itself: it must fail on anything broader than the approved imports --------------

OK_PORTFOLIO = (
    "import os\n"
    "from apps.redemptions import portfolio_updates  # Phase 5: evidence rules\n"
    "def a():\n    from apps.redemptions import portfolio_updates\n"
    "    return portfolio_updates\n"
)
OK_SERVICES = "def b():\n    from apps.redemptions import portfolio_updates  # moves the RM\n"


def _package(tmp_path, files):
    for name, text in files.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return tmp_path


def test_the_guard_accepts_exactly_the_approved_layout(tmp_path):
    root = _package(
        tmp_path,
        {"portfolio.py": OK_PORTFOLIO, "services.py": OK_SERVICES, "selectors.py": "x = 1\n"},
    )
    assert find_offenders(root, APPROVED_HOOKS) == []


@pytest.mark.parametrize(
    "label, files",
    [
        (
            "a broader import on an approved line",
            {
                "portfolio.py": OK_PORTFOLIO.replace(
                    "import portfolio_updates  #", "import portfolio_updates, executions  #", 1
                ),
                "services.py": OK_SERVICES,
            },
        ),
        (
            "a third import in portfolio.py",
            {
                "portfolio.py": OK_PORTFOLIO + "from apps.redemptions import portfolio_updates\n",
                "services.py": OK_SERVICES,
            },
        ),
        (
            "only one import in portfolio.py",
            {
                "portfolio.py": "from apps.redemptions import portfolio_updates\n",
                "services.py": OK_SERVICES,
            },
        ),
        (
            "a second import in services.py",
            {
                "portfolio.py": OK_PORTFOLIO,
                "services.py": OK_SERVICES + "from apps.redemptions import portfolio_updates\n",
            },
        ),
        ("no import in services.py", {"portfolio.py": OK_PORTFOLIO, "services.py": "x = 1\n"}),
        (
            "another redemption module in portfolio.py",
            {
                "portfolio.py": OK_PORTFOLIO + "from apps.redemptions import executions\n",
                "services.py": OK_SERVICES,
            },
        ),
        (
            "a plain import of the app in services.py",
            {
                "portfolio.py": OK_PORTFOLIO,
                "services.py": OK_SERVICES + "import apps.redemptions\n",
            },
        ),
        (
            "a mention in a comment of an approved file",
            {
                "portfolio.py": OK_PORTFOLIO + "# see the redemption notes\n",
                "services.py": OK_SERVICES,
            },
        ),
        (
            "a trailing comment that mentions redemptions on an approved line",
            {
                "portfolio.py": OK_PORTFOLIO.replace("evidence rules", "redemption evidence rules"),
                "services.py": OK_SERVICES,
            },
        ),
        (
            "the approved import in another file of the package",
            {
                "portfolio.py": OK_PORTFOLIO,
                "services.py": OK_SERVICES,
                "selectors.py": "from apps.redemptions import portfolio_updates\n",
            },
        ),
        (
            "the approved import in a nested file with an approved name",
            {
                "portfolio.py": OK_PORTFOLIO,
                "services.py": OK_SERVICES,
                "api/services.py": "from apps.redemptions import portfolio_updates\n",
            },
        ),
        (
            "a different import on a line that merely starts like the approved one",
            {
                "portfolio.py": OK_PORTFOLIO
                + "from apps.redemptions import portfolio_updates_extra\n",
                "services.py": OK_SERVICES,
            },
        ),
    ],
)
def test_the_guard_rejects_anything_beyond_the_approved_imports(tmp_path, label, files):
    assert find_offenders(_package(tmp_path, files), APPROVED_HOOKS), label


@pytest.mark.parametrize("name", ["tracker.py", "portfolio.py", "services.py", "api/views.py"])
def test_performance_and_incentives_allow_no_redemption_import_at_all(tmp_path, name):
    """The packages without approved hooks get an empty allowance: even the approved import
    fails there, whatever the file is called."""
    root = _package(tmp_path, {name: "from apps.redemptions import portfolio_updates\n"})
    assert find_offenders(root, None), name
    assert find_offenders(root, {}), name


def test_the_real_flow_report_import_is_exactly_the_approved_one():
    crm_dir = Path(crm_pkg.__file__).parent
    counts = {
        name: sum(
            bool(APPROVED_FLOW_IMPORT.match(line.strip()))
            for line in (crm_dir / name).read_text(encoding="utf-8").splitlines()
        )
        for name in CRM_NAMES
    }
    assert {name: count for name, count in counts.items() if count} == APPROVED_CRM


OK_FLOWS = (
    "def a():\n    from apps.redemptions import outflows as ledger  # the ledger\n"
    "    return ledger\n"
)


def _crm(tmp_path, files):
    for name in CRM_NAMES:
        (tmp_path / name).write_text(files.get(name, "x = 1\n"), encoding="utf-8")
    return tmp_path


def test_the_crm_guard_accepts_exactly_the_approved_flow_import(tmp_path):
    assert crm_offenders(_crm(tmp_path, {"flows.py": OK_FLOWS}), CRM_NAMES, APPROVED_CRM) == []


@pytest.mark.parametrize(
    "label, files",
    [
        ("no import in flows.py", {"flows.py": "x = 1\n"}),
        ("two imports in flows.py", {"flows.py": OK_FLOWS + OK_FLOWS}),
        (
            "a broader import",
            {"flows.py": OK_FLOWS.replace("outflows as ledger", "outflows as ledger, executions")},
        ),
        (
            "another redemption module in flows.py",
            {"flows.py": OK_FLOWS + "from apps.redemptions import selectors\n"},
        ),
        ("a plain import of the app", {"flows.py": OK_FLOWS + "import apps.redemptions\n"}),
        (
            "a trailing comment that mentions redemptions",
            {"flows.py": OK_FLOWS.replace("the ledger", "the redemption ledger")},
        ),
        (
            "the approved import in another crm module",
            {"flows.py": OK_FLOWS, "services.py": OK_FLOWS},
        ),
        (
            "another redemption import in another crm module",
            {"flows.py": OK_FLOWS, "selectors.py": "from apps.redemptions import outflows\n"},
        ),
    ],
)
def test_the_crm_guard_rejects_anything_beyond_the_approved_flow_import(tmp_path, label, files):
    assert crm_offenders(_crm(tmp_path, files), CRM_NAMES, APPROVED_CRM), label


def test_without_an_allowance_even_the_approved_flow_import_fails(tmp_path):
    assert crm_offenders(_crm(tmp_path, {"flows.py": OK_FLOWS}), CRM_NAMES, None)
